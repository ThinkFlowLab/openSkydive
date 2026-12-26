//! Which agent a task from the remote door is tied to. The task ends when that agent's connection closes, or when that
//! agent says that it gave the task up. A task of the person is never tied.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::json;

use crate::hands::{self, FromWebview, OnMain};
use crate::live_task::LiveTask;
use crate::remote::{steered, task_taken_up, RemoteAction, Reply};

/// One connection of another agent, and whether that agent left or gave its task up.
#[derive(Clone, Default)]
pub struct Caller(Arc<AtomicBool>);

struct Tied {
    task: String,
    caller: Caller,
    /// Until when the agent waits for the task; none while it waits to the end.
    waits_until: Option<Instant>,
}

#[derive(Default)]
pub struct Callers {
    tied: Option<Tied>,
}

impl Callers {
    /// The task this agent asked for has begun, and the agent waits `stays` for it.
    pub fn began(&mut self, task: &str, caller: Caller, stays: Duration, now: Instant) {
        let waits_until = now.checked_add(stays);
        self.tied = Some(Tied {
            task: task.into(),
            caller,
            waits_until,
        });
    }

    /// The command that ends the task whose agent left, if that agent still waited for it and it still runs. Send it
    /// before the lock on this is let go: a request of the person for the same task then comes after it.
    pub fn ending(&mut self, live: &mut LiveTask, now: Instant, now_ms: u64) -> Option<String> {
        let left = self.tied.take_if(|tied| tied.caller.0.load(Ordering::SeqCst))?;
        let waited = left.waits_until.is_none_or(|until| now < until);
        let mut stop = json!({ "dir": "command", "type": "stop", "task": left.task });
        said!("core.task.callerLeft").put(&mut stop, "reason"); // the bar shows it once the task ended
        let stop = stop.to_string();
        (waited && live.runs_task(&left.task) && live.sent(&stop, now_ms)).then_some(stop)
    }

    /// The person took the task over: it is theirs, whatever becomes of the agent.
    fn taken_over(&mut self, task: &str) {
        self.tied.take_if(|tied| tied.task == task);
    }

    /// Call with each line the bridge writes: the person's words that the agent took make the task theirs.
    pub fn heard(&mut self, line: &str) {
        if let Some(task) = steered(line) {
            self.taken_over(&task);
        }
    }
}

/// `hands::from_webview`, with a task the person goes on with taken over before anything else learns of the line: the
/// agent leaving a moment later must not stop it.
pub fn from_webview<R>(
    line: String,
    take_remote: impl FnOnce() -> Option<R>,
    callers: &Mutex<Callers>,
    live: &Mutex<LiveTask>,
    now_ms: u64,
    on_main: &OnMain,
) -> Option<FromWebview<R>> {
    if let Some(task) = task_taken_up(&line) {
        callers.lock().unwrap().taken_over(&task);
    }
    hands::from_webview(line, take_remote, live, now_ms, on_main)
}

