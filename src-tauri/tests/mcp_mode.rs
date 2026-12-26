//! Runs the built app binary as an MCP client would, with a stand-in Python in a checkout's `.venv`.

use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Command, Stdio};

#[cfg(unix)]
mod common;

const APP: &str = env!("CARGO_BIN_EXE_openskydive");

/// What the stand-in does: a shell script, and on Windows, whose Python is an .exe, the C# of its `Main`.
struct Does {
    shell: &'static str,
    csharp: &'static str,
}

#[cfg(windows)]
fn bridge_with_python(does: Does) -> tempfile::TempDir {
    let _ = does.shell;
    let dir = tempfile::tempdir().unwrap();
    let bin = dir.path().join(".venv").join("Scripts");
    std::fs::create_dir_all(&bin).unwrap();
    let source = dir.path().join("python.cs");
    let program = format!("using System; class Python {{ static int Main(string[] args) {{ {} }} }}", does.csharp);
    std::fs::write(&source, program).unwrap();
    let compiler = Path::new(&std::env::var_os("SystemRoot").unwrap()).join(r"Microsoft.NET\Framework64\v4.0.30319\csc.exe");
    let mut out = std::ffi::OsString::from("/out:");
    out.push(bin.join("python.exe"));
    let built = Command::new(compiler).arg("/nologo").arg(out).arg(source).output().unwrap();
    assert!(built.status.success(), "{}", String::from_utf8_lossy(&built.stdout));
    dir
}

#[cfg(unix)]
fn bridge_with_python(does: Does) -> tempfile::TempDir {
    let _ = does.csharp;
    let script = does.shell;
    let dir = tempfile::tempdir().unwrap();
    let bin = dir.path().join(".venv").join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let python = bin.join("python");
    common::write_script(&python, &format!("#!/bin/sh\n{script}\n"));
    dir
}

fn app(bridge: &Path, arguments: &[&str]) -> Command {
    let mut command = Command::new(APP);
    command
        .args(arguments)
        .env("OPENSKYDIVE_BRIDGE_DIR", bridge)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped());
    command
}

#[test]
fn the_app_becomes_the_mcp_server_on_the_callers_pipes() {
    let bridge = bridge_with_python(Does {
        shell: r#"echo "$$ $(pwd -P) $*"; read line; echo "got $line""#,
        csharp: r#"Console.WriteLine(Environment.CurrentDirectory + " " + string.Join(" ", args));
            Console.WriteLine("got " + Console.ReadLine()); return 0;"#,
    });
    let mut child = app(bridge.path(), &["--mcp", "--tools", "drive"]).spawn().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let mut first = String::new();
    stdout.read_line(&mut first).unwrap();
    writeln!(child.stdin.take().unwrap(), "{{\"jsonrpc\":\"2.0\"}}").unwrap();
    let mut second = String::new();
    stdout.read_line(&mut second).unwrap();
    // On Unix the server takes the app's place, so it has its process id.
    #[cfg(unix)]
    let started = format!("{} {}", child.id(), bridge.path().canonicalize().unwrap().display());
    #[cfg(windows)]
    let started = bridge.path().canonicalize().unwrap().display().to_string().replace(r"\\?\", "");
    assert_eq!(first.trim(), format!("{started} -m openskydive_bridge.mcp_server --tools drive"));
    assert_eq!(second.trim(), r#"got {"jsonrpc":"2.0"}"#);
    assert!(child.wait().unwrap().success());
}

#[test]
fn the_mcp_servers_exit_code_is_the_apps() {
    let bridge = bridge_with_python(Does { shell: "exit 7", csharp: "return 7;" });
    let status = app(bridge.path(), &["--mcp"]).status().unwrap();
    assert_eq!(status.code(), Some(7));
}

#[test]
fn print_config_prints_this_binarys_entries_without_starting_the_server() {
    // An empty bridge folder: starting the server would fail here, so success means it never started.
    let bridge = tempfile::tempdir().unwrap();
    let output = app(bridge.path(), &["--mcp", "--print-config"]).output().unwrap();
    assert!(output.status.success(), "stderr: {}", String::from_utf8_lossy(&output.stderr));
    assert!(output.stderr.is_empty());
    let printed = String::from_utf8(output.stdout).unwrap();
    // Windows puts \\?\ before a canonical path; the entry has none.
    let executable = Path::new(APP).canonicalize().unwrap().display().to_string().replace(r"\\?\", "");
    // A shell needs quotes around a path with backslashes.
    let quote = if cfg!(windows) { "\"" } else { "" };
    assert!(printed.contains(&format!("claude mcp add openskydive -- {quote}{executable}{quote} --mcp")), "{printed}");
    assert!(printed.contains("[mcp_servers.openskydive]"), "{printed}");
    assert!(printed.contains("tool_timeout_sec = 600"), "{printed}");
    assert!(printed.contains("\"mcpServers\""), "{printed}");
    assert!(printed.contains(&format!("\"command\": {}", serde_json::json!(&executable))), "{printed}");
}

#[test]
fn print_config_with_other_arguments_ends_with_a_usage_error_without_starting_the_server() {
    // A bridge whose Python would succeed: exit 2 with no output means the server never started.
    let bridge = bridge_with_python(Does { shell: "echo started", csharp: r#"Console.WriteLine("started"); return 0;"# });
    let output = app(bridge.path(), &["--mcp", "--print-config", "--tools", "drive"]).output().unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty(), "stdout: {}", String::from_utf8_lossy(&output.stdout));
    let stderr = String::from_utf8(output.stderr).unwrap();
    assert!(stderr.contains("--print-config takes no other arguments"), "{stderr}");
}

/// The client ends the app by force, or the app crashes: the server must not go on without it.
#[cfg(windows)]
#[test]
fn the_mcp_server_ends_with_an_app_that_is_killed() {
    // It never reads its input, so the end of that does not end it.
    let bridge = bridge_with_python(Does {
        shell: "",
        csharp: r#"Console.WriteLine("started"); System.Threading.Thread.Sleep(60000); return 0;"#,
    });
    let mut child = app(bridge.path(), &["--mcp"]).spawn().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let mut line = String::new();
    stdout.read_line(&mut line).unwrap();
    assert_eq!(line.trim(), "started");
    child.kill().unwrap();
    child.wait().unwrap();
    // Its output closes when the last program that has it ends.
    let killed = std::time::Instant::now();
    line.clear();
    assert_eq!(stdout.read_line(&mut line).unwrap(), 0);
    assert!(killed.elapsed() < std::time::Duration::from_secs(20), "the server outlived the app by {:?}", killed.elapsed());
}

#[cfg(unix)]
#[test]
fn an_argument_that_is_not_unicode_ends_with_a_usage_error() {
    use std::os::unix::ffi::OsStrExt;
    let bridge = bridge_with_python(Does { shell: "exit 0", csharp: "return 0;" });
    let status = app(bridge.path(), &["--mcp"])
        .arg(std::ffi::OsStr::from_bytes(b"--tools=\xff"))
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(2));
}
