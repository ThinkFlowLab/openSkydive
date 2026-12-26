//! The task that runs, as the core knows it: its command and the bridge's lines a page needs to show it again. A bar
//! whose page was loaded again in the middle of a task picks the task up from here, and a stop goes to the bridge once.

use serde_json::{json, Value};

/// The oldest steps go first; only the panel's list of steps gets shorter by it.
const KEPT_LINES: usize = 200;
const ENDINGS: [&str; 3] = ["done", "failed", "stopped"];
/// What a page shows of a task: its steps and pointers, and the question or the pause that holds.
const SHOWN: [&str; 4] = ["step", "guide", "confirm", "paused"];
const VOICE: [&str; 2] = ["live_voice", "voice_listening"];
const BEGINNINGS: [&str; 3] = ["start", "follow_up", "drive"];

struct Task {
    id: String,
    begin: Value,
    from_agent: bool,
    begun_ms: u64,
    /// What the page would show now: every step and pointer, and the question or the pause that holds.
    lines: Vec<Value>,
}

#[derive(Default)]
pub struct LiveTask {
    task: Option<Task>,
    /// The bridge's last word on cloud voice, while it is on, and that its microphone is open once it is: the
    /// microphone must not listen unseen.
    voice: Vec<Value>,
    /// The task last told to stop: neither the overlay's page nor the core tells it twice.
    stopped: Option<String>,
    /// The mode last set, which a follow-up runs in: it names none itself.
    mode: Option<Value>,
}

/// The kinds of line that no longer hold once this one came.
fn over_with(kind: &str, event: &Value) -> &'static [&'static str] {
    match kind {
        // On `thinking` the agent gave its question up; on words it took, the question is answered no.
        "confirm" | "thinking" => &["confirm"],
        "steer" if field(event, "state") == Some("taken") => &["confirm"],
        "paused" | "resumed" => &["paused"],
        _ => &[],
    }
}

fn field<'a>(value: &'a Value, name: &str) -> Option<&'a str> {
    value.get(name).and_then(Value::as_str)
}

impl LiveTask {
    /// Call with each command line before it goes to the bridge. False for a stop that must not go: its task was told
    /// already, or another one runs by now.
    pub fn sent(&mut self, line: &str, now_ms: u64) -> bool {
        let Ok(command) = serde_json::from_str::<Value>(line) else { return true };
        if field(&command, "type") == Some("set_mode") {
            self.mode = Some(command);
            return true;
        }
        let (Some(kind), Some(id)) = (field(&command, "type"), field(&command, "task")) else { return true };
        match kind {
            "stop" => return self.stops(id),
            "answer" => self.answered(field(&command, "id")),
            _ if BEGINNINGS.contains(&kind) && command.get("steer") != Some(&Value::Bool(true)) => {
                let id = id.to_string();
                self.stopped = None;
                let begin = self.in_its_mode(command);
                self.task = Some(Task { id, begin, from_agent: false, begun_ms: now_ms, lines: Vec::new() });
            }
            _ => {}
        }
        true
    }

    fn in_its_mode(&self, mut command: Value) -> Value {
        if let (None, Some(set)) = (command.get("mode"), &self.mode) {
            for name in ["mode", "background"] {
                if let Some(value) = set.get(name) {
                    command[name] = value.clone();
                }
            }
        }
        command
    }

    /// The task just begun came from another agent over the remote door.
    pub fn started_remotely(&mut self, id: &str) {
        if let Some(task) = self.task.as_mut().filter(|task| task.id == id) {
            task.from_agent = true;
        }
    }

    fn stops(&mut self, id: &str) -> bool {
        let other_runs = self.task.as_ref().is_some_and(|task| task.id != id);
        if other_runs || self.stopped.as_deref() == Some(id) {
            return false;
        }
        self.task = None;
        self.stopped = Some(id.to_string());
        true
    }

