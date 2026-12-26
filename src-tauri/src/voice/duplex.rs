//! Cloud voice audio never travels through a webview or a remote client.
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use super::frames::{Frame, FrameSink};
use crate::said::Said;
use base64::{engine::general_purpose::STANDARD, Engine};

pub(crate) type SendLine = Arc<dyn Fn(&str) + Send + Sync>;
/// The line that tells the bridge the microphone or speaker stopped: the device's own reason, and whether it was
/// the microphone permission (only then does the panel point to System Settings).
fn failed(reason: &Said) -> String {
    let mut line = serde_json::json!({"dir": "command", "type": "voice_device_failed"});
    reason.put(&mut line, "reason");
    // The bridge takes no longer one.
    line["reason"] = reason.english().chars().take(300).collect::<String>().into();
    if is_denied(reason) {
        line["denied"] = true.into();
    }
    line.to_string()
}

fn is_denied(reason: &Said) -> bool {
    reason.code().is_some() && reason.code() == super::denied_mic().code()
}

/// The line that tells the bridge that nobody listens until the device is open again: what is said now is lost.
const REOPENS: &str = r#"{"dir":"command","type":"voice_device_reopens"}"#;
/// How often in a row a device that stopped by itself is opened again, and the wait before each: headphones that go on
/// or off stop the old device before the new one is ready.
const REOPEN_TRIES: u32 = 5;
const REOPEN_WAIT: Duration = Duration::from_millis(if cfg!(test) { 10 } else { 500 });
/// A device that ran this long gets all its tries again.
const STEADY: Duration = Duration::from_secs(10);

#[derive(Default)]
pub(crate) struct Duplex {
    #[cfg(test)]
    test_device: Mutex<Option<Device>>,
    requested: AtomicBool,
    active: Mutex<Option<Stream>>,
}

#[derive(Default)]
struct Stream {
    stopped: Arc<AtomicBool>,
    generation: Arc<AtomicU64>,
    speaker: Output,
}

type Packet = (u64, Vec<u8>);
pub(super) type Output = Arc<Playback>;
/// 200 s of a reply (24 kHz, 16 bit). The bridge sends at most 180 s ahead (`PLAYER_MAX_S` in voice_overlap.py), so only
/// a speaker that stopped taking audio fills this.
const MAX_QUEUED: usize = 200 * 48000;

/// Reply audio waiting for the player. `bytes` counts each packet's own cost too, so tiny packets are bounded as well.
#[derive(Default)]
struct Queue {
    packets: VecDeque<Packet>,
    bytes: usize,
    full: bool,
}

impl Queue {
    #[cfg(any(test, target_os = "macos", windows))]
    fn is_empty(&self) -> bool {
        self.packets.is_empty()
    }
}

fn cost(packet: &Packet) -> usize {
    packet.1.len() + std::mem::size_of::<Packet>()
}

/// The bridge never waits for space. The player releases the lock before waiting or scheduling audio.
#[derive(Default)]
pub(super) struct Playback {
    queue: Mutex<Queue>,
    ready: Condvar,
}

impl Playback {
    fn clear(&self) {
        *self.queue.lock().unwrap() = Queue::default();
        self.ready.notify_one();
    }

    fn take(&self, packet: Packet) {
        if self.push(packet) {
            eprintln!("openSkydive: too much of a voice reply waits for the speaker: the rest of it is not played");
        }
    }

    /// Whether this is the first packet left out. Once full, nothing is taken until what waits has been played: a
    /// reply ends early and never skips words.
    fn push(&self, packet: Packet) -> bool {
        let mut queue = self.queue.lock().unwrap();
        let size = queue.bytes + cost(&packet);
        if queue.full || size > MAX_QUEUED {
            return !std::mem::replace(&mut queue.full, true);
        }
        queue.bytes = size;
        queue.packets.push_back(packet);
        self.ready.notify_one();
        false
    }

    #[cfg(any(test, target_os = "macos", windows))]
    pub(super) fn recv_timeout(&self, timeout: std::time::Duration) -> Option<Packet> {
        let mut queue = self.queue.lock().unwrap();
        if queue.is_empty() && !timeout.is_zero() {
            // A cut may wake us without a packet so the player can stop immediately.
            queue = self.ready.wait_timeout(queue, timeout).unwrap().0;
        }
        let packet = queue.packets.pop_front()?;
        queue.bytes -= cost(&packet);
        queue.full &= !queue.is_empty();
        Some(packet)
    }

