//! Speech to text on this computer, for the bar's microphone.
//!
//! The webview's own speech recognition gives no text inside the app's WKWebView, so on macOS the app
//! listens itself: the microphone (or a recording, see [`frames`]) gives 16 kHz frames, and the system's
//! speech recogniser turns them into text, on this Mac only. The bar gets `voice-text` events with what was
//! heard so far and, at the end of a sentence, the final text; `voice-ended` says why listening stopped.

pub mod frames;
pub(crate) mod duplex;
#[cfg(target_os = "macos")]
mod macos;
#[cfg(target_os = "macos")]
pub(crate) use macos::microphone_check;
#[cfg(any(windows, test))]
mod windows;

use std::collections::VecDeque;
#[cfg(any(target_os = "macos", test))]
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager};

use crate::said::Said;

/// Text heard so far in one sentence; `final` closes the sentence.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Heard {
    pub text: String,
    #[serde(rename = "final")]
    pub is_final: bool,
}

/// What listening reports to the bar.
#[derive(Debug, Clone, PartialEq)]
pub enum VoiceEvent {
    Text(Heard),
    /// Sound at the microphone, or its end. The first one says that the microphone is open.
    Sound(bool),
    /// Listening stopped on its own.
    Ended(Stopped),
}

/// Whether a stop lasts until the person changes something in System Settings, or may pass on its own.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum StopKind {
    /// A permission was refused, Dictation is off, or the language does not run on this Mac.
    Lasting,
    /// No microphone, an audio engine that would not start, a recognition that broke off: trying again may work.
    Passing,
}

/// Why listening stopped, sent to the bar as the `voice-ended` payload: the reason is for the person, the kind
/// tells the bar whether to keep the mic (it tries again the next time listening is asked for) or grey it out.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Stopped {
    pub reason: Said,
    pub kind: StopKind,
}

impl Stopped {
    pub fn lasting(reason: impl Into<Said>) -> Self {
        Self { reason: reason.into(), kind: StopKind::Lasting }
    }

    /// `what` went wrong this time; the reason adds how to try again.
    pub fn passing(what: impl Into<Said>) -> Self {
        let what = match what.into() {
            Said::Theirs(words) => Said::Theirs(sentence(&words) + "."),
            own => own,
        };
        Self { reason: said!("dictation.tryAgain", reason = what), kind: StopKind::Passing }
    }
}

/// The system's words without the full stop that some of its errors end with.
fn sentence(words: &str) -> String {
    words.trim().trim_end_matches('.').into()
}

pub type Events = Arc<dyn Fn(VoiceEvent) + Send + Sync>;

/// The macOS on-device recogniser's error domain, and its code for "Siri and Dictation are disabled".
const LSR_DOMAIN: &str = "kLSRErrorDomain";
const LSR_DICTATION_OFF: isize = 201;

/// Why recognition kept failing: Dictation off lasts until the person turns it on; anything else may pass, and is
/// told in the system's own words.
pub fn stopped_reason(domain: &str, code: isize, description: &str) -> Stopped {
    if domain == LSR_DOMAIN && code == LSR_DICTATION_OFF {
        return Stopped::lasting(said!("core.dictation.off"));
    }
    Stopped::passing(said!("core.dictation.stopped", description = sentence(description)))
}

/// Whether voice works here, and if not, why.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Status {
    pub available: bool,
    pub reason: Option<Said>,
}

impl Status {
    pub fn available() -> Self {
        Self { available: true, reason: None }
    }
    pub fn unavailable(reason: impl Into<Said>) -> Self {
        Self { available: false, reason: Some(reason.into()) }
    }
}

/// The microphone permission is off: the only device failure whose text points to System Settings.
#[cfg(not(windows))]
pub(crate) const DENIED_MIC: &str = english!("core.microphone.off");
/// Windows asks no question for desktop apps: the privacy switch alone decides, and the capture is refused.
#[cfg(windows)]
pub(crate) const DENIED_MIC: &str = english!("core.microphone.offOnWindows");

