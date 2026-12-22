//! Cloud voice audio on Linux: the microphone and the replies go through the desktop's sound server (PipeWire or
//! PulseAudio, both through libpulse-simple), and the app's own voice is removed from the microphone in this process
//! by Speex's echo canceller (libspeexdsp).
//!
//! Why in this process and not the sound server's echo-cancel module: neither PipeWire nor PulseAudio loads one by
//! default, loading one changes the audio of every app on the desktop, and nothing tells whether it runs. As with the
//! Windows DSP, the canceller here takes exactly what the speaker is given as its reference, on any device. Both
//! libraries are loaded when Cloud voice starts, so the app builds and runs without them; a missing one is the reason
//! the switch gives. `OPENSKYDIVE_VOICE_AEC=off` leaves echo to the sound server, for a desktop that already runs
//! its echo-cancel module as the default microphone and speaker.
#![cfg_attr(any(not(target_os = "linux"), test), allow(dead_code))]

/// Replies: 24 kHz mono 16-bit PCM, as the bridge sends them.
const PLAY_RATE: u32 = 24_000;
/// The microphone: 16 kHz mono 16-bit PCM, the rate of [`super::frames::Frame`].
const MIC_RATE: u32 = super::frames::RATE;
/// One step of the loop, 20 ms, at each rate.
const MIC_STEP: usize = super::frames::FRAME;
const PLAY_STEP: usize = (PLAY_RATE / 50) as usize;
/// How long after leaving the speaker an echo is still followed: room reverberation plus the sound server's delay.
const ECHO_TAIL: usize = MIC_RATE as usize * 3 / 10;
/// Silence queued at the speaker when it opens and after a cut, so the first words do not underrun.
const KEEP_QUEUED_MS: u32 = 40;
/// Past this much audio waiting at the speaker, silence is not added: a speaker whose clock runs slower than the
/// microphone's would otherwise hold back each step a little more.
const MAX_QUEUED_MS: u64 = 120;
/// `off` when the sound server already removes echo (its echo-cancel module is the default microphone and speaker).
const AEC_VARIABLE: &str = "OPENSKYDIVE_VOICE_AEC";

fn pcm16(bytes: &[u8]) -> Vec<i16> {
    bytes.as_chunks::<2>().0.iter().map(|p| i16::from_le_bytes(*p)).collect()
}

/// What the speaker plays, at the microphone's rate: the canceller's reference. Each output sample is the mean of
/// the 1.5 input samples it covers.
fn to_mic_rate(play: &[i16]) -> Vec<i16> {
    play.as_chunks::<3>()
        .0
        .iter()
        .flat_map(|[a, b, c]| {
            let (a, b, c) = (*a as i32, *b as i32, *c as i32);
            [((2 * a + b) / 3) as i16, ((b + 2 * c) / 3) as i16]
        })
        .collect()
}

/// The reply being said: the rest of one packet, and the generation it belongs to.
#[derive(Default)]
struct Reply {
    seq: u64,
    samples: Vec<i16>,
    at: usize,
}

impl Reply {
    /// Fills `out` with the current reply, taking packets from `next` as needed, and silence after it. Packets of an
    /// older generation (said before a cut) are dropped. Returns how many samples were speech.
    fn fill(&mut self, out: &mut [i16], current: u64, mut next: impl FnMut() -> Option<(u64, Vec<u8>)>) -> usize {
        if self.seq != current {
            *self = Self { seq: current, ..Self::default() };
        }
        let mut filled = 0;
        while filled < out.len() {
            if self.at >= self.samples.len() {
                match next() {
                    Some((seq, bytes)) if seq == current => {
                        self.samples = pcm16(&bytes);
                        self.at = 0;
                    }
                    Some(_) => continue,
                    None => break,
                }
            }
            let n = (out.len() - filled).min(self.samples.len() - self.at);
            out[filled..filled + n].copy_from_slice(&self.samples[self.at..self.at + n]);
            filled += n;
            self.at += n;
        }
        out[filled..].fill(0);
        filled
    }
}

