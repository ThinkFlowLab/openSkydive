//! Cloud voice audio on Windows: the microphone through the system's Voice Capture DSP, which removes the app's
//! own voice (echo cancellation), and Qwen's replies through WASAPI on the same default speaker.
//!
//! Why the Voice Capture DSP and not only the Communications stream category: the category asks the driver's own
//! effects for echo cancellation, which many drivers, Windows 10 and virtual machines do not have, and nothing
//! says whether it ran. The DSP is part of Windows (Vista through 11), runs in software on any driver, and takes
//! what the speaker plays as its reference, so the agent's speech does not count as the person talking.
#![cfg_attr(any(not(windows), test), allow(dead_code))]

use crate::said::Said;

/// Qwen's replies: 24 kHz mono 16-bit PCM.
const PLAY_RATE: u32 = 24_000;
/// What the DSP hands back: 16 kHz mono 16-bit PCM, the rate of [`super::frames::Frame`].
const MIC_RATE: u32 = super::frames::RATE;
/// Silence kept queued at the speaker while nothing is said: the DSP stops when no render stream plays.
const KEEP_QUEUED_MS: u32 = 40;

fn silence_needed(queued: u32) -> u32 {
    (PLAY_RATE * KEEP_QUEUED_MS / 1000).saturating_sub(queued)
}

/// The DSP's device setting: render index in the high 16 bits, capture index in the low 16 bits.
fn device_indexes(render: u32, capture: u32) -> i32 {
    ((render << 16) | (capture & 0xffff)) as i32
}

fn pcm16_to_f32(bytes: &[u8]) -> Vec<f32> {
    bytes.as_chunks::<2>().0.iter().map(|p| i16::from_le_bytes(*p) as f32 / 32768.0).collect()
}

/// Audio waiting for room at the speaker: the rest of one reply packet.
#[derive(Default)]
struct Pending {
    seq: u64,
    bytes: Vec<u8>,
    at: usize,
}

impl Pending {
    /// Takes up to `frames` 16-bit samples, or `None` when nothing is left.
    fn take(&mut self, frames: usize) -> Option<&[u8]> {
        let end = self.at.saturating_add(frames.saturating_mul(2)).min(self.bytes.len());
        if end <= self.at {
            return None;
        }
        let chunk = &self.bytes[self.at..end];
        self.at = end;
        Some(chunk)
    }

    fn clear(&mut self) {
        self.bytes.clear();
        self.at = 0;
    }
}

/// What went wrong, as the sentence about it begins.
type What = fn() -> Said;
const MIC_START: What = || said!("core.device.micStart");
const MIC_STOPPED: What = || said!("core.device.micStopped");
const SPEAKER_START: What = || said!("core.device.speakerStart");
const SPEAKER_STOPPED: What = || said!("core.device.speakerStopped");
const AUDIO_START: What = || said!("core.device.audioStart");
const NO_SPEAKER: What = || said!("core.device.noSpeaker");
const NO_MICROPHONE: What = || said!("core.device.noMicrophone");
const ECHO_START: What = || said!("core.device.echoStart");
#[cfg(test)]
const SETTINGS_UNREAD: What = || said!("core.device.settingsUnread");

/// How the device's errors read to the person: a refusal at the microphone is the Windows privacy switch.
fn describe(what: What, code: i32, message: &str) -> Said {
    const E_ACCESSDENIED: i32 = 0x8007_0005_u32 as i32;
    const E_NOTFOUND: i32 = 0x8007_0490_u32 as i32;
    const DEVICE_INVALIDATED: i32 = 0x8889_0004_u32 as i32;
    const DEVICE_IN_USE: i32 = 0x8889_000A_u32 as i32;
    let what = what();
    match code {
        E_ACCESSDENIED if [MIC_START(), MIC_STOPPED()].contains(&what) => super::denied_mic(),
        E_NOTFOUND => said!("core.device.notFound", what = what),
        DEVICE_INVALIDATED => said!("core.device.gone", what = what),
        DEVICE_IN_USE => said!("core.device.inUse", what = what),
        _ => said!("core.device.failed", what = what, error = super::sentence(message), code = format!("0x{:08X}", code as u32)),
    }
}

