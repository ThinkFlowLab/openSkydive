"""Bring a running Mac app forward without making it open a window."""

import logging
import subprocess
import time
from collections.abc import Callable

log = logging.getLogger(__name__)

_WINDOW_WITHIN_S = 1.0  # a hidden app or one on another Space needs a moment to show its window
FIRST_SCRIPT_S = 8.0  # the first osascript after a login took up to 3.5 s to start on GitHub's Macs
_AT_ONCE_S = 1.0
_OPEN_S = 2.0

# Launch Services sends a running app the event given here (misc/actv, activate). `open -a` sends "reopen", as a click
# in the Dock does, and Chrome answers that with a New Tab window over its app-style windows (issue 1060).
_ACTIVATE = """
ObjC.import("AppKit"); ObjC.import("CoreGraphics");
function run(argv) {
  const url = $.NSURL.fileURLWithPath(argv[0]), wait = Number(argv[1]) * 1000;
  const running = $.NSRunningApplication.runningApplicationsWithBundleIdentifier($.NSBundle.bundleWithURL(url).bundleIdentifier);
  const pids = [];
  for (let i = 0; i < running.count; i++) pids.push(running.objectAtIndex(i).processIdentifier);
  const owners = (onScreen) => ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(onScreen ? 1 : 0, 0)))
    .filter((w) => w.kCGWindowLayer === 0 && w.kCGWindowAlpha > 0
      && w.kCGWindowBounds.Width >= 200 && w.kCGWindowBounds.Height >= 140)
    .map((w) => w.kCGWindowOwnerPID);
  const shows = (onScreen) => owners(onScreen).some((pid) => pids.includes(pid));
  if (wait && !shows(false)) return "no window";
  const activate = $.NSAppleEventDescriptor
    .appleEventWithEventClassEventIDTargetDescriptorReturnIDTransactionID(0x6d697363, 0x61637476, $(), -1, 0);
  const how = $.NSDictionary.dictionaryWithObjectForKey(activate, $.NSWorkspaceLaunchConfigurationAppleEvent);
  // Deprecated, but its successor calls a completion handler on another thread, which crashes a JavaScript for it.
  const app = $.NSWorkspace.sharedWorkspace.launchApplicationAtURLOptionsConfigurationError(url, 0, how, $());
  if (!wait) return app.isNil() ? "not activated" : "shown";
  for (const end = Date.now() + wait; Date.now() < end;) {
    $.NSThread.sleepForTimeInterval(0.02);
    if (pids.includes(owners(true)[0])) return "shown";  // the list is front to back
  }
  return shows(true) ? "shown" : "no window";  // a slow Mac: on screen, though not in front yet
}
"""


def bring_forward(path: str, wanted: Callable[[], bool], script_within: float) -> None:
    """Bring the running app with this bundle forward and show a window of it, which can take seconds: call it in a
    thread. Not ``wanted`` any longer, it does nothing more, but the app may be in front by then."""
    if _activated(path, _WINDOW_WITHIN_S, script_within, wanted) or not wanted():
        return
    _open(path, _OPEN_S)


def bring_back(path: str) -> None:
    """Bring an app that was in front there again, as it is: its minimized windows stay so. It never waits for a window,
    as the bridge hears no Pause or Stop during the call."""
    if not _activated(path, 0.0, _AT_ONCE_S, lambda: True):
        _open(path, _AT_ONCE_S)


def _open(path: str, limit: float) -> None:
    subprocess.run(["/usr/bin/open", "-a", path], check=True, capture_output=True, timeout=limit)


def _activated(path: str, window_within: float, limit: float, wanted: Callable[[], bool]) -> bool:
    """Whether macOS activated the app and, unless ``window_within`` is 0, a window of it was on screen within that time."""
    try:
        answer = _script_says([path, str(window_within)], limit, wanted)
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("The app did not come forward by itself: %s", type(error).__name__)
        return False
    if answer != "shown":
        log.info("The app did not come forward by itself: %s", answer)
    return answer == "shown"


def _script_says(args: list[str], limit: float, wanted: Callable[[], bool]) -> str:
    """The script's answer. It is ended when it is no longer wanted, so that it cannot bring the app forward later."""
    command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", _ACTIVATE, *args]
    deadline = time.monotonic() + limit
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as script:
        try:
            while script.poll() is None:
                if not wanted():
                    return "no longer wanted"
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired("osascript", limit)
                time.sleep(0.01)
            if script.returncode != 0:
                raise subprocess.CalledProcessError(script.returncode, "osascript")
            return script.communicate()[0].strip()
        finally:
            script.kill()