/// Notes that an agent left, which calls `left`, and gives back every other request.
pub fn note_leaving(action: RemoteAction, reply: &Reply, left: impl FnOnce()) -> Option<RemoteAction> {
    if action != RemoteAction::Leave {
        if action.starts_task() {
            reply.caller.0.store(false, Ordering::SeqCst); // it is here, whatever it gave up before
        }
        return Some(action);
    }
    reply.caller.0.store(true, Ordering::SeqCst);
    left();
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    const DRIVES: Duration = Duration::MAX;
    const SECOND: Duration = Duration::from_secs(1);

    fn command(kind: &str, task: &str) -> String {
        json!({ "dir": "command", "type": kind, "task": task, "text": "Mail it", "mode": "act" }).to_string()
    }

    /// The task `t1` runs, asked for by the returned agent, which waits `stays` for it.
    fn running(stays: Duration, now: Instant) -> (Callers, LiveTask, Caller) {
        let (mut callers, mut live, agent) = (Callers::default(), LiveTask::default(), Caller::default());
        live.sent(&command("drive", "t1"), 0);
        callers.began("t1", agent.clone(), stays, now);
        (callers, live, agent)
    }

    fn leaves(agent: &Caller) {
        agent.0.store(true, Ordering::SeqCst);
    }

    #[test]
    fn a_task_whose_agent_left_is_ended_once_with_the_reason() {
        let t0 = Instant::now();
        let (mut callers, mut live, agent) = running(DRIVES, t0);
        assert_eq!(
            callers.ending(&mut live, t0 + SECOND * 9_999, 0),
            None,
            "its agent is there"
        );
        leaves(&agent);
        let line = callers.ending(&mut live, t0, 0).unwrap();
        let expected = json!({
            "dir": "command", "type": "stop", "task": "t1", "reason": "The agent that asked for this task left or gave it up, so it was ended.",
            "say": { "reason": { "code": "core.task.callerLeft", "values": {} } },
        });
        assert_eq!(serde_json::from_str::<serde_json::Value>(&line).unwrap(), expected);
        assert!(!live.runs_task("t1"), "a second stop would reach the bridge");
        assert_eq!(callers.ending(&mut live, t0, 0), None);
    }

    #[test]
    fn no_other_task_is_ended_for_one_that_is_over() {
        let t0 = Instant::now();
        for next in [None, Some("persons")] {
            let (mut callers, mut live, agent) = running(DRIVES, t0);
            live.received(r#"{"dir":"event","type":"done","task":"t1","summary":"Sent","steps":1}"#);
            if let Some(next) = next {
                live.sent(&command("start", next), 0);
            }
            leaves(&agent);
            assert_eq!(callers.ending(&mut live, t0, 0), None);
            assert_eq!(live.runs_task("persons"), next.is_some());
        }
    }

    #[test]
    fn a_handed_off_task_is_tied_only_while_its_agent_waits_for_the_result() {
        let t0 = Instant::now();
        for (stays, left_after, ends) in [(10, 9, true), (10, 10, false), (0, 0, false)] {
            let (mut callers, mut live, agent) = running(SECOND * stays, t0);
            leaves(&agent);
            let ended = callers.ending(&mut live, t0 + SECOND * left_after, 0);
            assert_eq!(ended.is_some(), ends, "{stays} s, left after {left_after}");
            assert_eq!(live.runs_task("t1"), !ends);
        }
    }

    #[test]
    fn words_the_agent_took_from_the_person_make_the_task_theirs() {
        let t0 = Instant::now();
        for (event, ends) in [
            (
                json!({ "dir": "event", "type": "steer", "task": "t1", "state": "not_taken" }),
                true,
            ),
            (
                json!({ "dir": "event", "type": "steer", "task": "other", "state": "taken" }),
                true,
            ),
            (json!({ "dir": "event", "type": "resumed", "task": "t1" }), true),
            (
                json!({ "dir": "event", "type": "steer", "task": "t1", "state": "taken" }),
                false,
            ),
        ] {
            let (mut callers, mut live, agent) = running(DRIVES, t0);
            callers.heard(&event.to_string());
            leaves(&agent);
            assert_eq!(callers.ending(&mut live, t0, 0).is_some(), ends, "{event}");
        }
    }

    #[test]
    fn a_task_the_person_goes_on_with_as_its_agent_leaves_runs_on_and_can_be_stopped() {
        let t0 = Instant::now();
        let (callers, live, agent) = running(DRIVES, t0);
        let (callers, live) = (Arc::new(Mutex::new(callers)), Arc::new(Mutex::new(live)));
        let ended = Arc::new(Mutex::new(None));
        // Runs once the core has noted the line and before it is on its way: the worst moment to leave.
        let (at_left, live_left, ended_left) = (callers.clone(), live.clone(), ended.clone());
        let on_main: OnMain = Arc::new(move |_| {
            leaves(&agent);
            *ended_left.lock().unwrap() = at_left.lock().unwrap().ending(&mut live_left.lock().unwrap(), t0, 0);
        });
        let sent = from_webview(command("follow_up", "t1"), || None::<()>, &callers, &live, 0, &on_main);
        assert!(sent.is_some());
        assert_eq!(*ended.lock().unwrap(), None);
        let stop = from_webview(command("stop", "t1"), || None::<()>, &callers, &live, 0, &on_main);
        assert!(stop.is_some(), "the person's own stop is refused");
    }
}