    /// Call with each line the bridge writes, before the overlay gets it.
    pub fn received(&mut self, line: &str) {
        let Ok(event) = serde_json::from_str::<Value>(line) else { return };
        let Some(kind) = field(&event, "type") else { return };
        if VOICE.contains(&kind) {
            self.heard_of_voice(event);
            return;
        }
        if self.task.as_ref().is_none_or(|task| Some(task.id.as_str()) != field(&event, "task")) {
            return;
        }
        if ENDINGS.contains(&kind) {
            self.task = None;
            return;
        }
        self.drop_lines(over_with(kind, &event));
        if SHOWN.contains(&kind) {
            self.keep(event);
        }
    }

    fn heard_of_voice(&mut self, event: Value) {
        let state = field(&event, "type") == Some("live_voice");
        if state && event["on"] != true {
            self.voice.clear();
        } else if state || !self.voice.is_empty() {
            self.voice.retain(|line| line["type"] != event["type"]);
            self.voice.insert(if state { 0 } else { self.voice.len() }, event);
        }
    }

    /// Cloud voice is on and no task runs: a page loaded now is a closed bar, which would not show it.
    pub fn listens_unseen(&self) -> bool {
        self.task.is_none() && !self.voice.is_empty()
    }

    pub fn runs(&self) -> bool {
        self.task.is_some()
    }

    pub fn runs_task(&self, id: &str) -> bool {
        self.task.as_ref().is_some_and(|task| task.id == id)
    }

    /// What a page that knows nothing of the task needs to show it.
    pub fn picked_up(&self, now_ms: u64) -> Option<Value> {
        let task = self.task.as_ref()?;
        let events: Vec<&Value> = self.voice.iter().chain(&task.lines).collect();
        let elapsed_ms = now_ms.saturating_sub(task.begun_ms);
        Some(json!({ "command": task.begin, "fromAgent": task.from_agent, "elapsedMs": elapsed_ms, "events": events }))
    }

    fn keep(&mut self, event: Value) {
        if let Some(task) = &mut self.task {
            task.lines.push(event);
            if task.lines.len() > KEPT_LINES {
                task.lines.remove(0);
            }
        }
    }

    /// Only the question that was answered goes: a late answer to an earlier one leaves the open one.
    fn answered(&mut self, id: Option<&str>) {
        if let Some(task) = &mut self.task {
            task.lines.retain(|line| field(line, "type") != Some("confirm") || field(line, "id") != id);
        }
    }