#[cfg(windows)]
#[cfg_attr(test, allow(unused_imports))]
pub(super) use device::duplex;

#[cfg(windows)]
mod device {
    use super::*;
    use crate::voice::frames::{self, FrameSink, Framer};
    use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, AtomicU8, Ordering};
    use std::sync::Arc;
    use std::time::Duration;
    use ::windows::core::{implement, Interface, Result as WinResult, GUID, HRESULT, PWSTR};
    use ::windows::Win32::Foundation::{E_INVALIDARG, PROPERTYKEY};
    use ::windows::Win32::Media::Audio::*;
    use ::windows::Win32::Media::DxMediaObjects::*;
    use ::windows::Win32::System::Com::StructuredStorage::PROPVARIANT;
    use ::windows::Win32::System::Com::*;
    use ::windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
    use ::windows::Win32::UI::Shell::PropertiesSystem::IPropertyStore;

    /// The Voice Capture DSP and the DMO media type of its output (wmcodecdsp.h, uuids.h).
    const CWMAUDIOAEC: GUID = GUID::from_u128(0x745057c7_f353_4f2d_a7ee_58434477730e);
    const MEDIATYPE_AUDIO: GUID = GUID::from_u128(0x73647561_0000_0010_8000_00aa00389b71);
    const MEDIASUBTYPE_PCM: GUID = GUID::from_u128(0x00000001_0000_0010_8000_00aa00389b71);
    const FORMAT_WAVEFORMATEX: GUID = GUID::from_u128(0x05589f81_c356_11ce_bf01_00aa0055595a);

    const AEC_KEYS: GUID = GUID::from_u128(0x6f52c567_0360_4bd2_9617_ccbf1421c939);
    const SYSTEM_MODE: PROPERTYKEY = PROPERTYKEY { fmtid: AEC_KEYS, pid: 2 };
    const DEVICE_INDEXES: PROPERTYKEY = PROPERTYKEY { fmtid: AEC_KEYS, pid: 4 };
    /// Its own settings below count only once this is on; those not set keep their defaults.
    const FEATURE_MODE: PROPERTYKEY = PROPERTYKEY { fmtid: AEC_KEYS, pid: 5 };
    /// Off by default: a quiet microphone then stays under the level at which speech may start a task (`live_voice.py`).
    const GAIN_CONTROL: PROPERTYKEY = PROPERTYKEY { fmtid: AEC_KEYS, pid: 9 };
    /// `SINGLE_CHANNEL_AEC`: one microphone with echo cancellation.
    const SINGLE_CHANNEL_AEC: i32 = 0;
    /// The DSP has nothing yet because no stream plays on the speaker; it passes as soon as one does.
    const NO_ACTIVE_RENDER_STREAM: HRESULT = HRESULT(0x87cc000a_u32 as i32);
    /// The development recording that replaces the microphone, as for dictation on macOS.
    const WAV_VARIABLE: &str = "OPENSKYDIVE_VOICE_WAV";

    fn fail(what: What) -> impl Fn(::windows::core::Error) -> Said {
        move |e| describe(what, e.code().0, &e.message())
    }

    /// The clock of screen frames on Windows: `QueryPerformanceCounter`, in nanoseconds.
    fn now_ns() -> u64 {
        let (mut count, mut freq) = (0i64, 0i64);
        // SAFETY: both write one integer.
        unsafe {
            let _ = QueryPerformanceCounter(&mut count);
            let _ = QueryPerformanceFrequency(&mut freq);
        }
        (count as u128 * 1_000_000_000 / freq.max(1) as u128) as u64
    }

    fn mono_pcm16(rate: u32) -> WAVEFORMATEX {
        WAVEFORMATEX {
            wFormatTag: WAVE_FORMAT_PCM as u16,
            nChannels: 1,
            nSamplesPerSec: rate,
            nAvgBytesPerSec: rate * 2,
            nBlockAlign: 2,
            wBitsPerSample: 16,
            cbSize: 0,
        }
    }

    /// COM for this worker thread, released when the device ends.
    struct Com;
    impl Com {
        fn init() -> Result<Self, Said> {
            // SAFETY: paired with CoUninitialize in Drop, on the same thread.
            unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }.ok().map_err(fail(AUDIO_START))?;
            Ok(Com)
        }
    }
    impl Drop for Com {
        fn drop(&mut self) {
            // SAFETY: balances `init`.
            unsafe { CoUninitialize() };
        }
    }

    // Follow the taskbar selection. Some devices expose only a communications endpoint.
    unsafe fn endpoint(devices: &IMMDeviceEnumerator, flow: EDataFlow) -> WinResult<(IMMDevice, String)> {
        let device = devices.GetDefaultAudioEndpoint(flow, eConsole)
            .or_else(|err| match err.code().0 as u32 {
                0x8007_0490 => devices.GetDefaultAudioEndpoint(flow, eCommunications), // E_NOTFOUND
                _ => Err(err),
            })?;
        let id = take(device.GetId()?);
        Ok((device, id))
    }

    /// The position of the default device among the active ones, as the DSP counts them.
    unsafe fn default_index(devices: &IMMDeviceEnumerator, flow: EDataFlow, what: What) -> Result<(IMMDevice, u32, String), Said> {
        let (default, id) = endpoint(devices, flow).map_err(fail(what))?;
        let all = devices.EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE).map_err(fail(what))?;
        for n in 0..all.GetCount().map_err(fail(what))? {
            if take(all.Item(n).map_err(fail(what))?.GetId().map_err(fail(what))?) == id {
                return Ok((default, n, id));
            }
        }
        Err(said!("core.device.notActive", what = what()))
    }

    unsafe fn take(id: PWSTR) -> String {
        let text = id.to_string().unwrap_or_default();
        CoTaskMemFree(Some(id.0 as *const _));
        text
    }

    /// Asks Windows for the microphone the way any capture does, so the privacy switch answers before the DSP.
    unsafe fn check_microphone(mic: &IMMDevice) -> Result<(), Said> {
        let what = MIC_START;
        let client: IAudioClient = mic.Activate(CLSCTX_ALL, None).map_err(fail(what))?;
        let format = client.GetMixFormat().map_err(fail(what))?;
        let result = client.Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 1_000_000, 0, format, None);
        CoTaskMemFree(Some(format as *const _));
        result.map_err(fail(what))
    }

    /// The speaker: Qwen's 24 kHz audio, converted by Windows to the device's own format.
    struct Speaker {
        client: IAudioClient,
        render: IAudioRenderClient,
        size: u32,
    }

    impl Speaker {
        unsafe fn open(device: &IMMDevice) -> Result<Self, Said> {
            let what = SPEAKER_START;
            let client: IAudioClient = device.Activate(CLSCTX_ALL, None).map_err(fail(what))?;
            if let Ok(client2) = client.cast::<IAudioClient2>() {
                // Lets the driver apply its own communications effects too; the DSP does not depend on it.
                let properties = AudioClientProperties {
                    cbSize: std::mem::size_of::<AudioClientProperties>() as u32,
                    bIsOffload: false.into(),
                    eCategory: AudioCategory_Communications,
                    Options: AUDCLNT_STREAMOPTIONS_NONE,
                };
                let _ = client2.SetClientProperties(&properties);
            }
            let flags = AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
            client
                .Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 10_000_000, 0, &mono_pcm16(PLAY_RATE), None)
                .map_err(fail(what))?;
            let size = client.GetBufferSize().map_err(fail(what))?;
            let render = client.GetService::<IAudioRenderClient>().map_err(fail(what))?;
            let speaker = Self { client, render, size };
            speaker.write_silence(PLAY_RATE * KEEP_QUEUED_MS / 1000).map_err(fail(what))?;
            speaker.client.Start().map_err(fail(what))?;
            Ok(speaker)
        }

        unsafe fn room(&self) -> WinResult<u32> {
            Ok(self.size.saturating_sub(self.client.GetCurrentPadding()?))
        }

        unsafe fn queued(&self) -> WinResult<u32> {
            self.client.GetCurrentPadding()
        }

        unsafe fn write(&self, bytes: &[u8]) -> WinResult<()> {
            let frames = (bytes.len() / 2) as u32;
            let buffer = self.render.GetBuffer(frames)?;
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), buffer, frames as usize * 2);
            self.render.ReleaseBuffer(frames, 0)
        }

        unsafe fn write_silence(&self, frames: u32) -> WinResult<()> {
            let frames = frames.min(self.room()?);
            if frames > 0 {
                self.render.GetBuffer(frames)?;
                self.render.ReleaseBuffer(frames, AUDCLNT_BUFFERFLAGS_SILENT.0 as u32)?;
            }
            Ok(())
        }

        /// Drops everything queued at the device: the person interrupted.
        unsafe fn cut(&self) -> WinResult<()> {
            self.client.Stop()?;
            self.client.Reset()?;
            self.write_silence(PLAY_RATE * KEEP_QUEUED_MS / 1000)?;
            self.client.Start()
        }
    }

    impl Drop for Speaker {
        fn drop(&mut self) {
            // SAFETY: stops the stream this speaker started.
            let _ = unsafe { self.client.Stop() };
        }
    }

    /// One buffer the DSP fills with microphone audio.
    #[implement(IMediaBuffer)]
    struct Buffer {
        data: Box<[AtomicU8]>,
        length: AtomicU32,
    }

    impl Buffer {
        fn new(capacity: usize) -> Self {
            Self { data: (0..capacity).map(|_| AtomicU8::new(0)).collect(), length: AtomicU32::new(0) }
        }
    }

    impl IMediaBuffer_Impl for Buffer_Impl {
        fn SetLength(&self, length: u32) -> WinResult<()> {
            if length as usize > self.data.len() {
                return Err(E_INVALIDARG.into());
            }
            self.length.store(length, Ordering::Release);
            Ok(())
        }
        fn GetMaxLength(&self) -> WinResult<u32> {
            Ok(self.data.len() as u32)
        }
        fn GetBufferAndLength(&self, buffer: *mut *mut u8, length: *mut u32) -> WinResult<()> {
            // SAFETY: the DSP passes valid out pointers or null. It and this worker use the bytes in turn, never at once.
            unsafe {
                if !buffer.is_null() {
                    *buffer = self.data.as_ptr().cast::<u8>().cast_mut();
                }
                if !length.is_null() {
                    *length = self.length.load(Ordering::Acquire);
                }
            }
            Ok(())
        }
    }

    /// The microphone with the app's own voice removed.
    struct EchoCancelled {
        dsp: IMediaObject,
        buffer: IMediaBuffer,
        framer: Framer,
    }

    /// The DSP and its settings, in the mode the app uses, before any device is chosen.
    unsafe fn voice_capture() -> WinResult<(IMediaObject, IPropertyStore)> {
        let dsp: IMediaObject = CoCreateInstance(&CWMAUDIOAEC, None, CLSCTX_INPROC_SERVER)?;
        let properties: IPropertyStore = dsp.cast()?;
        properties.SetValue(&SYSTEM_MODE, &PROPVARIANT::from(SINGLE_CHANNEL_AEC))?;
        properties.SetValue(&FEATURE_MODE, &PROPVARIANT::from(true))?;
        properties.SetValue(&GAIN_CONTROL, &PROPVARIANT::from(true))?;
        Ok((dsp, properties))
    }

    /// Fills a buffer of `capacity` bytes the way the DSP does, then reads it back; `None` when it refuses the length.
    #[cfg(test)]
    pub(super) fn through_the_buffer(capacity: usize, bytes: &[u8]) -> Option<Vec<u8>> {
        let buffer: IMediaBuffer = Buffer::new(capacity).into();
        let (mut data, mut length) = (std::ptr::null_mut(), 0);
        // SAFETY: only bytes within the buffer's own maximum are written and read, on this thread.
        unsafe {
            assert_eq!(buffer.GetMaxLength().expect("a maximum"), capacity as u32);
            buffer.SetLength(bytes.len() as u32).ok()?;
            buffer.GetBufferAndLength(Some(&mut data), None).expect("the data");
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), data, bytes.len());
            buffer.GetBufferAndLength(Some(&mut data), Some(&mut length)).expect("the data and its length");
            Some(std::slice::from_raw_parts(data, length as usize).to_vec())
        }
    }

    /// What the DSP says of itself once set up: (feature mode, noise suppression, gain control). Opens no microphone.
    #[cfg(test)]
    pub(super) fn capture_features() -> Result<(bool, i32, bool), Said> {
        const NOISE_SUPPRESSION: PROPERTYKEY = PROPERTYKEY { fmtid: AEC_KEYS, pid: 8 };
        let _com = Com::init()?;
        // SAFETY: the objects are created, read and released on this thread.
        let read = || unsafe {
            let (_dsp, properties) = voice_capture()?;
            WinResult::Ok((
                bool::try_from(&properties.GetValue(&FEATURE_MODE)?)?,
                i32::try_from(&properties.GetValue(&NOISE_SUPPRESSION)?)?,
                bool::try_from(&properties.GetValue(&GAIN_CONTROL)?)?,
            ))
        };
        read().map_err(fail(SETTINGS_UNREAD))
    }

    impl EchoCancelled {
        unsafe fn open(render: u32, capture: u32) -> Result<Self, Said> {
            let what = ECHO_START;
            let (dsp, properties) = voice_capture().map_err(fail(what))?;
            properties
                .SetValue(&DEVICE_INDEXES, &PROPVARIANT::from(device_indexes(render, capture)))
                .map_err(fail(what))?;
            let mut format = mono_pcm16(MIC_RATE);
            let kind = DMO_MEDIA_TYPE {
                majortype: MEDIATYPE_AUDIO,
                subtype: MEDIASUBTYPE_PCM,
                bFixedSizeSamples: true.into(),
                bTemporalCompression: false.into(),
                lSampleSize: 2,
                formattype: FORMAT_WAVEFORMATEX,
                pUnk: std::mem::ManuallyDrop::new(None),
                cbFormat: std::mem::size_of::<WAVEFORMATEX>() as u32,
                pbFormat: &mut format as *mut WAVEFORMATEX as *mut u8,
            };
            dsp.SetOutputType(0, Some(&kind), 0).map_err(fail(what))?;
            dsp.AllocateStreamingResources().map_err(fail(what))?;
            // One second of room: far more than one pull at the loop's pace.
            let buffer: IMediaBuffer = Buffer::new(MIC_RATE as usize * 2).into();
            Ok(Self { dsp, buffer, framer: Framer::new(MIC_RATE as f64) })
        }

        /// Hands every complete frame the DSP has to `sink`.
        unsafe fn pull(&mut self, sink: &FrameSink) -> Result<(), Said> {
            loop {
                self.buffer.SetLength(0).map_err(fail(MIC_STOPPED))?;
                let mut out = [DMO_OUTPUT_DATA_BUFFER {
                    pBuffer: std::mem::ManuallyDrop::new(Some(self.buffer.clone())),
                    ..Default::default()
                }];
                let mut status = 0;
                let result = self.dsp.ProcessOutput(0, &mut out, &mut status);
                let flags = out[0].dwStatus;
                std::mem::ManuallyDrop::drop(&mut out[0].pBuffer);
                match result {
                    Err(e) if e.code() == NO_ACTIVE_RENDER_STREAM => return Ok(()),
                    Err(e) => return Err(fail(MIC_STOPPED)(e)),
                    Ok(()) => {}
                }
                let (mut data, mut length) = (std::ptr::null_mut(), 0);
                self.buffer.GetBufferAndLength(Some(&mut data), Some(&mut length)).map_err(fail(MIC_STOPPED))?;
                if length > 0 {
                    let samples = pcm16_to_f32(std::slice::from_raw_parts(data, length as usize));
                    let heard_at = now_ns().saturating_sub(samples.len() as u64 * 1_000_000_000 / MIC_RATE as u64);
                    for frame in self.framer.push(&samples, heard_at) {
                        sink(&frame);
                    }
                }
                if flags & DMO_OUTPUT_DATA_BUFFERF_INCOMPLETE.0 as u32 == 0 {
                    return Ok(());
                }
            }
        }
    }

    impl Drop for EchoCancelled {
        fn drop(&mut self) {
            // SAFETY: releases what `open` allocated.
            let _ = unsafe { self.dsp.FreeStreamingResources() };
        }
    }

    /// One worker runs both directions: the DSP needs the speaker playing to take it as its reference.
    pub(in crate::voice) fn duplex(
        sink: FrameSink,
        output: crate::voice::duplex::Output,
        generation: &AtomicU64,
        stopped: &AtomicBool,
        overflow: &AtomicBool,
    ) -> Result<(), Said> {
        if stopped.load(Ordering::Acquire) {
            return Ok(());
        }
        let _com = Com::init()?;
        let recording = std::env::var_os(WAV_VARIABLE).filter(|v| !v.is_empty());
        // SAFETY: every COM object below is created, used and released on this worker thread.
        let failure = unsafe {
            let devices: IMMDeviceEnumerator =
                CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(fail(AUDIO_START))?;
            let speaker_device = default_index(&devices, eRender, NO_SPEAKER);
            let mut active = None;
            let (speaker, mut mic, done) = match recording {
                Some(path) => {
                    // Development only: a recording replaces the microphone; a missing speaker plays nowhere.
                    let speaker = match speaker_device {
                        Ok((device, _, _)) => Some(Speaker::open(&device)?),
                        Err(_) => None,
                    };
                    let done = Arc::new(AtomicBool::new(false));
                    frames::play_file(std::path::Path::new(&path), sink.clone(), done.clone())?;
                    (speaker, None, Some(done))
                }
                None => {
                    let (render_device, render, output_id) = speaker_device?;
                    let (mic_device, capture, input_id) = default_index(&devices, eCapture, NO_MICROPHONE)?;
                    active = Some((&devices, output_id, input_id));
                    check_microphone(&mic_device)?;
                    if stopped.load(Ordering::Acquire) {
                        return Ok(());
                    }
                    let speaker = Speaker::open(&render_device)?;
                    (Some(speaker), Some(EchoCancelled::open(render, capture)?), None)
                }
            };
            let result = run((speaker.as_ref(), mic.as_mut()), active, &sink, &output, generation, stopped, overflow);
            if let Some(done) = done {
                done.store(true, Ordering::Release);
            }
            result.err()
        };
        if stopped.load(Ordering::Acquire) {
            Ok(())
        } else if let Some(reason) = failure {
            Err(reason)
        } else if overflow.load(Ordering::Acquire) {
            Err(said!("core.device.overflow"))
        } else {
            Err(said!("core.device.stopped"))
        }
    }

    unsafe fn run(
        audio: (Option<&Speaker>, Option<&mut EchoCancelled>),
        active: Option<(&IMMDeviceEnumerator, String, String)>,
        sink: &FrameSink,
        output: &crate::voice::duplex::Output,
        generation: &AtomicU64,
        stopped: &AtomicBool,
        overflow: &AtomicBool,
    ) -> Result<(), Said> {
        let played = fail(SPEAKER_STOPPED);
        let (speaker, mut mic) = audio;
        let mut checked = std::time::Instant::now();
        let mut pending = Pending::default();
        let mut current = generation.load(Ordering::Acquire);
        while !stopped.load(Ordering::Acquire) && !overflow.load(Ordering::Acquire) {
            // The previous device can remain valid after switching headphones. Check both endpoints
            // on this COM worker and let duplex reopen the microphone and echo reference together.
            if let Some((devices, render, capture)) = &active {
                if checked.elapsed() >= Duration::from_secs(1) {
                    checked = std::time::Instant::now();
                    if endpoint(devices, eRender).map_err(fail(NO_SPEAKER))?.1 != *render
                        || endpoint(devices, eCapture).map_err(fail(NO_MICROPHONE))?.1 != *capture
                    {
                        return Err(said!("core.device.changed"));
                    }
                }
            }
            if let Some(mic) = mic.as_deref_mut() {
                mic.pull(sink)?;
            }
            let seq = generation.load(Ordering::Acquire);
            if seq != current {
                current = seq;
                pending.clear();
                if let Some(speaker) = speaker {
                    speaker.cut().map_err(&played)?;
                }
            }
            let room = match speaker {
                Some(speaker) => speaker.room().map_err(&played)? as usize,
                None => usize::MAX,
            };
            if room > 0 {
                if pending.at >= pending.bytes.len() {
                    // Wait for a reply packet only as long as the microphone can go without a pull.
                    match output.recv_timeout(Duration::from_millis(5)) {
                        Some((seq, bytes)) if seq == current => pending = Pending { seq, bytes, at: 0 },
                        _ => {}
                    }
                }
                if pending.seq == current {
                    if let Some(chunk) = pending.take(room) {
                        if let Some(speaker) = speaker {
                            speaker.write(chunk).map_err(&played)?;
                        }
                    }
                }
            } else {
                std::thread::sleep(Duration::from_millis(5));
            }
            if let Some(speaker) = speaker {
                // Keep a stream playing for the DSP's reference when no reply is being said.
                let missing = silence_needed(speaker.queued().map_err(&played)?);
                if missing > 0 {
                    speaker.write_silence(missing).map_err(&played)?;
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
    fn the_dsp_gets_the_render_index_high_and_the_capture_index_low() {
        assert_eq!(device_indexes(0, 0), 0);
        assert_eq!(device_indexes(1, 2), 0x0001_0002);
        assert_eq!(device_indexes(3, 0xffff_0001), 0x0003_0001);
    }

    #[test]
    fn silence_only_fills_the_gap_in_the_playback_buffer() {
        assert_eq!(silence_needed(0), 960);
        assert_eq!(silence_needed(480), 480);
        assert_eq!(silence_needed(960), 0);
        assert_eq!(silence_needed(1920), 0);
    }

    #[test]
    fn replies_are_16_bit_little_endian() {
        assert_eq!(pcm16_to_f32(&[0x00, 0x40, 0x00, 0xC0, 0xFF]), vec![0.5, -0.5]);
    }

    #[test]
    fn a_reply_packet_goes_out_in_pieces_that_fit() {
        let mut pending = Pending { seq: 1, bytes: vec![1, 0, 2, 0, 3, 0], at: 0 };
        assert_eq!(pending.take(2), Some(&[1, 0, 2, 0][..]));
        assert_eq!(pending.take(2), Some(&[3, 0][..]));
        assert_eq!(pending.take(2), None);
        pending.bytes = vec![4, 0];
        pending.clear();
        assert_eq!(pending.take(1), None);
    }

    #[test]
    fn the_privacy_switch_is_the_denied_reason_and_other_errors_keep_their_code() {
        assert!(describe(SPEAKER_STOPPED, 0x8007_0005_u32 as i32, "Access denied").english().contains("speaker"));
        assert_eq!(describe(MIC_START, 0x8007_0005_u32 as i32, "Access is denied."), super::super::denied_mic());
        assert!(describe(NO_MICROPHONE, 0x8007_0490_u32 as i32, "").english().contains("no device was found"));
        let other = describe(ECHO_START, 0x8004_0154_u32 as i32, "Class not registered.");
        assert_eq!(other.english(), "Echo cancellation could not start: Class not registered (0x80040154).");
    }

    #[cfg(windows)]
    #[test]
    fn the_microphone_buffer_returns_what_was_written_and_refuses_more_than_it_holds() {
        assert_eq!(device::through_the_buffer(4, &[1, 2, 3, 4]), Some(vec![1, 2, 3, 4]));
        assert_eq!(device::through_the_buffer(4, &[5, 6]), Some(vec![5, 6]));
        assert_eq!(device::through_the_buffer(4, &[0; 5]), None);
    }

    #[cfg(windows)]
    #[test]
    fn the_microphone_has_gain_control_and_keeps_noise_suppression() {
        match device::capture_features() {
            Ok(features) => assert_eq!(features, (true, 1, true), "(feature mode, noise suppression, gain control)"),
            // A Windows Server image has no Voice Capture DSP: its class is not registered.
            Err(why) => {
                assert!(why.english().contains("0x80040154"), "{why}");
                eprintln!("Not checked: this Windows has no Voice Capture DSP.");
            }
        }
    }
}