/// How the sound server's errors read to the person (libpulse's `PA_ERR_*` codes).
fn describe(what: &str, code: i32, message: &str) -> String {
    const ACCESS: i32 = 1;
    const NO_ENTITY: i32 = 5;
    const CONNECTION_REFUSED: i32 = 6;
    const CONNECTION_TERMINATED: i32 = 11;
    const KILLED: i32 = 12;
    match code {
        ACCESS => super::DENIED_MIC.into(),
        NO_ENTITY => format!("{what}: no device was found."),
        CONNECTION_REFUSED => {
            format!("{what}: no sound server answered (PipeWire or PulseAudio must run in your desktop session).")
        }
        CONNECTION_TERMINATED | KILLED => format!("{what}: the sound server ended the stream (the device may have been unplugged)."),
        _ => format!("{what}: {} (sound server error {code}).", message.trim().trim_end_matches('.')),
    }
}

/// Whether this process removes echo: on unless the variable says `off` (or `0`, `false`, `no`).
fn cancels_echo(setting: Option<&str>) -> bool {
    !matches!(setting.map(|s| s.trim().to_ascii_lowercase()).as_deref(), Some("off" | "0" | "false" | "no"))
}

#[cfg(target_os = "linux")]
#[cfg_attr(test, allow(unused_imports))]
pub(super) use device::duplex;
#[cfg(all(target_os = "linux", test))]
pub(super) use device::run_device;

#[cfg(target_os = "linux")]
mod device {
    use super::*;
    use crate::voice::duplex::Output;
    use crate::voice::frames::{self, FrameSink, Framer};
    use std::ffi::{c_char, c_int, c_void, CStr};
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::Arc;
    use std::time::{Duration, Instant};

    /// The development recording that replaces the microphone, as on macOS and Windows.
    const WAV_VARIABLE: &str = "OPENSKYDIVE_VOICE_WAV";

    /// A shared library opened when Cloud voice starts and closed when it ends.
    struct Library(*mut c_void);

    impl Library {
        fn open(name: &CStr, package: &str) -> Result<Self, String> {
            // SAFETY: a NUL-terminated name; the handle is closed once, in Drop.
            let handle = unsafe { libc::dlopen(name.as_ptr(), libc::RTLD_NOW | libc::RTLD_LOCAL) };
            if handle.is_null() {
                return Err(format!(
                    "Cloud voice on Linux needs {} (the {package} package on Debian and Ubuntu), which was not found.",
                    name.to_string_lossy()
                ));
            }
            Ok(Self(handle))
        }

        /// # Safety
        /// `T` must be the C function type of `symbol`.
        unsafe fn get<T: Copy>(&self, symbol: &CStr) -> Result<T, String> {
            let found = libc::dlsym(self.0, symbol.as_ptr());
            if found.is_null() {
                return Err(format!("Audio could not start: the sound library has no {}.", symbol.to_string_lossy()));
            }
            Ok(std::mem::transmute_copy(&found))
        }
    }

    impl Drop for Library {
        fn drop(&mut self) {
            // SAFETY: opened in `open`; every function taken from it lives in the struct that owns it.
            unsafe { libc::dlclose(self.0) };
        }
    }

    #[repr(C)]
    struct SampleSpec {
        format: c_int,
        rate: u32,
        channels: u8,
    }

    #[repr(C)]
    struct BufferAttr {
        maxlength: u32,
        tlength: u32,
        prebuf: u32,
        minreq: u32,
        fragsize: u32,
    }

    const SAMPLE_S16LE: c_int = 3;
    const PLAYBACK: c_int = 1;
    const RECORD: c_int = 2;
    const DEFAULT: u32 = u32::MAX;

    type SimpleNew = unsafe extern "C" fn(
        *const c_char,
        *const c_char,
        c_int,
        *const c_char,
        *const c_char,
        *const SampleSpec,
        *const c_void,
        *const BufferAttr,
        *mut c_int,
    ) -> *mut c_void;
    type SimpleRead = unsafe extern "C" fn(*mut c_void, *mut c_void, usize, *mut c_int) -> c_int;
    type SimpleWrite = unsafe extern "C" fn(*mut c_void, *const c_void, usize, *mut c_int) -> c_int;
    type SimpleFlush = unsafe extern "C" fn(*mut c_void, *mut c_int) -> c_int;
    type SimpleLatency = unsafe extern "C" fn(*mut c_void, *mut c_int) -> u64;
    type SimpleFree = unsafe extern "C" fn(*mut c_void);
    type StrError = unsafe extern "C" fn(c_int) -> *const c_char;

