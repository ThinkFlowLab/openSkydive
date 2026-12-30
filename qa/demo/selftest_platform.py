#!/usr/bin/env python3
"""Offline checks of the Windows/Linux layer (demo_platform.py) and of the key relay (key_relay.py). No desktop, no model,
no key: a fake upstream stands in for OpenRouter. Runs on any platform: python3 qa/demo/selftest_platform.py
"""
from __future__ import annotations

import http.client, http.server, importlib.util, json, os, socket, socketserver, subprocess, sys, tempfile, threading, time
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "live"))
import demo_platform as dp  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def load_run_demo(name: str):
    """A private copy of run_demo.py (on macOS it does not install the layer itself)."""
    spec = importlib.util.spec_from_file_location(name, HERE / "run_demo.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # off macOS run_demo installs the layer on itself at import, by its module name
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- commands and desk use

def units() -> None:
    n = dp.normalize_windows_command
    check("windows command: quoted python", n(r'"C:\osk\lfm\bridge\.venv\Scripts\python.exe" -m openskydive_bridge')
          == "/C:/osk/lfm/bridge/.venv/Scripts/python -m openskydive_bridge")
    check("windows command: bare python", n(r"python.exe C:\x\qa\demo\run_demo.py --worker") ==
          "python C:/x/qa/demo/run_demo.py --worker")
    check("windows command: no arguments", n(r"C:\Windows\System32\svchost.exe") == "/C:/Windows/System32/svchost")
    rd = load_run_demo("run_demo_units")
    check("windows bridge counts as desk use", rd.desk_user(n(r'"C:\v\Scripts\python.exe" -m openskydive_bridge')) == "bridge")
    check("windows desk script counts", rd.desk_user(n(r"C:\v\Scripts\python.exe C:\r\qa\live\run.py")) == "qa/live/run.py")
    linux_driver = "/home/u/.openskydive/computer-use/os_adapter/linux/.venv/bin/python -m computer_use_linux"
    if not dp.WINDOWS and sys.platform != "darwin":
        check("linux driver counts as desk use", rd.desk_user(linux_driver) == "computer-use driver")
    check("a shell mentioning the driver does not count", rd.desk_user("/bin/grep computer_use_linux") is None)
    check("windows fake demo does not count",
          rd.desk_user(n(r"C:\v\Scripts\python.exe C:\r\qa\demo\run_demo.py --agents fake")) is None)

    linux_tree = (
        '\t\t\t16 text field (reported disabled, read-only) Click: deferred, Value: "12×7", Secondary Actions: x\n'
        '\t\t\tRegion: 13 scroll area (reported disabled) Click: deferred\n'
        '\t\t\t\t14 text field (reported disabled, reports focus) Click: deferred, Value: "84", Secondary Actions: x\n')
    win_tree = "3 text Display is 84\n4 button Seven\n"
    if dp.WINDOWS:
        check("calc display (Windows)", dp.calc_display(win_tree) == "84")
    else:
        check("calc display: the editable entry, not the read-only history", dp.calc_display(linux_tree) == "84")
        check("calc display: cleared entry", dp.calc_display(linux_tree.replace('"84"', '""')) == "")
        check("calc display: a number unquoted", dp.calc_display(linux_tree.replace('"84"', '84')) == "84")
        check("calc cleared accepts empty and 0", dp.calc_cleared("") and dp.calc_cleared("0") and not dp.calc_cleared("7"))
    with patch.object(dp, "WINDOWS", True):
        for value in ("0", "84", "3964"):
            tree = f'6 text (read-only, reports focus) Result, Value: "{value} "\n7 text 84'
            check(f"classic result {value}", dp.calc_display(tree) == value)
            check(f"modern result {value}", dp.calc_display(f"3 text Display is {value}") == value)
        check("grouped classic display", dp.calc_display('6 text Result, Value: "3,964 "') == "3964")
        check("grouped modern display", dp.calc_display('Display is 3,964, Click: deferred') == "3964")
        check("decimal comma", dp.calc_display("Display is 8,4") is None)
        check("classic decimal comma", dp.calc_display('6 text Result, Value: "39,64 "') is None)
        check("latest display", dp.calc_display("Display is 0\nDisplay is 84") == "84")
        check("ignore history", dp.calc_display("4 text Running History\n7 text 84") is None)
        for name in ("Calculator", "win32calc"):
            computer = Mock()
            computer.list_apps.return_value = ["'Calculator' (installed)", f"'{name}' (running)"]
            check(f"find {name}", dp._calc_ref(computer) == 1)
        windows_reset()
        with patch.object(dp.subprocess, "run") as stop, patch.object(dp.time, "sleep"):
            dp.quit_calc()
            command = stop.call_args.args[0][-1]
            check("close classic calculator", "win32calc" in command)
            check("close modern calculator", "CalculatorApp" in command)
            check("fail if closing Calculator fails", stop.call_args.kwargs.get("check"))


def windows_reset() -> None:
    fake = Mock(CALC_WANT={"calc": "84", "calc-long": "3964"}, TASKS={"form": "Google Chrome"})
    dp.install_calc(fake)
    with patch.object(dp, "quit_calc") as close, patch.object(dp, "open_calc") as launch, \
         patch.object(dp, "calc_tree") as read:
        for task in fake.CALC_WANT:
            for shown in ("0", "7"):
                read.return_value = f'6 text Result, Value: "{shown} "'
                result, _, _ = fake.prepare(task, HERE)
                check("read a fresh Windows display without sending keys", not read.call_args.kwargs["clear"])
                check("verify the Windows reset", result["reset_ok"] == (shown == "0"))
        check("restart Windows Calculator on every run", close.call_count == launch.call_count == 4)


def form_launch(bridge_task) -> dict:
    """What bridge_task.prepare("form") starts the browser with: its Popen and sleep replaced, the page served."""
    seen: dict = {}

    def popen(cmd, env=None, **_):
        seen.update(cmd=list(cmd), env=env)
        return None

    real_popen, real_sleep = bridge_task.subprocess.Popen, bridge_task.time.sleep
    bridge_task.subprocess.Popen, bridge_task.time.sleep = popen, lambda s: None
    try:
        with tempfile.TemporaryDirectory() as scratch, patch("screen_fit.usable_screen", return_value=None):
            _, page, _ = bridge_task.prepare("form", scratch)
            page.close()
    finally:
        bridge_task.subprocess.Popen, bridge_task.time.sleep = real_popen, real_sleep
    return seen


def install_on_copy() -> None:
    os.environ["DEMO_BROWSER"] = "/opt/fake/chrome-linux-arm64/chrome" if not dp.WINDOWS else r"C:\fake\msedge.exe"
    rd = load_run_demo("run_demo_installed")
    before = rd.ITEMS["export"]["text"]
    dp.install(rd)
    check("browser path from DEMO_BROWSER", rd.CHROME == os.environ["DEMO_BROWSER"])
    name = "Microsoft Edge" if dp.WINDOWS else "Google Chrome"
    check("task text names the browser used", rd.ITEMS["export"]["text"] == before.replace("Google Chrome", name))
    check("controls untouched", "text" not in rd.ITEMS["calc"])
    os.environ["OPENROUTER_API_KEY"] = "token-for-the-test"
    env = rd.agent_env("jiuwen+local", "anthropic/claude-haiku-5.5", 1234)
    check("local model backend is torch", env.get("OPENSKYDIVE_LOCATE_BACKEND") == "torch")
    env = rd.agent_env("default@pre18", "anthropic/claude-haiku-5.5", 1234)
    check("default agent env unchanged apart from that", "OPENSKYDIVE_LOCATE_BACKEND" not in env and
          env["OPENROUTER_API_KEY"] == "token-for-the-test")
    import bridge_task
    check("calc control replaced", bridge_task.calc_display is dp.calc_display and bridge_task.windows("x").get("skipped"))
    check("calculator controls: each has a task text and a run_demo item",
          all(t in bridge_task.TASKS and rd.ITEMS[t]["control"] == t for t in bridge_task.CALC_WANT)
          and bridge_task.CALC_WANT["calc-long"] == "3964")
    check("edit control: a task text, a run_demo item, an editor off Windows, and the start file is not the goal",
          "edit" in bridge_task.TASKS and rd.ITEMS["edit"]["control"] == "edit"
          and (dp.WINDOWS or bridge_task.EDITOR == ["gedit", "--new-window"])
          and bridge_task.edit_lines(bridge_task.EDIT_START) != bridge_task.EDIT_WANT
          and bridge_task.edit_lines("Shopping list\r\nmilk 2\neggs 6 \nbread 1\napples 4\n\n") == bridge_task.EDIT_WANT)
    want = f'the "Planner test page" window ({name})' if dp.WINDOWS else f"the {name} window"
    check("form task names the page's window", want in bridge_task.TASKS["form"])
    launched = form_launch(bridge_task)
    check("form opens in the platform's browser", launched["cmd"][0] == os.environ["DEMO_BROWSER"], launched["cmd"][:1])
    if dp.WINDOWS:
        check("form: Edge with no Linux flags", "--force-renderer-accessibility" not in launched["cmd"])
    else:
        check("form: the window's tree and no keyring wait (Linux)",
              {"--force-renderer-accessibility", "--password-store=basic"} <= set(launched["cmd"]), launched["cmd"])
        check("form: Chromium joins the AT-SPI bus (Linux)", (launched["env"] or {}).get("ACCESSIBILITY_ENABLED") == "1")
    del os.environ["DEMO_BROWSER"], os.environ["OPENROUTER_API_KEY"]


# ---------------------------------------------------------------- relay end to end

def relay_chain() -> None:
    seen = []

    class Up(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append({"auth": self.headers.get("Authorization"), "body": json.loads(body)})
            out = json.dumps({"model": "anthropic/claude-haiku-5.5", "provider": "Anthropic",
                              "choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 3}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

    class T(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    up_port, relay_port, proxy_port = free_port(), free_port(), free_port()
    up = T(("127.0.0.1", up_port), Up)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    tmp = Path(tempfile.mkdtemp(prefix="osd-relay-test-"))
    token = "t" * 32
    relay = subprocess.Popen([sys.executable, str(HERE / "key_relay.py"), str(relay_port), "anthropic/claude-haiku-5.5",
                              str(tmp / "relay.jsonl")],
                             env={**os.environ, "OPENROUTER_API_KEY": "the-real-key", "DEMO_RELAY_TOKEN": token,
                                  "DEMO_RELAY_TEST_UPSTREAM": f"127.0.0.1:{up_port}"}, stdout=subprocess.DEVNULL)
    proxy = subprocess.Popen([sys.executable, str(HERE / "model_proxy.py"), str(proxy_port), str(tmp / "proxy.jsonl"),
                              "anthropic/claude-haiku-5.5", "anthropic"],
                             env={**os.environ, "DEMO_PROXY_TEST_UPSTREAM": f"127.0.0.1:{relay_port}"}, stdout=subprocess.DEVNULL)
    try:
        time.sleep(1.0)

        def post(port, auth, model):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("POST", "/api/v1/chat/completions", json.dumps({"model": model, "messages": []}),
                      {"Authorization": f"Bearer {auth}", "Content-Type": "application/json"})
            r = c.getresponse(); data = r.read(); c.close()
            return r.status, data

        status, _ = post(proxy_port, token, "anthropic/claude-haiku-5.5")
        check("chain: answered", status == 200, status)
        check("chain: upstream got the key, not the token", seen and seen[-1]["auth"] == "Bearer the-real-key")
        check("chain: proxy's routing fields arrive", seen and seen[-1]["body"].get("provider", {}).get("order") == ["anthropic"])
        calls = []
        for _ in range(50):  # the proxy writes a call's line just after the answer has reached the client
            log = tmp / "proxy.jsonl"
            lines = log.read_text().splitlines() if log.exists() else []
            calls = [json.loads(x) for x in lines if x.endswith("}")]
            if calls:
                break
            time.sleep(0.1)
        check("chain: proxy's model check passes", calls and calls[-1].get("model_ok") is True, calls[-1:])
        n = len(seen)
        status, _ = post(proxy_port, "wrong-token-wrong-token-wrong", "anthropic/claude-haiku-5.5")
        check("wrong token refused, upstream not reached", status == 403 and len(seen) == n, status)
        status, _ = post(relay_port, token, "openai/gpt-x")
        check("other model refused by the relay itself", status == 400 and len(seen) == n, status)
        relay_log = (tmp / "relay.jsonl").read_text()
        check("relay log holds neither key nor token", "the-real-key" not in relay_log and token not in relay_log)
    finally:
        relay.terminate(); proxy.terminate(); up.shutdown()


# ---------------------------------------------------------------- the count of early reads

def early_reads() -> None:
    """late_reads.measure on a stand-in for the driver, whose tree shows a result only at the given read after it."""
    from types import SimpleNamespace
    import late_reads

    class Page:
        state: dict = {}
        shown = late_reads.START
        behind = 0  # reads that still show the state before
        observes = True  # an action returns a read of its own

        def apply(self, op):
            self.state = {} if op["op"] == "reset" else {**self.state, **op["set"]}
            self.next, self.left = late_reads.START if op["op"] == "reset" else op["line"], self.behind

        def read(self, view, **_):
            if view == "image":
                return None
            self.shown = self.next if self.left <= 0 else self.shown
            self.left -= 1
            return SimpleNamespace(text=f"\t83 container Value: {self.shown}, x\n\t\t184 static text \"{self.shown}\", x\n"
                                        "\t76 toggle button (off, focusable) Banana, x\n\t81 button (focusable) Submit, x")

        def act(self, line, **new):
            self.apply({"op": "do", "set": new, "line": line})
            return SimpleNamespace(observation=self.read(view="tree") if self.observes else None)

        def element(self, ref):
            lines = {76: (late_reads.ACTIONS[0][2], {"fruit": "Banana"}), 81: (late_reads.ACTIONS[2][2], {"submitted": True})}
            return SimpleNamespace(click=lambda: self.act(lines[ref][0], **lines[ref][1]))

        def point(self, at, window):
            return at

        def click(self, at):
            return self.act(late_reads.ACTIONS[1][2], starred=True)

    prompt, slow = Page(), Page()
    slow.behind = 2
    rows = late_reads.measure(prompt, prompt, 2)
    check("early reads: none on a page that shows the result at once", len(rows) == 6 and not any(r["early"] for r in rows)
          and all(r["own"] == "shown" for r in rows), rows)
    quick = Page()
    quick.behind = 1
    rows = late_reads.measure(quick, quick, 2)
    check("early reads: an action's own read is counted apart from the next one",
          all(r["own"] == "early" and not r["early"] for r in rows), rows)
    blind = Page()
    blind.observes = False
    rows = late_reads.measure(blind, blind, 1)
    check("early reads: an action without a read of its own is not counted as early",
          all(r["own"] == "none" for r in rows) and "3 had no tree" in late_reads.report(0, rows), rows)
    rows = late_reads.measure(slow, slow, 2)
    check("early reads: each one counted on a late page", len(rows) == 6 and all(r["early"] and r["own"] == "early" for r in rows), rows)
    check("early reads: the report says how many", late_reads.report(200, rows).startswith(
              "late=200 all: the action's own read was early in 6 of 6; the next read in 6 of 6"),
          late_reads.report(200, rows))
    check("early reads: a tree half updated is early",
          not late_reads.shows(f"{late_reads.START}\n{late_reads.ACTIONS[0][2]}", late_reads.ACTIONS[0][2]))
    late_reads.SHOWN_WITHIN, stuck = 0.05, Page()
    stuck.behind = 10 ** 9
    stuck.next, stuck.left = late_reads.START, 0
    try:
        late_reads.measure(stuck, stuck, 1)
        said = "nothing"
    except RuntimeError as e:
        said = str(e)
    check("early reads: a result that never shows fails the run", "never showed" in said, said)


units()
install_on_copy()
relay_chain()
early_reads()
print(f"\n{'FAILED: ' + ', '.join(failures) if failures else 'all passed'}")
sys.exit(1 if failures else 0)
