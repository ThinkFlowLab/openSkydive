//! A local list of finished tasks: what was asked and how it ended. No screenshots.

use std::collections::VecDeque;
use std::fs::{self, OpenOptions};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::PathBuf;
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

use crate::tracker::started_by;

/// The overlay shows one task at a time and records it as it ends, so only the last few can still be recorded.
const REMEMBERED: usize = 8;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct HistoryEntry {
    pub at_ms: u64,
    pub request: String,
    pub mode: String,
    /// `done`, `answered`, `failed` or `stopped`.
    pub outcome: String,
    pub summary: String,
    pub steps: u32,
    /// How long the task took. `None` on entries written before durations were kept,
    /// so an old history file still loads and is written back without the field.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub duration_ms: Option<u64>,
}

/// A task the overlay started, and whether Private mode was on then or for the conversation it follows up.
struct Begun {
    task: String,
    private: bool,
}

// Exclude reminder text even when the bridge rejects the duration or the user stops early.
fn scheduled(words: &str) -> bool {
    let words = words.trim().trim_end_matches(['?', '？']).to_lowercase();
    if matches!(words.as_str(), "list timers" | "list my timers" | "查看计时器") {
        return true;
    }
    let mut parts = words.split_whitespace();
    if parts.next() == Some("remind") && parts.next() == Some("me") {
        return parts.next().and_then(|word| word.strip_prefix("in"))
            .is_some_and(|tail| !tail.starts_with(|c: char| c.is_alphanumeric() || c == '_'));
    }
    let compact: String = words.split_whitespace().collect();
    let Some((delay, _)) = compact.split_once("后提醒我") else {
        return false;
    };
    let delay = delay.trim_start_matches(['请', '在']);
    delay
        .chars()
        .all(|c| c.is_numeric() || "零一二两三四五六七八九十百千万半几多点个分秒钟小时天周星期月年刻.+-".contains(c))
}

fn schedule_turn(text: &str) -> bool {
    let mut words = text.trim();
    for (start, end) in [("接着上一个任务（", "）："), ("After the last task (\"", "\"): ")] {
        if let Some((before, now)) = words.strip_prefix(start).and_then(|s| s.split_once(end)) {
            if scheduled(before) {
                return true;
            }
            words = now;
        }
    }
    scheduled(words)
}

fn schedule_request(text: &str) -> bool {
    const CHANGED: &str = "\n\nChanged while it ran: ";
    schedule_turn(text) || (text.contains(CHANGED) && text.split(CHANGED).any(schedule_turn))
}

fn schedule_command(line: &str) -> bool {
    let command = serde_json::from_str::<serde_json::Value>(line).expect("started_by parsed this command");
    ["text", "previous_request"].into_iter().any(|key| {
        command
            .get(key)
            .and_then(serde_json::Value::as_str)
            .is_some_and(schedule_request)
    })
}

pub struct History {
    path: PathBuf,
    begun: Mutex<VecDeque<Begun>>,
}

impl History {
    pub fn new(path: PathBuf) -> Self {
        Self { path, begun: Mutex::default() }
    }
}

impl History {
    /// Call with every command line of the overlay before it goes to the bridge, with whether Private mode is on and the
    /// task it tries again, if any. A retry is written only when that task is known not to be private.
    pub fn begun(&self, line: &str, private: bool, retried: Option<&str>) {
        let Some((kind, task)) = started_by(line) else { return };
        let mut begun = self.begun.lock().unwrap();
        let unsure = retried.is_some_and(|id| !begun.iter().any(|earlier| earlier.task == id && !earlier.private));
        // A follow-up keeps its task's name. After a stop it has a new one, and continues the task begun last.
        let earlier = begun.iter().position(|earlier| earlier.task == task).and_then(|at| begun.remove(at));
        let continues = earlier.as_ref().or(begun.back().filter(|_| kind == "follow_up"));
        let private = private || unsure || schedule_command(line) || continues.is_some_and(|earlier| earlier.private);
        begun.push_back(Begun { task, private });
        if begun.len() > REMEMBERED {
            begun.pop_front();
        }
    }