    /// libpulse-simple: PulseAudio's blocking client, which PipeWire serves through pipewire-pulse.
    struct Pulse {
        new: SimpleNew,
        read: SimpleRead,
        write: SimpleWrite,
        flush: SimpleFlush,
        latency: SimpleLatency,
        free: SimpleFree,
        strerror: StrError,
        _lib: Library,
    }

    impl Pulse {
        fn load() -> Result<Self, String> {
            let lib = Library::open(c"libpulse-simple.so.0", "libpulse0")?;
            // SAFETY: the types are the C signatures in pulse/simple.h and pulse/error.h.
            unsafe {
                Ok(Self {
                    new: lib.get(c"pa_simple_new")?,
                    read: lib.get(c"pa_simple_read")?,
                    write: lib.get(c"pa_simple_write")?,
                    flush: lib.get(c"pa_simple_flush")?,
                    latency: lib.get(c"pa_simple_get_latency")?,
                    free: lib.get(c"pa_simple_free")?,
                    strerror: lib.get(c"pa_strerror")?,
                    _lib: lib,
                })
            }
        }

        fn error(&self, what: &str, code: c_int) -> String {
            // SAFETY: pa_strerror returns a static string, or null for an unknown code.
            let text = unsafe {
                let text = (self.strerror)(code);
                if text.is_null() {
                    String::new()
                } else {
                    CStr::from_ptr(text).to_string_lossy().into_owned()
                }
            };
            describe(what, code, &text)
        }
    }

