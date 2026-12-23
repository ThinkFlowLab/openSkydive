//! Which agent a task from the remote door is tied to. The task ends some time after that agent left (its connection
//! closed), unless it comes back before. A task of the person is never tied.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::json;

use crate::live_task::LiveTask;
use crate::remote::{accepted, rejected, steered, RemoteAction, Reply};

/// How long a task goes on without the agent that asked for it; docs/mcp.md and the MCP tools say so too.
pub const GRACE: Duration = Duration::from_secs(30);

/// What the bar shows, and the agent hears if it is still there, once the task ended for that.
pub const LEFT: &str = "The agent that asked for this task left, so it was ended.";

/// One connection of another agent, and whether it closed.
#[derive(Clone, Default)]
pub struct Caller(Arc<AtomicBool>);

struct Tied {
    task: String,
    caller: Caller,
    /// Until when the agent waits for the task; none while it waits to the end.
    waits_until: Option<Instant>,
    left: Option<Instant>,
}

#[derive(Default)]
pub struct Callers {
    tied: Option<Tied>,
}

impl Callers {
    /// The task this agent asked for has begun, and the agent waits `stays` for it. The task to look at again
    /// after `GRACE`, when the agent left meanwhile.
    pub fn began(&mut self, task: &str, caller: Caller, stays: Duration, now: Instant) -> Option<String> {
        let away = caller.0.load(Ordering::SeqCst);
        let waits_until = now.checked_add(stays);
        self.tied = Some(Tied {
            task: task.into(),
            caller,
            waits_until,
            left: away.then_some(now),
        });
        self.unless_done_waiting(now)
    }

    /// The agent left. The task to look at again after `GRACE`, named once until the agent is back.
    pub fn left(&mut self, caller: &Caller, now: Instant) -> Option<String> {
        caller.0.store(true, Ordering::SeqCst);
        let tied = self
            .tied
            .as_mut()
            .filter(|tied| Arc::ptr_eq(&tied.caller.0, &caller.0) && tied.left.is_none())?;
        tied.left = Some(now);
        self.unless_done_waiting(now)
    }

    /// An agent that no longer waited for its task goes, and the task goes on.
    fn unless_done_waiting(&mut self, now: Instant) -> Option<String> {
        self.tied
            .take_if(|tied| tied.left.is_some() && tied.waits_until.is_some_and(|until| now >= until));
        self.tied
            .as_ref()
            .filter(|tied| tied.left.is_some())
            .map(|tied| tied.task.clone())
    }

    /// The agent is back for its task, over this connection. False when that task is over or not tied to an agent.
    pub fn follows(&mut self, task: &str, caller: Caller, live: &LiveTask) -> bool {
        let Some(tied) = self
            .tied
            .as_mut()
            .filter(|tied| tied.task == task && live.runs_task(task))
        else {
            return false;
        };
        tied.caller = caller;
        tied.left = None;
        true
    }

    /// The person took the task over: it is theirs, whatever becomes of the agent.
    pub fn taken_over(&mut self, task: &str) {
        self.tied.take_if(|tied| tied.task == task);
    }

    /// Call with each line the bridge writes: the person's words that the agent took make the task theirs.
    pub fn heard(&mut self, line: &str) {
        if let Some(task) = steered(line) {
            self.taken_over(&task);
        }
    }

    /// The command that ends this task, once its agent has been away for `GRACE` and it still runs.
    pub fn ending(&mut self, task: &str, live: &mut LiveTask, now: Instant, now_ms: u64) -> Option<String> {
        self.tied
            .take_if(|tied| tied.task == task && tied.left.is_some_and(|left| now >= left + GRACE))?;
        let stop = json!({ "dir": "command", "type": "stop", "task": task, "reason": LEFT }).to_string();
        (live.runs_task(task) && live.sent(&stop, now_ms)).then_some(stop)
    }
}