/// How long without new words ends a sentence when the recogniser has not said it is final.
pub const QUIET: Duration = Duration::from_millis(1500);

/// One sentence being heard: passes on new text, and closes the sentence on the recogniser's final result
/// or after [`QUIET`].
#[derive(Debug, Default)]
pub struct Utterance {
    text: String,
    last: Option<Instant>,
}

impl Utterance {
    /// A result from the recogniser. Returns what the bar should hear, if anything changed.
    pub fn result(&mut self, text: &str, is_final: bool, now: Instant) -> Option<Heard> {
        let text = text.trim();
        if is_final {
            self.text.clear();
            self.last = None;
            return (!text.is_empty()).then(|| Heard { text: text.to_string(), is_final: true });
        }
        if text.is_empty() || text == self.text {
            return None;
        }
        self.text = text.to_string();
        self.last = Some(now);
        Some(Heard { text: self.text.clone(), is_final: false })
    }

    /// Closes the sentence if nothing new was heard for [`QUIET`].
    pub fn quiet(&mut self, now: Instant) -> Option<Heard> {
        let last = self.last?;
        (now.duration_since(last) >= QUIET).then(|| self.flush()).flatten()
    }

    /// Closes the sentence now with what was heard, if anything.
    pub fn flush(&mut self) -> Option<Heard> {
        self.last = None;
        let text = std::mem::take(&mut self.text);
        (!text.is_empty()).then_some(Heard { text, is_final: true })
    }
}

/// Whether listening was stopped, or started again, since `turn` began.
#[cfg(any(target_os = "macos", test))]
fn stopped_since(turns: &AtomicU64, turn: u64) -> bool {
    turns.load(Ordering::SeqCst) != turn
}

/// Whether there is sound above the room's own, by loudness alone, from 20 ms blocks: the quietest tenth of the last
/// seconds is the room (`FloorDetector` in the bridge's speech_detect.py). It is heard before the recogniser has words.
#[derive(Debug, Default)]
pub struct Level {
    recent: VecDeque<f32>,
    loud: u32,
    quiet: u32,
    said: Option<bool>,
}

impl Level {
    const ROOM_BLOCKS: usize = 150;
    /// -50 dBFS: anything below is silence, however quiet the room.
    const SILENCE: f32 = 0.00316;
    /// 9 dB.
    const ABOVE_ROOM: f32 = 2.82;
    const BEGINS: u32 = 2;
    /// 200 ms: the gaps inside a word end nothing.
    const ENDS: u32 = 10;

    /// What changed with this block: sound began, or ended (also said for the first block).
    pub fn block(&mut self, samples: &[f32]) -> Option<bool> {
        let rms = (samples.iter().map(|x| x * x).sum::<f32>() / samples.len() as f32).sqrt();
        self.recent.push_front(rms);
        self.recent.truncate(Self::ROOM_BLOCKS);
        let mut ordered: Vec<f32> = self.recent.iter().copied().collect();
        ordered.sort_by(f32::total_cmp);
        let room = ordered[ordered.len() / 10].max(Self::SILENCE);
        if rms > room * Self::ABOVE_ROOM {
            (self.loud, self.quiet) = (self.loud + 1, 0);
        } else {
            (self.loud, self.quiet) = (0, self.quiet + 1);
        }
        let now = match self.said {
            Some(true) => self.quiet < Self::ENDS,
            _ => self.loud >= Self::BEGINS,
        };
        (self.said != Some(now)).then(|| {
            self.said = Some(now);
            now
        })
    }
}

/// The listener for this system, kept as app state.
#[derive(Default)]
pub struct Voice {
    #[cfg(target_os = "macos")]
    engine: macos::MacVoice,
}

impl Voice {
    pub fn status(&self, locale: &str) -> Status {
        #[cfg(target_os = "macos")]
        return self.engine.status(locale);
        #[cfg(not(target_os = "macos"))]
        {
            let _ = locale;
            Status::unavailable(said!("core.dictation.noListener"))
        }
    }