    #[cfg(test)]
    fn try_recv(&self) -> Result<Packet, mpsc::TryRecvError> {
        self.recv_timeout(std::time::Duration::ZERO)
            .ok_or(mpsc::TryRecvError::Empty)
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        self.stopped.store(true, Ordering::Release);
        self.speaker.clear();
    }
}

fn encode(frame: &Frame) -> String {
    let bytes: Vec<_> = frame
        .samples
        .iter()
        .flat_map(|x| ((*x * 32768.0) as i16).to_le_bytes())
        .collect();
    format!(
        r#"{{"dir":"command","type":"voice_pcm","pcm":"{}"}}"#,
        STANDARD.encode(bytes)
    )
}

impl Duplex {
    pub fn request(&self) {
        self.requested.store(true, Ordering::Release);
    }

    /// Whether the page asked for the microphone and has not taken that back: it is open, or opens on `voice_ready`.
    fn wanted(&self) -> bool {
        self.requested.load(Ordering::Acquire) || self.active.lock().unwrap().is_some()
    }

    /// Whether this line of the bridge ends dictation, as Cloud voice is on. A late "on" of a voice that was called off
    /// does not: its microphone stays shut.
    pub fn takes_over(&self, line: &str) -> bool {
        let on = |value: serde_json::Value| value["type"] == "live_voice" && value["on"] == true;
        line.contains("live_voice") && serde_json::from_str(line).is_ok_and(on) && self.wanted()
    }

    pub fn stop(&self) -> bool {
        let pending = self.requested.swap(false, Ordering::AcqRel);
        self.stop_device() || pending
    }

    pub fn stop_device(&self) -> bool {
        self.active.lock().unwrap().take().is_some()
    }

    fn cut(&self) {
        if let Some(stream) = self.active.lock().unwrap().as_ref() {
            // Invalidate audio already in the player's hands, and reclaim every queued slot before the next reply.
            stream.generation.fetch_add(1, Ordering::AcqRel);
            stream.speaker.clear();
        }
    }

    pub fn receive(&self, line: &str, send: SendLine) -> bool {
        if !line.contains("voice_") && !line.contains("live_voice") && self.active.lock().unwrap().is_none() {
            return false;
        }
        let Ok(value) = serde_json::from_str::<serde_json::Value>(line) else {
            return false;
        };
        match value["type"].as_str() {
            Some("live_voice") => {
                let mut active = self.active.lock().unwrap();
                if value["on"] != true {
                    active.take();
                    if !value["reason"].as_str().unwrap_or_default().is_empty() {
                        self.requested.store(false, Ordering::Release);
                    }
                }
                false
            }
            Some("voice_ready") => {
                let mut active = self.active.lock().unwrap();
                if active.is_none() && self.requested.swap(false, Ordering::AcqRel) {
                    #[cfg(test)]
                    let device = self.test_device.lock().unwrap().unwrap_or(unavailable);
                    #[cfg(all(not(test), target_os = "macos"))]
                    let device = super::macos::guarded_duplex;
                    #[cfg(all(not(test), windows))]
                    let device = super::windows::duplex;
                    #[cfg(all(not(test), not(target_os = "macos"), not(windows)))]
                    let device = unavailable;
                    *active = Some(Stream::start(send, device));
                }
                true
            }
            Some("stopped" | "failed" | "done") => {
                self.cut();
                false
            }
            Some("voice_cut") => {
                self.cut();
                true
            }
            Some("voice_audio") => {
                if let Some(stream) = self.active.lock().unwrap().as_ref() {
                    let seq = stream.generation.load(Ordering::Acquire);
                    if let Some(data) = value["pcm"].as_str().filter(|s| s.len() <= 12800) {
                        if let Ok(bytes) = STANDARD.decode(data) {
                            if !bytes.is_empty() && bytes.len() % 2 == 0 {
                                stream.speaker.take((seq, bytes));
                            }
                        }
                    }
                }
                true
            }
            _ => false,
        }
    }
}