/// Takes what an agent says of its coming and going, and gives back every other request. `follows` hears of a task
/// whose agent is back, `left` of one to look at again after `GRACE`.
pub fn comes_or_goes(
    action: RemoteAction,
    reply: &Reply,
    callers: &Mutex<Callers>,
    live: &Mutex<LiveTask>,
    follows: impl FnOnce(&str),
    left: impl FnOnce(String),
) -> Option<RemoteAction> {
    match action {
        RemoteAction::Leave => {
            let task = callers.lock().unwrap().left(&reply.caller, Instant::now());
            task.map(left);
        }
        RemoteAction::Follow(task) => {
            let back = callers
                .lock()
                .unwrap()
                .follows(&task, reply.caller.clone(), &live.lock().unwrap());
            if back {
                follows(&task);
            }
            reply.send(&if back { accepted(&task) } else { rejected("over") });
        }
        other => return Some(other),
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    const DRIVES: Duration = Duration::MAX;
    const SECOND: Duration = Duration::from_secs(1);

    fn begin(task: &str) -> String {
        json!({ "dir": "command", "type": "drive", "task": task, "text": "Mail it", "mode": "act" }).to_string()
    }

    /// The task `t1` runs, asked for by the returned agent, which waits `stays` for it.
    fn running(stays: Duration, now: Instant) -> (Callers, LiveTask, Caller) {
        let (mut callers, mut live, agent) = (Callers::default(), LiveTask::default(), Caller::default());
        live.sent(&begin("t1"), 0);
        assert_eq!(callers.began("t1", agent.clone(), stays, now), None);
        (callers, live, agent)
    }

    #[test]
    fn a_task_whose_agent_left_is_ended_after_the_grace_with_the_reason() {
        let t0 = Instant::now();
        let (mut callers, mut live, agent) = running(DRIVES, t0);
        assert_eq!(
            callers.ending("t1", &mut live, t0 + GRACE * 9, 0),
            None,
            "its agent is there"
        );
        assert_eq!(callers.left(&agent, t0), Some("t1".into()));
        assert_eq!(
            callers.left(&agent, t0 + SECOND),
            None,
            "one look at the task is enough"
        );
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE - SECOND, 0), None);
        let line = callers.ending("t1", &mut live, t0 + GRACE, 0).unwrap();
        let expected = json!({ "dir": "command", "type": "stop", "task": "t1", "reason": LEFT });
        assert_eq!(serde_json::from_str::<serde_json::Value>(&line).unwrap(), expected);
        assert!(!live.runs_task("t1"), "a second stop would reach the bridge");
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE, 0), None);
    }

    #[test]
    fn an_agent_that_is_back_in_time_keeps_its_task_over_the_new_connection() {
        let t0 = Instant::now();
        let (mut callers, mut live, old) = running(DRIVES, t0);
        callers.left(&old, t0);
        let new = Caller::default();
        assert!(callers.follows("t1", new.clone(), &live));
        assert_eq!(
            callers.left(&old, t0 + SECOND),
            None,
            "the old connection is no longer the task's"
        );
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE, 0), None);
        // Away again: the time counts from then.
        assert_eq!(callers.left(&new, t0 + GRACE), Some("t1".into()));
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE + SECOND, 0), None);
        assert!(callers.ending("t1", &mut live, t0 + GRACE * 2, 0).is_some());
    }

    #[test]
    fn a_task_that_is_over_cannot_be_followed_and_no_other_task_is_ended_for_it() {
        let t0 = Instant::now();
        let (mut callers, mut live, agent) = running(DRIVES, t0);
        callers.left(&agent, t0);
        live.received(r#"{"dir":"event","type":"done","task":"t1","summary":"Sent","steps":1}"#);
        assert!(!callers.follows("t1", agent.clone(), &live));
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE, 0), None, "nothing runs");
        let (mut callers, mut live, agent) = running(DRIVES, t0);
        callers.left(&agent, t0);
        live.sent(&begin("persons"), 0);
        assert!(!callers.follows("t1", agent.clone(), &live) && !callers.follows("persons", agent, &live));
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE, 0), None);
        assert_eq!(callers.ending("persons", &mut live, t0 + GRACE, 0), None);
        assert!(live.runs_task("persons"));
    }

    #[test]
    fn a_task_the_person_took_over_is_never_ended_for_the_agent() {
        let t0 = Instant::now();
        let (mut callers, mut live, agent) = running(DRIVES, t0);
        callers.left(&agent, t0);
        callers.taken_over("another");
        assert!(callers.follows("t1", agent.clone(), &live));
        callers.taken_over("t1");
        assert_eq!(callers.left(&agent, t0), None);
        assert_eq!(callers.ending("t1", &mut live, t0 + GRACE, 0), None);
        assert!(live.runs_task("t1"));
    }

    #[test]
    fn words_the_agent_took_from_the_person_make_the_task_theirs() {
        let t0 = Instant::now();
        for (state, ends) in [("not_taken", true), ("taken", false)] {
            let (mut callers, mut live, agent) = running(DRIVES, t0);
            callers.left(&agent, t0);
            callers.heard(&json!({ "dir": "event", "type": "steer", "task": "t1", "state": state }).to_string());
            assert_eq!(
                callers.ending("t1", &mut live, t0 + GRACE, 0).is_some(),
                ends,
                "{state}"
            );
        }
    }

    #[test]
    fn a_handed_off_task_is_tied_only_while_its_agent_waits_for_the_result() {
        let t0 = Instant::now();
        for (stays, left_after, ends) in [(10, 9, true), (10, 10, false), (0, 0, false)] {
            let (mut callers, mut live, agent) = running(SECOND * stays, t0);
            let left = t0 + SECOND * left_after;
            assert_eq!(callers.left(&agent, left).is_some(), ends);
            assert_eq!(
                callers.ending("t1", &mut live, left + GRACE, 0).is_some(),
                ends,
                "{stays} s, left after {left_after}"
            );
        }
    }

    #[test]
    fn an_agent_gone_before_its_task_began_has_left_it() {
        let t0 = Instant::now();
        let (mut callers, mut live, agent) = (Callers::default(), LiveTask::default(), Caller::default());
        assert_eq!(callers.left(&agent, t0), None);
        live.sent(&begin("t1"), 0);
        assert_eq!(callers.began("t1", agent.clone(), DRIVES, t0), Some("t1".into()));
        assert!(callers.ending("t1", &mut live, t0 + GRACE, 0).is_some());
    }
}