    /// Writes a task that ended, unless it began in Private mode, whatever is switched since. A task this never saw
    /// begin is not written either.
    pub fn record(&self, task: &str, entry: &HistoryEntry) -> io::Result<()> {
        let begun = self.begun.lock().unwrap();
        match begun.iter().find(|begun| begun.task == task) {
            Some(Begun { private: false, .. }) if !schedule_request(&entry.request) => self.append(entry),
            _ => Ok(()),
        }
    }

    fn append(&self, entry: &HistoryEntry) -> io::Result<()> {
        if let Some(dir) = self.path.parent() {
            fs::create_dir_all(dir)?;
        }
        let mut file = OpenOptions::new()
            .create(true)
            .read(true)
            .append(true)
            .open(&self.path)?;
        // A write that was cut off leaves a line without its end; an entry joined to it could not be read either.
        let mut last = *b"\n";
        if file.metadata()?.len() > 0 {
            file.seek(SeekFrom::End(-1))?;
            file.read_exact(&mut last)?;
        }
        let line_end = if last == *b"\n" { "" } else { "\n" };
        writeln!(file, "{line_end}{}", serde_json::to_string(entry)?)
    }

    /// The most recent entries, newest first.
    pub fn list(&self, limit: usize) -> Vec<HistoryEntry> {
        let bytes = fs::read(&self.path).unwrap_or_else(|error| {
            if error.kind() != io::ErrorKind::NotFound {
                eprintln!("openSkydive: could not read History: {error}");
            }
            Vec::new()
        });
        bytes
            .split(|byte| *byte == b'\n')
            .rev()
            .filter_map(|line| serde_json::from_slice(line).ok())
            .take(limit)
            .collect()
    }