    pub fn start(&self, locale: &str, events: Events) -> Result<(), Said> {
        #[cfg(target_os = "macos")]
        return self.engine.start(locale, events);
        #[cfg(not(target_os = "macos"))]
        {
            let _ = (locale, events);
            Err(said!("core.dictation.noListener"))
        }
    }

    pub fn stop(&self) {
        #[cfg(target_os = "macos")]
        self.engine.stop();
    }
}

#[tauri::command]
pub fn voice_status(voice: tauri::State<'_, Voice>, locale: String) -> Status {
    voice.status(&locale)
}

#[tauri::command]
pub fn voice_start(app: AppHandle, locale: String) -> Result<(), Said> {
    let sender = app.clone();
    let events: Events = Arc::new(move |event| match event {
        VoiceEvent::Text(heard) => {
            let _ = sender.emit("voice-text", heard);
        }
        VoiceEvent::Sound(on) => {
            let _ = sender.emit("voice-sound", on);
        }
        VoiceEvent::Ended(stopped) => {
            let _ = sender.emit("voice-ended", stopped);
        }
    });
    app.state::<Voice>().start(&locale, events)
}

#[tauri::command]
pub fn voice_stop(voice: tauri::State<'_, Voice>) {
    voice.stop();
}

#[cfg(test)]
mod tests {
    use super::*;

    fn heard(text: &str, is_final: bool) -> Option<Heard> {
        Some(Heard { text: text.into(), is_final })
    }

    /// What `Level` said, as (block, sound), for stretches of (blocks, loudness).
    fn levels(stretches: &[(usize, f32)]) -> Vec<(usize, bool)> {
        let mut level = Level::default();
        let blocks = stretches.iter().flat_map(|(n, loudness)| std::iter::repeat_n(*loudness, *n));
        blocks.enumerate().filter_map(|(n, loudness)| level.block(&[loudness; 320]).map(|on| (n, on))).collect()
    }

    #[test]
    fn a_later_stop_ends_the_turn() {
        let turns = AtomicU64::new(3);
        assert!(!stopped_since(&turns, 3));
        turns.fetch_add(1, Ordering::SeqCst);
        assert!(stopped_since(&turns, 3));
    }

    #[test]
    fn sound_is_told_within_two_blocks_and_its_end_after_a_fifth_of_a_second() {
        assert_eq!(levels(&[(50, 0.0), (20, 0.05), (60, 0.0)]), [(0, false), (51, true), (79, false)]);
    }

    #[test]
    fn the_gaps_in_a_phrase_do_not_end_it_and_a_click_begins_nothing() {
        assert_eq!(levels(&[(20, 0.0), (10, 0.05), (9, 0.0), (10, 0.05)]), [(0, false), (21, true)]);
        assert_eq!(levels(&[(20, 0.0), (1, 0.5), (60, 0.0)]), [(0, false)]);
    }

    #[test]
    fn a_fan_is_the_room_from_the_start_and_one_turned_on_becomes_it_within_three_seconds() {
        assert_eq!(levels(&[(400, 0.02), (20, 0.1)]), [(0, false), (401, true)]);
        let said = levels(&[(20, 0.0), (400, 0.02), (20, 0.1)]);
        assert_eq!((said[1], said[3]), ((21, true), (421, true)));
        assert!(!said[2].1 && said[2].0 < 170, "{said:?}");
    }

    #[test]
    fn music_and_talk_rise_and_fall_so_they_stay_sound() {
        let bars: Vec<(usize, f32)> = (0..60).flat_map(|_| [(8, 0.01), (12, 0.08)]).collect();
        let said = levels(&bars);
        assert!(said.last().unwrap().1);
        assert!(said.len() <= 3, "{said:?}");
    }