    /// One stream to or from the default device.
    struct Stream<'a> {
        pulse: &'a Pulse,
        handle: *mut c_void,
        what: &'static str,
    }

    impl<'a> Stream<'a> {
        fn open(pulse: &'a Pulse, direction: c_int, rate: u32, attr: BufferAttr, what: &'static str) -> Result<Self, String> {
            let spec = SampleSpec { format: SAMPLE_S16LE, rate, channels: 1 };
            let mut error = 0;
            // SAFETY: valid strings, spec and attr for the call; a null device and channel map mean the defaults.
            let handle = unsafe {
                (pulse.new)(
                    std::ptr::null(),
                    c"openSkydive".as_ptr(),
                    direction,
                    std::ptr::null(),
                    c"Cloud voice".as_ptr(),
                    &spec,
                    std::ptr::null(),
                    &attr,
                    &mut error,
                )
            };
            if handle.is_null() {
                return Err(pulse.error(what, error));
            }
            Ok(Self { pulse, handle, what })
        }

        fn microphone(pulse: &'a Pulse) -> Result<Self, String> {
            // Hand over every 20 ms, so a step never waits for more than one frame.
            let attr = BufferAttr { maxlength: DEFAULT, tlength: DEFAULT, prebuf: DEFAULT, minreq: DEFAULT, fragsize: (MIC_STEP * 2) as u32 };
            Self::open(pulse, RECORD, MIC_RATE, attr, "The microphone did not start")
        }

        fn speaker(pulse: &'a Pulse) -> Result<Self, String> {
            // A short queue keeps a cut quick and the echo near; playing starts once 40 ms are queued.
            let bytes = |ms: u32| PLAY_RATE * 2 * ms / 1000;
            let attr = BufferAttr {
                maxlength: DEFAULT,
                tlength: bytes(80),
                prebuf: bytes(KEEP_QUEUED_MS),
                minreq: bytes(20),
                fragsize: DEFAULT,
            };
            let speaker = Self::open(pulse, PLAYBACK, PLAY_RATE, attr, "The speaker did not start")?;
            speaker.write(&[0; (PLAY_RATE * KEEP_QUEUED_MS / 1000) as usize])?;
            Ok(speaker)
        }

        fn read(&self, samples: &mut [i16]) -> Result<(), String> {
            let mut error = 0;
            // SAFETY: the buffer holds `size_of_val` bytes; the call fills all of them or fails.
            let result = unsafe { (self.pulse.read)(self.handle, samples.as_mut_ptr().cast(), size_of_val(samples), &mut error) };
            if result < 0 {
                return Err(self.pulse.error("The microphone stopped", error));
            }
            Ok(())
        }

        fn write(&self, samples: &[i16]) -> Result<(), String> {
            let mut error = 0;
            // SAFETY: the buffer holds `size_of_val` bytes.
            let result = unsafe { (self.pulse.write)(self.handle, samples.as_ptr().cast(), size_of_val(samples), &mut error) };
            if result < 0 {
                return Err(self.pulse.error(self.stopped(), error));
            }
            Ok(())
        }

        /// Audio given to the speaker and not yet heard, in microseconds.
        fn queued_us(&self) -> Result<u64, String> {
            let mut error = 0;
            // SAFETY: a stream this struct opened.
            let latency = unsafe { (self.pulse.latency)(self.handle, &mut error) };
            if latency == u64::MAX {
                return Err(self.pulse.error(self.stopped(), error));
            }
            Ok(latency)
        }

        /// Drops what the speaker has queued: the person interrupted.
        fn cut(&self) -> Result<(), String> {
            let mut error = 0;
            // SAFETY: a stream this struct opened.
            if unsafe { (self.pulse.flush)(self.handle, &mut error) } < 0 {
                return Err(self.pulse.error(self.stopped(), error));
            }
            self.write(&[0; (PLAY_RATE * KEEP_QUEUED_MS / 1000) as usize])
        }

        fn stopped(&self) -> &'static str {
            if self.what.contains("speaker") {
                "The speaker stopped"
            } else {
                "The microphone stopped"
            }
        }
    }

    impl Drop for Stream<'_> {
        fn drop(&mut self) {
            // SAFETY: opened in `open`, freed once.
            unsafe { (self.pulse.free)(self.handle) };
        }
    }

    type EchoInit = unsafe extern "C" fn(c_int, c_int) -> *mut c_void;
    type EchoCtl = unsafe extern "C" fn(*mut c_void, c_int, *mut c_void) -> c_int;
    type EchoCancel = unsafe extern "C" fn(*mut c_void, *const i16, *const i16, *mut i16);
    type Destroy = unsafe extern "C" fn(*mut c_void);
    type PreprocessInit = unsafe extern "C" fn(c_int, c_int) -> *mut c_void;
    type PreprocessRun = unsafe extern "C" fn(*mut c_void, *mut i16) -> c_int;
    const SPEEX_ECHO_SET_SAMPLING_RATE: c_int = 24;
    const SPEEX_PREPROCESS_SET_ECHO_STATE: c_int = 24;

    /// Speex's echo canceller and the preprocessor that removes what echo it leaves (libspeexdsp).
    struct EchoCanceller {
        echo: *mut c_void,
        preprocess: *mut c_void,
        cancel: EchoCancel,
        run: PreprocessRun,
        echo_destroy: Destroy,
        preprocess_destroy: Destroy,
        _lib: Library,
    }

    impl EchoCanceller {
        fn open() -> Result<Self, String> {
            let what = "Echo cancellation could not start.";
            let lib = Library::open(c"libspeexdsp.so.1", "libspeexdsp1")?;
            // SAFETY: the types are the C signatures in speex/speex_echo.h and speex/speex_preprocess.h; each state is
            // destroyed once, in Drop, and the preprocessor is pointed at an echo state that outlives it.
            unsafe {
                let echo_init: EchoInit = lib.get(c"speex_echo_state_init")?;
                let echo_ctl: EchoCtl = lib.get(c"speex_echo_ctl")?;
                let preprocess_init: PreprocessInit = lib.get(c"speex_preprocess_state_init")?;
                let preprocess_ctl: EchoCtl = lib.get(c"speex_preprocess_ctl")?;
                let canceller = Self {
                    cancel: lib.get(c"speex_echo_cancellation")?,
                    run: lib.get(c"speex_preprocess_run")?,
                    echo_destroy: lib.get(c"speex_echo_state_destroy")?,
                    preprocess_destroy: lib.get(c"speex_preprocess_state_destroy")?,
                    echo: echo_init(MIC_STEP as c_int, ECHO_TAIL as c_int),
                    preprocess: preprocess_init(MIC_STEP as c_int, MIC_RATE as c_int),
                    _lib: lib,
                };
                if canceller.echo.is_null() || canceller.preprocess.is_null() {
                    return Err(what.into());
                }
                let mut rate = MIC_RATE as c_int;
                echo_ctl(canceller.echo, SPEEX_ECHO_SET_SAMPLING_RATE, (&mut rate as *mut c_int).cast());
                preprocess_ctl(canceller.preprocess, SPEEX_PREPROCESS_SET_ECHO_STATE, canceller.echo);
                Ok(canceller)
            }
        }

        /// The microphone's 20 ms without what the speaker played (`played`, at the microphone's rate).
        fn clean(&mut self, heard: &[i16], played: &[i16]) -> Vec<i16> {
            assert!(heard.len() == MIC_STEP && played.len() == MIC_STEP);
            let mut out = vec![0i16; MIC_STEP];
            // SAFETY: three buffers of the frame size the states were made for.
            unsafe {
                (self.cancel)(self.echo, heard.as_ptr(), played.as_ptr(), out.as_mut_ptr());
                (self.run)(self.preprocess, out.as_mut_ptr());
            }
            out
        }
    }

    impl Drop for EchoCanceller {
        fn drop(&mut self) {
            // SAFETY: made in `open`, destroyed once; the preprocessor first, since it points at the echo state.
            unsafe {
                if !self.preprocess.is_null() {
                    (self.preprocess_destroy)(self.preprocess);
                }
                if !self.echo.is_null() {
                    (self.echo_destroy)(self.echo);
                }
            }
        }
    }

    /// The clock of the microphone's frames: CLOCK_MONOTONIC, in nanoseconds.
    fn now_ns() -> u64 {
        let mut time = libc::timespec { tv_sec: 0, tv_nsec: 0 };
        // SAFETY: writes one timespec.
        unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut time) };
        time.tv_sec as u64 * 1_000_000_000 + time.tv_nsec as u64
    }

    pub(in crate::voice) fn duplex(
        sink: FrameSink,
        output: Output,
        generation: &AtomicU64,
        stopped: &AtomicBool,
        overflow: &AtomicBool,
    ) -> Result<(), String> {
        let echo = cancels_echo(std::env::var(AEC_VARIABLE).ok().as_deref());
        let recording = std::env::var_os(WAV_VARIABLE).filter(|v| !v.is_empty());
        run_device(sink, output, generation, stopped, overflow, echo, recording.as_deref().map(std::path::Path::new))
    }

    /// One worker runs both directions, a step every 20 ms paced by the microphone, so the canceller gets what the
    /// speaker was given in the same step as what the microphone heard.
    pub(in crate::voice) fn run_device(
        sink: FrameSink,
        output: Output,
        generation: &AtomicU64,
        stopped: &AtomicBool,
        overflow: &AtomicBool,
        cancel_echo: bool,
        recording: Option<&std::path::Path>,
    ) -> Result<(), String> {
        if stopped.load(Ordering::Acquire) {
            return Ok(());
        }
        let pulse = Pulse::load()?;
        let (mic, speaker, mut echo, done) = match recording {
            Some(path) => {
                // Development only: a recording replaces the microphone; a missing speaker plays nowhere.
                let done = Arc::new(AtomicBool::new(false));
                frames::play_file(path, sink.clone(), done.clone())?;
                (None, Stream::speaker(&pulse).ok(), None, Some(done))
            }
            None => {
                let mic = Stream::microphone(&pulse)?;
                if stopped.load(Ordering::Acquire) {
                    return Ok(());
                }
                let echo = if cancel_echo { Some(EchoCanceller::open()?) } else { None };
                (Some(mic), Some(Stream::speaker(&pulse)?), echo, None)
            }
        };
        let result = run(mic.as_ref(), speaker.as_ref(), echo.as_mut(), &sink, &output, generation, stopped, overflow);
        if let Some(done) = done {
            done.store(true, Ordering::Release);
        }
        if stopped.load(Ordering::Acquire) {
            Ok(())
        } else if let Err(reason) = result {
            Err(reason)
        } else if overflow.load(Ordering::Acquire) {
            Err("The microphone sent audio faster than it could be passed on.".into())
        } else {
            Err("The audio device stopped (it may have been unplugged or taken by another app).".into())
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn run(
        mic: Option<&Stream>,
        speaker: Option<&Stream>,
        mut echo: Option<&mut EchoCanceller>,
        sink: &FrameSink,
        output: &Output,
        generation: &AtomicU64,
        stopped: &AtomicBool,
        overflow: &AtomicBool,
    ) -> Result<(), String> {
        let mut framer = Framer::new(MIC_RATE as f64);
        let mut reply = Reply::default();
        let mut current = generation.load(Ordering::Acquire);
        let (mut heard, mut played) = ([0i16; MIC_STEP], [0i16; PLAY_STEP]);
        let step = Duration::from_millis(20);
        let mut next_step = Instant::now();
        while !stopped.load(Ordering::Acquire) && !overflow.load(Ordering::Acquire) {
            match mic {
                Some(mic) => mic.read(&mut heard)?,
                None => {
                    next_step += step;
                    std::thread::sleep(next_step.saturating_duration_since(Instant::now()));
                }
            }
            let heard_at = now_ns().saturating_sub(step.as_nanos() as u64);
            let seq = generation.load(Ordering::Acquire);
            if seq != current {
                current = seq;
                if let Some(speaker) = speaker {
                    speaker.cut()?;
                }
            }
            let speech = reply.fill(&mut played, current, || output.recv_timeout(Duration::ZERO));
            if let Some(speaker) = speaker {
                // Speech always goes out; silence only while little waits, so a slow speaker clock cannot add delay.
                if speech > 0 || speaker.queued_us()? < MAX_QUEUED_MS * 1000 {
                    speaker.write(&played)?;
                }
            }
            if mic.is_some() {
                let cleaned = match echo.as_deref_mut() {
                    Some(echo) => echo.clean(&heard, &to_mic_rate(&played)),
                    None => heard.to_vec(),
                };
                let samples: Vec<f32> = cleaned.iter().map(|s| *s as f32 / 32768.0).collect();
                for frame in framer.push(&samples, heard_at) {
                    sink(&frame);
                }
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn replies_are_16_bit_little_endian() {
        assert_eq!(pcm16(&[0x00, 0x40, 0x00, 0xC0, 0xFF]), vec![0x4000, -0x4000]);
    }

    #[test]
    fn the_reference_is_what_was_played_at_the_microphones_rate() {
        assert_eq!(to_mic_rate(&[300, 600, 900, -300, -300, -300]), vec![400, 800, -300, -300]);
        assert_eq!(to_mic_rate(&[0; PLAY_STEP]).len(), MIC_STEP);
        assert_eq!(to_mic_rate(&[i16::MAX; 3]), vec![i16::MAX, i16::MAX]);
    }

    #[test]
    fn a_step_takes_reply_packets_across_their_ends_and_pads_with_silence() {
        let mut packets = vec![(7, vec![1, 0, 2, 0, 3, 0]), (7, vec![4, 0])].into_iter();
        let mut reply = Reply::default();
        let mut out = [9i16; 3];
        assert_eq!(reply.fill(&mut out, 7, || packets.next()), 3);
        assert_eq!(out, [1, 2, 3]);
        assert_eq!(reply.fill(&mut out, 7, || packets.next()), 1);
        assert_eq!(out, [4, 0, 0]);
        assert_eq!(reply.fill(&mut out, 7, || packets.next()), 0);
        assert_eq!(out, [0, 0, 0]);
    }

    #[test]
    fn after_a_cut_the_rest_of_the_old_reply_and_its_queued_packets_are_dropped() {
        let mut packets = vec![(1, vec![1, 0, 2, 0, 3, 0, 4, 0])].into_iter();
        let mut reply = Reply::default();
        let mut out = [0i16; 2];
        reply.fill(&mut out, 1, || packets.next());
        assert_eq!(out, [1, 2]);
        let mut packets = vec![(1, vec![5, 0]), (2, vec![6, 0, 7, 0])].into_iter();
        assert_eq!(reply.fill(&mut out, 2, || packets.next()), 2);
        assert_eq!(out, [6, 7]);
    }

    #[test]
    fn sound_server_errors_name_the_device_and_access_is_the_denied_reason() {
        assert_eq!(describe("x", 1, "Access denied"), super::super::DENIED_MIC);
        assert_eq!(describe("No microphone", 5, "No such entity"), "No microphone: no device was found.");
        assert!(describe("The speaker did not start", 6, "Connection refused").contains("PipeWire or PulseAudio"));
        assert!(describe("The microphone stopped", 11, "").contains("unplugged"));
        assert_eq!(describe("The speaker stopped", 8, "Timeout."), "The speaker stopped: Timeout (sound server error 8).");
    }

    #[test]
    fn echo_is_removed_here_unless_turned_off() {
        assert!(cancels_echo(None));
        assert!(cancels_echo(Some("")));
        assert!(cancels_echo(Some("on")));
        for off in ["off", "OFF", " 0", "false", "no"] {
            assert!(!cancels_echo(Some(off)), "{off}");
        }
    }
}
