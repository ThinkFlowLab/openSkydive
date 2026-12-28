use std::io::{BufRead, BufReader};
use std::process::{Command, Stdio};

use openskydive_lib::timers::{Kind, Timer, TimersFile, When};

#[test]
#[ignore = "requires the bridge virtualenv in OPENSKYDIVE_TEST_PYTHON"]
fn a_bridge_reminder_waits_for_the_desktop_write() {
    let dir = tempfile::tempdir().unwrap();
    let file = TimersFile::new(dir.path().join("timers.json"));
    let python =
        std::env::var_os("OPENSKYDIVE_TEST_PYTHON").expect("Set OPENSKYDIVE_TEST_PYTHON to the bridge interpreter");
    let script = r#"
import sys
from datetime import datetime
from pathlib import Path

from openskydive_bridge.commands.timers import parse
from openskydive_bridge.timer_file import execute
from openskydive_bridge.voice_models import _hold

path = Path(sys.argv[1])
with path.with_suffix(".lock").open("a+b") as lock:
    try:
        unlock = _hold(lock)
    except (BlockingIOError, PermissionError):
        print("locked", flush=True)
    else:
        unlock()
        raise AssertionError("Desktop lock missing")
request = parse("remind me in two hours to Call Mia")
assert request is not None
assert execute(path, request, datetime.now(), lambda: True).count == 2
"#;
    let mut child = None;
    file.change(|items| {
        let mut writer = Command::new(python)
            .current_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/../bridge"))
            .arg("-c")
            .arg(script)
            .arg(file.path())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut output = BufReader::new(writer.stdout.take().unwrap());
        let mut line = String::new();
        output.read_line(&mut line).unwrap();
        assert_eq!(line.trim(), "locked");
        child = Some(writer);
        items.push(Timer {
            id: "local".into(),
            kind: Kind::Timer,
            when: When::Due(10),
            text: String::new(),
        });
    })
    .unwrap();
    assert!(child.unwrap().wait().unwrap().success());
    let saved = file.load().unwrap();
    assert_eq!(saved.len(), 2);
    assert_eq!(saved[0].id, "local");
    assert_eq!(saved[1].kind, Kind::Reminder);
    assert_eq!(saved[1].text, "Call Mia");
}