    #[test]
    fn sound_just_above_silence_is_not_told() {
        let mut level = Level::default();
        let at_the_line = [Level::SILENCE * Level::ABOVE_ROOM];
        assert_eq!([&[0.0], &at_the_line, &at_the_line].map(|block| level.block(block)), [Some(false), None, None]);
        assert_eq!(levels(&[(20, 0.0), (20, 0.0088), (20, 0.0)]), [(0, false)]);
        assert_eq!(levels(&[(20, 0.0), (20, 0.009)]), [(0, false), (21, true)]);
    }

    #[test]
    fn dictation_off_lasts_and_says_where_to_turn_it_on() {
        let stopped = stopped_reason("kLSRErrorDomain", 201, "Siri and Dictation are disabled");
        assert_eq!(stopped.kind, StopKind::Lasting);
        assert_eq!(stopped.reason, said!("core.dictation.off"));
    }

    #[test]
    fn other_recognition_failures_pass_and_keep_the_system_words() {
        let stopped = stopped_reason("kLSRErrorDomain", 300, "No speech");
        assert_eq!(stopped.kind, StopKind::Passing);
        assert!(stopped.reason.english().starts_with("Speech recognition stopped: No speech. Turn the mic off and on"), "{}", stopped.reason);
        assert_eq!(stopped_reason("NSCocoaErrorDomain", 201, "x").kind, StopKind::Passing);
        assert_eq!(stopped_reason("d", 1, "No speech. ").reason, stopped.reason, "with or without its full stop");
    }

    #[test]
    fn a_passing_stop_says_how_to_try_again_once() {
        assert_eq!(Stopped::passing("No microphone was found.").reason, Stopped::passing("No microphone was found").reason);
        assert!(Stopped::passing("No microphone was found.").reason.english().contains("to try again"));
    }

    #[test]
    fn the_bar_gets_the_reason_and_a_named_kind() {
        let json = serde_json::to_value(Stopped::lasting("Off.")).unwrap();
        assert_eq!(json, serde_json::json!({ "reason": "Off.", "kind": "lasting" }));
        let json = serde_json::to_value(Stopped::passing("Gone")).unwrap();
        assert_eq!(json["kind"], "passing");
        assert_eq!(json["reason"]["say"], serde_json::json!({ "code": "dictation.tryAgain", "values": { "reason": "Gone." } }));
        let own = serde_json::to_value(Stopped::passing(said!("core.dictation.noMicrophone"))).unwrap();
        assert_eq!(own["reason"]["say"]["values"]["reason"]["say"]["code"], "core.dictation.noMicrophone");
    }

    #[test]
    fn new_words_pass_on_and_repeats_do_not() {
        let now = Instant::now();
        let mut u = Utterance::default();
        assert_eq!(u.result("打开", false, now), heard("打开", false));
        assert_eq!(u.result("打开 ", false, now), None);
        assert_eq!(u.result("打开备忘录", false, now), heard("打开备忘录", false));
        assert_eq!(u.result("打开备忘录。", true, now), heard("打开备忘录。", true));
        assert_eq!(u.quiet(now + QUIET * 2), None, "a closed sentence does not close again");
    }

    #[test]
    fn a_pause_closes_the_sentence_with_what_was_heard() {
        let start = Instant::now();
        let mut u = Utterance::default();
        u.result("open notes", false, start);
        assert_eq!(u.quiet(start + QUIET / 2), None);
        assert_eq!(u.quiet(start + QUIET), heard("open notes", true));
        assert_eq!(u.quiet(start + QUIET * 3), None);
    }

    #[test]
    fn silence_closes_nothing_and_an_empty_final_is_dropped() {
        let now = Instant::now();
        let mut u = Utterance::default();
        assert_eq!(u.quiet(now + QUIET * 2), None);
        assert_eq!(u.result("  ", true, now), None);
        assert_eq!(u.flush(), None);
    }

    #[test]
    fn heard_text_reaches_the_bar_with_a_final_flag() {
        let json = serde_json::to_value(Heard { text: "hi".into(), is_final: true }).unwrap();
        assert_eq!(json, serde_json::json!({ "text": "hi", "final": true }));
    }
}
