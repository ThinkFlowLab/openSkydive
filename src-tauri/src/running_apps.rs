//! The running apps Private mode can share, as the bridge's computer-use library names them.

use std::path::Path;
use std::time::Duration;

use crate::backend::python;
use crate::login_env::run_with_timeout;

/// Listing starts the computer-use helper, which takes a few seconds.
pub const TIMEOUT: Duration = Duration::from_secs(20);

/// Runs `openskydive_bridge.running_apps` from the bridge folder, which needs no working directory.
const LISTER: &str =
    "import sys; sys.path.insert(0, sys.argv[1]); from openskydive_bridge.running_apps import main; main()";

/// The JSON list of names the lister prints, among whatever else is printed.
pub fn parse(output: &str) -> Option<Vec<String>> {
    output
        .lines()
        .rev()
        .filter(|line| line.trim_start().starts_with('['))
        .find_map(|line| serde_json::from_str(line).ok())
}

pub fn list(bridge_dir: &Path) -> Result<Vec<String>, String> {
    let python = python(bridge_dir, cfg!(windows));
    let dir = bridge_dir.to_string_lossy();
    let mut args = python.flags.to_vec();
    args.extend(["-c", LISTER, &dir]);
    let output = run_with_timeout(&python.program.to_string_lossy(), &args, TIMEOUT)
        .ok_or_else(|| {
            let setup = if cfg!(windows) { "scripts/setup-agent.ps1" } else { "scripts/start.sh" };
            format!("Couldn't list the running apps: run {setup} once to set up the agent.")
        })?;
    parse(&output).ok_or_else(|| "Couldn't read the list of running apps.".to_string())
}

#[cfg(test)]
mod tests {
    use std::io::Write;

    use super::*;

    #[test]
    fn the_names_are_read_from_the_list_line_whatever_else_is_printed() {
        let output = "INFO helper started\n[\"Mail\", \"Notes\"]\n";
        assert_eq!(parse(output), Some(vec!["Mail".to_string(), "Notes".to_string()]));
    }

    #[test]
    fn output_without_a_list_of_names_reads_as_nothing() {
        assert_eq!(parse("Traceback (most recent call last):\n  [frame]\n"), None);
        assert_eq!(parse("[1, 2]"), None);
    }

    /// Whether the driver in `bridge/.venv` says where its helper is and nothing is there: scripts/test-env.sh builds
    /// none. Any other answer, such as no driver at all, is no reason to skip.
    fn helper_is_missing(bridge: &Path) -> bool {
        const PROBE: &str = "from pathlib import Path; from computer_use.paths import native_driver; \
                             print('helper', Path(native_driver()['command']).exists())";
        let python = python(bridge, cfg!(windows));
        let mut args = python.flags.to_vec();
        args.extend(["-c", PROBE]);
        run_with_timeout(&python.program.to_string_lossy(), &args, TIMEOUT)
            .is_some_and(|output| output.lines().any(|line| line == "helper False"))
    }

    #[test]
    fn the_bridge_lists_the_running_apps_through_its_own_python() {
        let bridge = Path::new(env!("CARGO_MANIFEST_DIR")).join("../bridge");
        if !bridge.join(".venv").is_dir() {
            return;
        }
        if helper_is_missing(&bridge) {
            // Written past the test harness, which hides what a passing test prints.
            let _ = writeln!(
                std::io::stderr(),
                "skipped: running apps are not listed, the computer-use helper is not built in bridge/.venv's driver"
            );
            return;
        }
        let names = list(&bridge).unwrap();
        assert!(names.iter().all(|name| !name.is_empty()), "{names:?}");
    }
}