type Device = fn(FrameSink, Output, &AtomicU64, &AtomicBool, &AtomicBool) -> Result<(), Said>;

#[cfg(any(test, not(any(target_os = "macos", windows))))]
fn unavailable(_: FrameSink, _: Output, _: &AtomicU64, _: &AtomicBool, _: &AtomicBool) -> Result<(), Said> {
    Err(said!("core.device.none"))
}

/// How often the device may still be opened again: all its tries after its first sound and whenever it ran for long.
/// One that never gave a sound gets none.
fn tries_after(left: Option<u32>, worked: bool, ran: Duration) -> u32 {
    match left {
        Some(left) if !worked || ran < STEADY => left,
        None if !worked => 0,
        _ => REOPEN_TRIES,
    }
}

/// Runs the device until voice stops, and opens it again when it stops by itself (`tries_after`). One with no permission,
/// or that fell behind, is not opened again. The error is the last opening's.
fn keep_open(
    mut run: impl FnMut() -> Result<(), Said>,
    heard: &AtomicBool,
    stopped: &AtomicBool,
    overflow: &AtomicBool,
    lost: impl Fn(),
) -> Result<(), Said> {
    let mut left = None;
    while !stopped.load(Ordering::Acquire) {
        let opened = Instant::now();
        let Err(reason) = run() else { return Ok(()) };
        let worked = heard.swap(false, Ordering::AcqRel);
        let tries = tries_after(left, worked, opened.elapsed());
        if tries == 0 || is_denied(&reason) || overflow.load(Ordering::Acquire) {
            return Err(reason);
        }
        left = Some(tries - 1);
        if worked {
            lost();
        }
        eprintln!("openSkydive: the voice device stopped, opening it again: {reason}");
        std::thread::sleep(REOPEN_WAIT);
    }
    Ok(())
}