    pub fn clear(&self) -> io::Result<()> {
        match fs::remove_file(&self.path) {
            Err(error) if error.kind() != io::ErrorKind::NotFound => Err(error),
            _ => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(at_ms: u64, request: &str) -> HistoryEntry {
        HistoryEntry {
            at_ms,
            request: request.into(),
            mode: "act".into(),
            outcome: "done".into(),
            summary: "ok".into(),
            steps: 2,
            duration_ms: Some(12_000),
        }
    }

    fn history() -> (tempfile::TempDir, History) {
        let dir = tempfile::tempdir().unwrap();
        let history = History::new(dir.path().join("data").join("history.jsonl"));
        (dir, history)
    }

    #[test]
    fn an_empty_history_lists_nothing() {
        let (_dir, history) = history();
        assert!(history.list(10).is_empty());
    }

    #[test]
    fn lists_newest_first() {
        let (_dir, history) = history();
        history.append(&entry(1, "first")).unwrap();
        history.append(&entry(2, "second")).unwrap();
        let requests: Vec<_> = history.list(10).into_iter().map(|e| e.request).collect();
        assert_eq!(requests, ["second", "first"]);
    }

    #[test]
    fn lists_no_more_than_the_limit() {
        let (_dir, history) = history();
        for n in 0..5 {
            history.append(&entry(n, "x")).unwrap();
        }
        assert_eq!(history.list(3).len(), 3);
    }

    #[test]
    fn skips_a_line_it_cannot_read() {
        let (_dir, history) = history();
        history.append(&entry(1, "good")).unwrap();
        let mut file = OpenOptions::new().append(true).open(&history.path).unwrap();
        writeln!(file, "garbage").unwrap();
        history.append(&entry(2, "also good")).unwrap();
        assert_eq!(history.list(10).len(), 2);
    }

    #[test]
    fn skips_a_line_that_is_no_utf_8() {
        let (_dir, history) = history();
        history.append(&entry(1, "first")).unwrap();
        history.append(&entry(2, "second")).unwrap();
        let mut file = OpenOptions::new().append(true).open(&history.path).unwrap();
        file.write_all(&[0xE6, 0x89, 0x0A]).unwrap();
        history.append(&entry(3, "third")).unwrap();
        let requests: Vec<_> = history.list(10).into_iter().map(|e| e.request).collect();
        assert_eq!(requests, ["third", "second", "first"]);
    }

    #[test]
    fn a_write_that_was_cut_off_takes_no_other_entry_with_it() {
        let (_dir, history) = history();
        history.append(&entry(1, "first")).unwrap();
        let whole = fs::read(&history.path).unwrap();
        let cut_off = "{\"atMs\":2,\"request\":\"打".as_bytes();
        fs::write(&history.path, [&whole[..], &cut_off[..cut_off.len() - 1]].concat()).unwrap();
        history.append(&entry(3, "third")).unwrap();
        history.append(&entry(4, "fourth")).unwrap();
        let requests: Vec<_> = history.list(10).into_iter().map(|e| e.request).collect();
        assert_eq!(requests, ["fourth", "third", "first"]);
    }

    #[test]
    fn entries_follow_each_other_without_blank_lines() {
        let (_dir, history) = history();
        history.append(&entry(1, "first")).unwrap();
        history.append(&entry(2, "second")).unwrap();
        let text = fs::read_to_string(&history.path).unwrap();
        let blank: Vec<_> = text.split('\n').map(str::is_empty).collect();
        assert_eq!(blank, [false, false, true]);
    }

    #[test]
    fn a_request_with_a_line_break_stays_one_entry() {
        let (_dir, history) = history();
        history.append(&entry(1, "line one\nline two")).unwrap();
        assert_eq!(history.list(10)[0].request, "line one\nline two");
    }

    #[test]
    fn keeps_how_long_a_task_took() {
        let (_dir, history) = history();
        history.append(&entry(1, "timed")).unwrap();
        let listed = history.list(10);
        assert_eq!(listed[0].duration_ms, Some(12_000));
        let line = fs::read_to_string(&history.path).unwrap();
        assert!(line.contains(r#""durationMs":12000"#), "{line}");
    }

    #[test]
    fn an_entry_written_before_durations_still_loads() {
        let (_dir, history) = history();
        if let Some(dir) = history.path.parent() {
            fs::create_dir_all(dir).unwrap();
        }
        fs::write(
            &history.path,
            "{\"atMs\":1,\"request\":\"old\",\"mode\":\"act\",\"outcome\":\"done\",\"summary\":\"ok\",\"steps\":1}\n",
        )
        .unwrap();
        let listed = history.list(10);
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].duration_ms, None);
        // Written back without inventing a duration.
        let written = serde_json::to_string(&listed[0]).unwrap();
        assert!(!written.contains("durationMs"), "{written}");
    }

    #[test]
    fn reminder_requests_and_schedule_lists_stay_out_of_history() {
        for words in [
            "REMIND  me in ten minutes to call Anne",
            "三分钟后提醒我去取药",
            "After the last task (\"open mail\"): Remind me in 8 days to call the clinic",
            "接着上一个任务（发邮件）：请在半小时后 提醒 我去取药",
            "After the last task (\"read mail\nheader\"): remind me in ten minutes to call Anne",
            "接着上一个任务（发\n邮件）：十分钟后提醒我去取药",
            "remind me in... ten minutes to call Anne",
            "remind me\nin ten minutes to call Anne",
            "list my timers?",
            "list timers\n\nChanged while it ran: show it",
            "After the last task (\"Remind me in an hour to call Anne\"): next",
            "List timers",
            "查看计时器？",
        ] {
            let (_dir, history) = history();
            let start = serde_json::json!({"type": "start", "task": "a", "text": words});
            history.begun(&start.to_string(), false, None);
            history.record("a", &entry(1, words)).unwrap();
            history.begun(&command("follow_up", "b"), false, None);
            history.record("b", &entry(2, "repeat")).unwrap();
            history.begun(&command("start", "c"), false, Some("a"));
            history.record("c", &entry(3, "retry")).unwrap();
            assert!(history.list(10).is_empty(), "{words}");
        }
    }

    #[test]
    fn a_follow_up_after_restart_excludes_the_schedule_recap() {
        let (_dir, history) = history();
        let follow = serde_json::json!({
            "type": "follow_up", "task": "b", "text": "read it", "previous_request": "查看计时器",
        });
        history.begun(&follow.to_string(), false, None);
        history.record("b", &entry(1, "read it")).unwrap();
        assert!(history.list(10).is_empty());
    }

    #[test]
    fn check_the_final_request_for_spoken_or_adopted_reminders() {
        let (_dir, history) = history();
        history.begun(&command("start", "a"), false, None);
        for words in [
            "remind me in a minute to call Anne",
            "open mail\n\nChanged while it ran: 1分钟后提醒我关灯",
        ] {
            history.record("a", &entry(1, words)).unwrap();
        }
        assert!(history.list(10).is_empty());
    }

    #[test]
    fn ordinary_commands_can_still_mention_reminders() {
        for words in [
            "open Reminders",
            "open mail\n\nChanged while it ran: read the next message",
            "Remind me instead",
            "translate 'remind me in a minute'",
            "解释一下‘五秒后提醒我’的意思",
            "第十段写着十分钟后提醒我，请打开它",
        ] {
            let (_dir, history) = history();
            let start = serde_json::json!({"type": "start", "task": "a", "text": words});
            history.begun(&start.to_string(), false, None);
            history.record("a", &entry(1, words)).unwrap();
            assert_eq!(history.list(10).len(), 1);
        }
    }

    fn command(kind: &str, task: &str) -> String {
        serde_json::json!({"dir": "command", "type": kind, "task": task, "text": "x"}).to_string()
    }

    /// What is in History after these tasks began, in or out of Private mode, and the last one ended.
    fn written_after(begun: &[(&str, &str, bool)]) -> usize {
        let (_dir, history) = history();
        for (kind, task, private) in begun {
            history.begun(&command(kind, task), *private, None);
        }
        history.record(begun.last().unwrap().1, &entry(1, "x")).unwrap();
        history.list(10).len()
    }

    #[test]
    fn a_task_begun_in_private_mode_is_never_written_whatever_way_it_was_started() {
        for kind in ["start", "drive"] {
            assert_eq!(written_after(&[(kind, "t1", true)]), 0, "{kind}");
            assert_eq!(written_after(&[(kind, "t1", false)]), 1, "{kind}");
        }
        assert_eq!(written_after(&[("start", "t1", true), ("start", "t2", false)]), 1, "a new task is not private");
    }

    #[test]
    fn a_follow_up_of_a_private_task_stays_private_also_after_a_stop() {
        assert_eq!(written_after(&[("start", "t1", true), ("follow_up", "t1", false)]), 0);
        assert_eq!(written_after(&[("start", "t1", true), ("follow_up", "t2", false)]), 0, "stopped, then followed up");
        assert_eq!(written_after(&[("start", "t1", false), ("follow_up", "t1", false)]), 1);
        assert_eq!(written_after(&[("start", "t1", false), ("follow_up", "t2", false)]), 1);
        assert_eq!(written_after(&[("start", "t1", false), ("follow_up", "t1", true), ("follow_up", "t1", false)]), 0);
    }

    /// Whether a try of `retried` ends up in History, after `begun` and with Private mode off by then.
    fn retry_is_written(begun: &[(&str, bool)], retried: &[&str]) -> bool {
        let (_dir, history) = history();
        for (task, private) in begun {
            history.begun(&command("start", task), *private, None);
        }
        for (n, of) in retried.iter().enumerate() {
            history.begun(&command("start", &format!("try{n}")), false, Some(of));
        }
        history.record(&format!("try{}", retried.len() - 1), &entry(1, "x")).unwrap();
        history.list(10).len() == 1
    }

    #[test]
    fn a_private_task_tried_again_stays_out_and_an_ordinary_one_is_written() {
        assert!(!retry_is_written(&[("t1", true)], &["t1"]));
        assert!(retry_is_written(&[("t1", false)], &["t1"]));
        assert!(!retry_is_written(&[("t1", true)], &["t1", "try0", "try1"]), "a retry of a retry");
        assert!(retry_is_written(&[("t1", false)], &["t1", "try0", "try1"]));
        assert!(!retry_is_written(&[("t1", true), ("t2", false)], &["t1"]), "another task in between");
        assert!(retry_is_written(&[("t1", false), ("t2", true)], &["t1"]));
    }

    #[test]
    fn a_private_follow_up_tried_again_stays_out_and_an_ordinary_one_is_written() {
        let written = |private: bool, task: &str, retried: &str| {
            let (_dir, history) = history();
            history.begun(&command("start", "t1"), false, None);
            history.begun(&command("follow_up", "t1"), private, None);
            history.begun(&command("follow_up", task), false, Some(retried));
            history.record(task, &entry(1, "x")).unwrap();
            history.list(10).len() == 1
        };
        assert!(written(false, "t1", "t1"));
        assert!(!written(true, "t1", "t1"), "also after Private mode is off");
        assert!(!written(false, "t2", ""), "held back by Private mode, so never begun");
    }

    #[test]
    fn a_retry_of_a_task_the_core_does_not_know_stays_out() {
        assert!(!retry_is_written(&[("t1", false)], &[""]), "held back by Private mode, so never begun");
        let later: Vec<String> = (0..REMEMBERED).map(|n| format!("later{n}")).collect();
        let all = |first: (&'static str, bool), more: usize| -> Vec<(String, bool)> {
            let more = later.iter().take(more).map(|task| (task.clone(), false));
            std::iter::once((first.0.to_string(), first.1)).chain(more).collect()
        };
        let written = |tasks: Vec<(String, bool)>| {
            let tasks: Vec<(&str, bool)> = tasks.iter().map(|(task, private)| (task.as_str(), *private)).collect();
            retry_is_written(&tasks, &["t1"])
        };
        assert!(written(all(("t1", false), REMEMBERED - 1)));
        assert!(!written(all(("t1", false), REMEMBERED)), "forgotten: not sure any more");
        assert!(!written(all(("t1", true), REMEMBERED)));
    }

    #[test]
    fn a_task_that_ends_after_the_next_one_began_keeps_its_own_answer() {
        let (_dir, history) = history();
        history.begun(&command("start", "t1"), true, None);
        history.begun(&command("start", "t2"), false, None);
        history.record("t1", &entry(1, "private")).unwrap();
        history.record("t2", &entry(2, "open")).unwrap();
        history.record("t3", &entry(3, "never seen to begin")).unwrap();
        let requests: Vec<_> = history.list(10).into_iter().map(|e| e.request).collect();
        assert_eq!(requests, ["open"]);
    }

    #[test]
    fn other_lines_begin_nothing_and_only_the_last_tasks_are_remembered() {
        let (_dir, history) = history();
        history.begun(&command("pause", "t0"), false, None);
        history.record("t0", &entry(1, "x")).unwrap();
        assert!(history.list(10).is_empty());
        for n in 0..100 {
            history.begun(&command("start", &format!("t{n}")), false, None);
        }
        assert_eq!(history.begun.lock().unwrap().len(), REMEMBERED);
        history.record("t99", &entry(2, "x")).unwrap();
        assert_eq!(history.list(10).len(), 1);
    }

    #[test]
    fn clear_removes_everything() {
        let (_dir, history) = history();
        history.append(&entry(1, "x")).unwrap();
        history.clear().unwrap();
        assert!(history.list(10).is_empty());
    }

    #[test]
    fn clearing_an_empty_history_is_fine() {
        let (_dir, history) = history();
        assert!(history.clear().is_ok());
    }
}
