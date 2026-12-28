"""Bring a running Mac app forward without making it open a window."""

import logging
import subprocess
from collections.abc import Callable

log = logging.getLogger(__name__)

_WINDOW_WITHIN_S = 1.0  # a hidden app or one on another Space needs a moment to show its window
_CALL_TIMEOUT_S = 1.0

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
  if (wait && !owners(false).some((pid) => pids.includes(pid))) return "no window";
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
  return "no window";
}
"""


def bring_forward(path: str, wanted: Callable[[], bool]) -> None:
    """Bring the running app with this bundle forward and show a window of it, which takes over a second if it shows none
    yet: call it in a thread. Not ``wanted`` any longer, it opens nothing more, but the app may be in front by then."""
    if _activated(path, _WINDOW_WITHIN_S) or not wanted():
        return
    _open(path)


def bring_back(path: str) -> None:
    """Bring an app that was in front there again, as it is: its minimized windows stay so. It never waits for a window,
    as the bridge hears no Pause or Stop during the call."""
    if not _activated(path, 0.0):
        _open(path)


def _open(path: str) -> None:
    subprocess.run(["/usr/bin/open", "-a", path], check=True, capture_output=True, timeout=_CALL_TIMEOUT_S)


def _activated(path: str, seconds: float) -> bool:
    """Whether macOS activated the app and, unless ``seconds`` is 0, a window of it was in front within that time."""
    try:
        said = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _ACTIVATE, path, str(seconds)], check=True,
                              capture_output=True, text=True, timeout=seconds + _CALL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("Could not activate the app, so it is opened as from the Dock: %s", type(error).__name__)
        return False
    if (answer := said.stdout.strip()) != "shown":
        log.info("The app did not come forward by itself (%s): opened as from the Dock, it may open a new window", answer)
    return answer == "shown"