    fn drop_lines(&mut self, kinds: &[&str]) {
        if let Some(task) = &mut self.task {
            task.lines.retain(|line| field(line, "type").is_none_or(|kind| !kinds.contains(&kind)));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn command(kind: &str, task: &str) -> String {
        json!({ "dir": "command", "type": kind, "task": task, "text": "Export", "mode": "act" }).to_string()
    }

    fn event(kind: &str, task: &str) -> String {
        json!({ "dir": "event", "type": kind, "task": task, "id": "c1", "n": 1 }).to_string()
    }

    fn running() -> LiveTask {
        let mut live = LiveTask::default();
        assert!(live.sent(&command("start", "t1"), 1_000));
        live
    }

    fn shown(live: &LiveTask) -> Vec<String> {
        let picked = live.picked_up(1_000).unwrap();
        picked["events"].as_array().unwrap().iter().map(|line| line["type"].as_str().unwrap().into()).collect()
    }

    #[test]
    fn a_follow_up_is_picked_up_in_the_mode_set_before_it_and_a_start_in_its_own() {
        let mut live = LiveTask::default();
        let begun = |live: &LiveTask| live.picked_up(0).unwrap()["command"].clone();
        live.sent(r#"{"type":"follow_up","task":"t0","text":"Go on"}"#, 0);
        assert_eq!(begun(&live).get("mode"), None);
        live.sent(r#"{"type":"set_mode","mode":"act","background":true}"#, 0);
        live.sent(r#"{"type":"follow_up","task":"t1","text":"Go on"}"#, 0);
        assert_eq!((&begun(&live)["mode"], &begun(&live)["background"]), (&json!("act"), &json!(true)));
        live.sent(r#"{"type":"start","task":"t2","text":"Export","mode":"dry"}"#, 0);
        assert_eq!((&begun(&live)["mode"], begun(&live).get("background")), (&json!("dry"), None));
    }

    #[test]
    fn a_stop_reaches_the_bridge_once_whoever_says_it_first() {
        let mut live = running();
        assert!(live.sent(&command("stop", "t1"), 0));
        assert!(!live.runs());
        assert!(!live.sent(&command("stop", "t1"), 0));
        live.received(&event("stopped", "t1"));
        assert!(!live.sent(&command("stop", "t1"), 0));
    }

    #[test]
    fn a_late_stop_does_not_reach_a_newer_task() {
        let mut live = running();
        live.sent(&command("stop", "t1"), 0);
        live.sent(&command("start", "t2"), 0);
        assert!(!live.sent(&command("stop", "t1"), 0));
        assert!(live.runs());
        assert!(live.sent(&command("stop", "t2"), 0));
    }

    #[test]
    fn a_task_followed_up_after_a_stop_can_be_stopped_again() {
        let mut live = running();
        live.sent(&command("stop", "t1"), 0);
        live.sent(&command("follow_up", "t1"), 0);
        assert!(live.sent(&command("stop", "t1"), 0));
    }

    #[test]
    fn a_stop_after_the_task_ended_still_goes_to_the_bridge() {
        let mut live = running();
        live.received(&event("done", "t1"));
        assert!(live.sent(&command("stop", "t1"), 0), "a guide on screen outlives its task");
    }

    #[test]
    fn a_page_gets_the_task_with_its_request_its_age_and_what_it_did() {
        let mut live = LiveTask::default();
        assert_eq!(live.picked_up(0), None);
        live.sent(&command("drive", "t1"), 1_000);
        assert_eq!(live.picked_up(1_000).unwrap()["fromAgent"], false);
        live.started_remotely("another");
        assert_eq!(live.picked_up(1_000).unwrap()["fromAgent"], false);
        live.started_remotely("t1");
        live.received(&event("thinking", "t1"));
        live.received(&event("step", "t1"));
        live.received(&event("step", "another"));
        let picked = live.picked_up(6_000).unwrap();
        assert_eq!((&picked["command"]["text"], &picked["command"]["task"]), (&json!("Export"), &json!("t1")));
        assert_eq!((&picked["fromAgent"], &picked["elapsedMs"]), (&json!(true), &json!(5_000)));
        assert_eq!(picked["events"], json!([serde_json::from_str::<Value>(&event("step", "t1")).unwrap()]));
    }

    #[test]
    fn a_page_gets_the_open_question_or_pause_and_not_one_that_is_over() {
        let mut live = running();
        live.received(&event("confirm", "t1"));
        live.received(&event("confirm", "t1"));
        assert_eq!(shown(&live), ["confirm"]);
        live.sent(&answer("c1"), 0);
        assert!(shown(&live).is_empty());
        live.received(&event("confirm", "t1"));
        let steer = |state: &str| json!({ "dir": "event", "type": "steer", "task": "t1", "state": state }).to_string();
        live.received(&steer("not_taken"));
        assert_eq!(shown(&live), ["confirm"]);
        live.received(&steer("taken"));
        assert!(shown(&live).is_empty(), "words typed over a question withdraw it");
        live.received(&event("paused", "t1"));
        assert_eq!(shown(&live), ["paused"]);
        live.received(&event("resumed", "t1"));
        assert!(shown(&live).is_empty());
    }

    fn question(id: &str) -> String {
        json!({ "dir": "event", "type": "confirm", "task": "t1", "id": id }).to_string()
    }

    fn answer(id: &str) -> String {
        json!({ "dir": "command", "type": "answer", "task": "t1", "id": id, "allow": true }).to_string()
    }

    #[test]
    fn a_question_the_agent_gave_up_is_not_shown_again_and_a_pause_stays() {
        let mut live = running();
        live.received(&question("c1"));
        live.received(&event("paused", "t1"));
        live.received(&event("thinking", "t1"));
        assert_eq!(shown(&live), ["paused"], "nobody waits for an answer to c1 any more");
    }

    #[test]
    fn a_late_answer_to_an_earlier_question_leaves_the_open_one() {
        let mut live = running();
        live.received(&question("c1"));
        live.received(&question("c2"));
        live.sent(&answer("c1"), 0);
        assert_eq!(live.picked_up(0).unwrap()["events"][0]["id"], "c2");
        live.sent(&answer("c2"), 0);
        assert!(shown(&live).is_empty());
    }

    #[test]
    fn a_page_is_told_that_cloud_voice_listens_only_while_it_does() {
        let mut live = running();
        let voice = |on: bool| json!({ "dir": "event", "type": "live_voice", "on": on }).to_string();
        live.received(&voice(true));
        live.received(&event("step", "t1"));
        assert_eq!(shown(&live), ["live_voice", "step"]);
        live.received(&voice(false));
        assert_eq!(shown(&live), ["step"]);
    }

    #[test]
    fn a_page_is_told_that_the_microphone_is_open_once_it_is() {
        let mut live = running();
        let line = |kind: &str, on: bool| json!({ "dir": "event", "type": kind, "on": on }).to_string();
        live.received(&line("voice_listening", true));
        assert!(shown(&live).is_empty(), "a frame that came after voice went off");
        for kind in ["live_voice", "voice_listening", "live_voice", "voice_listening"] {
            live.received(&line(kind, true));
        }
        assert_eq!(shown(&live), ["live_voice", "voice_listening"]);
        live.received(&line("live_voice", false));
        live.received(&line("live_voice", true));
        assert_eq!(shown(&live), ["live_voice"], "a new session has to open the microphone again");
    }

    #[test]
    fn a_voice_with_no_task_is_one_that_a_loaded_page_would_not_show() {
        let voice = |on: bool| json!({ "dir": "event", "type": "live_voice", "on": on }).to_string();
        let mut live = running();
        assert!(!live.listens_unseen());
        live.received(&voice(true));
        assert!(!live.listens_unseen(), "the page shows it with the task");
        live.received(&event("done", "t1"));
        assert!(live.listens_unseen());
        live.received(&voice(false));
        assert!(!live.listens_unseen());
    }

    #[test]
    fn a_change_typed_while_the_task_runs_leaves_it_as_it_is_and_an_ending_ends_it() {
        for ending in ENDINGS {
            let mut live = running();
            live.received(&event("step", "t1"));
            let steer = json!({ "dir": "command", "type": "follow_up", "task": "t1", "text": "PDF", "steer": true });
            assert!(live.sent(&steer.to_string(), 9_000));
            assert_eq!(live.picked_up(1_000).unwrap()["command"]["text"], "Export");
            assert_eq!(shown(&live), ["step"]);
            live.received(&event(ending, "another"));
            assert!(live.runs());
            live.received(&event(ending, "t1"));
            assert!(!live.runs(), "{ending}");
        }
    }

    #[test]
    fn a_long_task_keeps_its_last_steps_and_lines_that_are_no_task_change_nothing() {
        let mut live = running();
        for n in 1..=KEPT_LINES + 50 {
            live.received(&json!({ "dir": "event", "type": "step", "task": "t1", "n": n }).to_string());
        }
        assert_eq!(live.picked_up(0).unwrap()["events"][0]["n"], 51);
        live.received(&event("confirm", "t1"));
        assert_eq!(shown(&live).len(), KEPT_LINES);
        assert_eq!(shown(&live).last().unwrap(), "confirm");
        for line in ["not json", r#"{"dir":"command","type":"set_mode","mode":"dry"}"#] {
            assert!(live.sent(line, 0));
            live.received(line);
        }
        assert!(live.runs());
    }
}