impl Stream {
    fn start(send: SendLine, device: Device) -> Self {
        let stream = Self::default();
        let stopped = stream.stopped.clone();
        let generation = stream.generation.clone();
        let rx = stream.speaker.clone();
        std::thread::spawn(move || {
            // Neither the real-time tap nor the playback loop can block on bridge stdin.
            // None: the device stopped after the frames before it.
            let (tx, frames) = mpsc::sync_channel::<Option<Frame>>(25);
            let gap = tx.clone();
            let heard = Arc::new(AtomicBool::new(false));
            let any = heard.clone();
            let overflow = Arc::new(AtomicBool::new(false));
            let full = overflow.clone();
            let sink: FrameSink = Arc::new(move |frame| {
                any.store(true, Ordering::Release);
                if tx.try_send(Some(frame.clone())).is_err() {
                    full.store(true, Ordering::Release);
                }
            });
            let done = stopped.clone();
            let writer = send.clone();
            std::thread::spawn(move || {
                while let Ok(frame) = frames.recv() {
                    if done.load(Ordering::Acquire) {
                        break;
                    }
                    match frame {
                        Some(frame) => writer(&encode(&frame)),
                        None => writer(REOPENS),
                    }
                }
            });
            let run = || device(sink.clone(), rx.clone(), &generation, &stopped, &overflow);
            let lost = || drop(gap.send(None));
            if let Err(reason) = keep_open(run, &heard, &stopped, &overflow, lost) {
                if !stopped.swap(true, Ordering::AcqRel) {
                    send(&failed(&reason));
                }
            }
        });
        stream
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ON: &str = r#"{"dir":"event","type":"voice_ready"}"#;
    const OFF: &str = r#"{"dir":"event","type":"live_voice","on":false}"#;
    const AUDIO: &str = r#"{"dir":"event","type":"voice_audio","pcm":"AQA="}"#;

    #[test]
    fn permission_failure_requires_a_fresh_request_and_never_opens_a_real_device() {
        let device = Duplex::default();
        let (tx, rx) = mpsc::channel();
        let send: SendLine = Arc::new(move |line| tx.send(line.to_owned()).unwrap());
        device.receive(ON, send.clone());
        assert!(device.active.lock().unwrap().is_none());
        for _ in 0..2 {
            device.request();
            device.receive(ON, send.clone());
            let line = rx.recv_timeout(Duration::from_secs(2)).unwrap();
            let value: serde_json::Value = serde_json::from_str(&line).unwrap();
            assert_eq!(value["type"], "voice_device_failed");
            assert_eq!(value["reason"], "Audio unavailable");
            assert!(value.get("denied").is_none());
            device.receive(OFF, send.clone());
            assert!(device.receive(AUDIO, send.clone()));
            assert!(device.active.lock().unwrap().is_none());
        }
    }

    #[test]
    fn only_the_microphone_permission_is_reported_as_denied() {
        let denied: serde_json::Value = serde_json::from_str(&failed(&super::super::denied_mic())).unwrap();
        assert_eq!(denied["denied"], true);
        let engine: serde_json::Value =
            serde_json::from_str(&failed(&said!("core.device.echoNotStarted", why = "error -10875"))).unwrap();
        assert_eq!(engine["say"]["reason"]["code"], "core.device.echoNotStarted");
        let english: serde_json::Value = serde_json::from_str(&failed(&super::super::denied_mic().english().into())).unwrap();
        assert!(english.get("denied").is_none(), "the words alone decide nothing");
        assert!(engine.get("denied").is_none() && engine["reason"].as_str().unwrap().contains("-10875"));
        assert_eq!(failed(&"x".repeat(400).into()).matches('x').count(), 300);
    }

    const VOICE_ON: &str = r#"{"dir":"event","type":"live_voice","on":true}"#;

    #[test]
    fn only_a_voice_that_is_still_wanted_ends_dictation() {
        let device = Duplex::default();
        assert!(!device.takes_over(VOICE_ON));
        device.request();
        assert!(device.takes_over(VOICE_ON));
        let other = r#"{"dir":"event","type":"voice_intent","text":"live_voice","on":true}"#;
        assert!([OFF, other, "live_voice", ON].iter().all(|line| !device.takes_over(line)));
        device.stop();
        assert!(!device.takes_over(VOICE_ON));
    }

    const UNPLUGGED: &str = "The audio device stopped (it may have been unplugged or taken by another app).";

    /// Openings of a device that gives `frames` each time and then stops with `reason`; how `keep_open` ended, how often
    /// it opened the device and how often the bridge was told of lost sound.
    fn openings(frames: fn(u32) -> bool, ends: fn(u32) -> Result<(), Said>) -> (Result<(), Said>, u32, u32) {
        let (heard, stopped, overflow) = (AtomicBool::new(false), AtomicBool::new(false), AtomicBool::new(false));
        let (opened, told) = (std::cell::Cell::new(0), std::cell::Cell::new(0));
        let run = || {
            opened.set(opened.get() + 1);
            if frames(opened.get()) {
                heard.store(true, Ordering::Release);
            }
            ends(opened.get())
        };
        let ended = keep_open(run, &heard, &stopped, &overflow, || told.set(told.get() + 1));
        (ended, opened.get(), told.get())
    }

    #[test]
    fn a_device_that_stops_by_itself_is_opened_again() {
        let ends = |n| if n < 4 { Err(UNPLUGGED.into()) } else { Ok(()) };
        // The new device is not ready at the second and third opening: the sound was lost once.
        assert_eq!(openings(|n| n == 1 || n == 4, ends), (Ok(()), 4, 1));
    }

    #[test]
    fn a_device_that_keeps_stopping_ends_voice_with_its_reason() {
        let stops = |_| Err(UNPLUGGED.into());
        assert_eq!(
            openings(|n| n == 1, stops),
            (Err(UNPLUGGED.into()), 1 + REOPEN_TRIES, 1)
        );
        assert_eq!(
            openings(|_| true, stops),
            (Err(UNPLUGGED.into()), 1 + REOPEN_TRIES, REOPEN_TRIES)
        );
    }

    #[test]
    fn only_a_device_that_ran_for_long_gets_all_its_tries_again() {
        let short = STEADY - Duration::from_nanos(1);
        assert_eq!(
            [(true, STEADY), (true, short), (false, STEADY)].map(|(w, ran)| tries_after(Some(2), w, ran)),
            [5, 2, 2]
        );
        assert_eq!([true, false].map(|worked| tries_after(None, worked, short)), [5, 0]);
    }

    #[test]
    fn a_device_that_never_worked_or_lost_its_permission_is_not_opened_again() {
        assert_eq!(
            openings(|_| false, |_| Err(UNPLUGGED.into())),
            (Err(UNPLUGGED.into()), 1, 0)
        );
        let denied = || Err(super::super::denied_mic());
        assert_eq!(
            openings(|_| true, move |_| Err(super::super::denied_mic())),
            (denied(), 1, 0)
        );
    }

    #[test]
    fn voice_turned_off_or_too_slow_never_opens_the_device_again() {
        for (off, slow, ended) in [(true, false, Ok(())), (false, true, Err(UNPLUGGED.into()))] {
            let (heard, stopped, overflow) = (AtomicBool::new(false), AtomicBool::new(false), AtomicBool::new(false));
            let opened = std::cell::Cell::new(0);
            let run = || {
                opened.set(opened.get() + 1);
                for (flag, on) in [(&heard, true), (&stopped, off), (&overflow, slow)] {
                    flag.store(on, Ordering::Release);
                }
                Err(UNPLUGGED.into())
            };
            assert_eq!(
                (keep_open(run, &heard, &stopped, &overflow, || ()), opened.get()),
                (ended, 1)
            );
        }
    }

    #[test]
    fn the_bridge_is_told_of_the_gap_between_the_frames_of_the_two_devices() {
        static OPENED: AtomicU64 = AtomicU64::new(0);
        fn replugged(
            sink: FrameSink,
            _: Output,
            _: &AtomicU64,
            stopped: &AtomicBool,
            _: &AtomicBool,
        ) -> Result<(), Said> {
            let level = 0.25 * (1 + OPENED.fetch_add(1, Ordering::AcqRel)) as f32;
            sink(&Frame {
                samples: vec![level; 320],
                t_ns: 0,
            });
            if level > 0.25 {
                while !stopped.load(Ordering::Acquire) {
                    std::thread::sleep(Duration::from_millis(1));
                }
                return Ok(());
            }
            Err(UNPLUGGED.into())
        }
        let device = Duplex::default();
        *device.test_device.lock().unwrap() = Some(replugged);
        let (tx, rx) = mpsc::channel();
        device.request();
        device.receive(ON, Arc::new(move |line| tx.send(line.to_owned()).unwrap()));
        let lines: Vec<String> = (0..3)
            .map(|_| rx.recv_timeout(Duration::from_secs(2)).unwrap())
            .collect();
        let frame = |level: f32| {
            encode(&Frame {
                samples: vec![level; 320],
                t_ns: 0,
            })
        };
        assert_eq!(lines, [frame(0.25), REOPENS.to_string(), frame(0.5)]);
        device.stop();
        assert!(
            rx.recv_timeout(Duration::from_millis(100)).is_err(),
            "no failure is told once voice is off"
        );
    }

    #[test]
    fn closing_before_ready_revokes_even_a_late_permission_request() {
        let device = Duplex::default();
        device.request();
        assert!(device.stop());
        assert!(device.receive(ON, Arc::new(|_| panic!("revoked"))));
        assert!(device.active.lock().unwrap().is_none());
    }

    #[test]
    fn cut_makes_room_for_the_first_packet_of_a_new_reply() {
        let device = Duplex::default();
        let stream = Stream::default();
        let rx = stream.speaker.clone();
        let generation = stream.generation.clone();
        *device.active.lock().unwrap() = Some(stream);
        let send: SendLine = Arc::new(|_| panic!("unexpected input"));
        // The speaker has taken nothing of a reply longer than the queue when the next one arrives.
        for _ in 0..1100 {
            say(&device, &[1; 9600]);
        }
        assert!(rx.queue.lock().unwrap().full);
        assert!(device.receive(r#"{"type":"voice_cut"}"#, send.clone()));
        assert!(device.receive(r#"{"type":"voice_audio","pcm":"AgA="}"#, send.clone()));
        assert!(device.receive(r#"{"type":"voice_audio","pcm":"AwA="}"#, send));
        let current = generation.load(Ordering::Acquire);
        assert_eq!(rx.recv_timeout(Duration::from_millis(5)), Some((current, vec![2, 0])));
        assert_eq!(rx.try_recv().unwrap(), (current, vec![3, 0]));
        assert!(rx.try_recv().is_err());
    }

    /// A stream on `device` with nobody taking audio out of it, as when a reply comes far faster than it plays.
    fn waiting(device: &Duplex) -> (Output, Arc<AtomicU64>) {
        let stream = Stream::default();
        let ends = (stream.speaker.clone(), stream.generation.clone());
        *device.active.lock().unwrap() = Some(stream);
        ends
    }

    fn say(device: &Duplex, pcm: &[u8]) {
        let line = serde_json::json!({"type": "voice_audio", "pcm": STANDARD.encode(pcm)}).to_string();
        assert!(device.receive(&line, Arc::new(|_| panic!("unexpected input"))));
    }

    fn played(rx: &Output) -> Vec<u8> {
        (0..20_000)
            .map_while(|_| rx.try_recv().ok())
            .flat_map(|(_, pcm)| pcm)
            .collect()
    }

    #[test]
    fn a_long_reply_waits_whole_and_in_order_at_any_packet_size() {
        let reply: Vec<u8> = (0..180 * 24000)
            .flat_map(|n| ((n % 30000) as i16).to_le_bytes())
            .collect();
        for packet_ms in [10, 20, 40, 100, 200] {
            let device = Duplex::default();
            let (rx, _) = waiting(&device);
            for packet in reply.chunks(48 * packet_ms) {
                say(&device, packet);
            }
            assert!(played(&rx) == reply, "{packet_ms} ms packets");
        }
    }

    #[test]
    fn a_full_queue_ends_the_reply_there_and_takes_the_next_one_once_it_is_played() {
        for packet in [2, 960, 9568] {
            let device = Duplex::default();
            let (rx, _) = waiting(&device);
            let fits = MAX_QUEUED / (packet + std::mem::size_of::<Packet>());
            let sound = vec![1; packet];
            for _ in 0..fits {
                assert!(!rx.push((0, sound.clone())));
            }
            assert!(rx.push((0, sound.clone())), "the first one left out is told");
            assert!(!rx.push((0, sound.clone())), "and only that one");
            assert_eq!(rx.queue.lock().unwrap().packets.len(), fits);
            // Room for one packet is not taken by the rest of the reply that was cut short.
            assert!(rx.try_recv().is_ok());
            assert!(!rx.push((0, sound.clone())));
            assert_eq!(rx.queue.lock().unwrap().packets.len(), fits - 1);
            for _ in 1..fits {
                assert!(rx.try_recv().is_ok());
            }
            assert!(rx.try_recv().is_err());
            assert_eq!(rx.queue.lock().unwrap().bytes, 0);
            say(&device, &[7, 0]);
            assert_eq!(rx.try_recv().unwrap().1, [7, 0]);
        }
    }

    #[test]
    fn audio_stays_native_and_cut_invalidates_queued_samples() {
        let device = Duplex::default();
        let stream = Stream::default();
        let rx = stream.speaker.clone();
        let generation = stream.generation.clone();
        let stopped = stream.stopped.clone();
        *device.active.lock().unwrap() = Some(stream);
        assert!(device.takes_over(VOICE_ON));
        let send: SendLine = Arc::new(|_| panic!("unexpected input"));
        assert!(device.receive(AUDIO, send.clone()));
        // The player can already have taken a packet out of the queue when the cut arrives.
        let (seq, data) = rx.try_recv().unwrap();
        assert!(device.receive(AUDIO, send.clone()));
        assert!(device.receive(r#"{"type":"voice_cut"}"#, send.clone()));
        assert_ne!(seq, generation.load(Ordering::Acquire));
        assert_eq!(data, [1, 0]);
        assert!(rx.try_recv().is_err());
        assert!(device.receive(AUDIO, send.clone()));
        device.stop();
        assert!(stopped.load(Ordering::Acquire));
        assert!(device.receive(AUDIO, send));
        assert!(rx.try_recv().is_err());
    }

    #[cfg(target_os = "macos")]
    mod replay {
        include!(concat!(env!("CARGO_MANIFEST_DIR"), "/../qa/replay/duplex_native.rs"));
    }

    #[cfg(windows)]
    mod replay_windows {
        include!(concat!(env!("CARGO_MANIFEST_DIR"), "/../qa/replay/duplex_windows.rs"));
    }
}
