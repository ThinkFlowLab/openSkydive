"""Bring a running Mac app forward without making it open a window."""

import logging
import subprocess
from collections.abc import Callable

log = logging.getLogger(__name__)

# The script waits up to 1 s for a window: a hidden app or one on another Space needs a moment to show it.
_SCRIPT_TIMEOUT_S = 2.0
_OPEN_TIMEOUT_S = 2.0

# Launch Services sends a running app the event given here (misc/actv, activate). `open -a` sends "reopen", as a click
# in the Dock does, and Chrome answers that with a New Tab window over its app-style windows (issue 1060).
_ACTIVATE = """
ObjC.import("AppKit"); ObjC.import("CoreGraphics");
function run(argv) {
  const url = $.NSURL.fileURLWithPath(argv[0]);
  const running = $.NSRunningApplication.runningApplicationsWithBundleIdentifier($.NSBundle.bundleWithURL(url).bundleIdentifier);
  const pids = [];
  for (let i = 0; i < running.count; i++) pids.push(running.objectAtIndex(i).processIdentifier);
  const owners = (onScreen) => ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(onScreen ? 1 : 0, 0)))
    .filter((w) => w.kCGWindowLayer === 0 && w.kCGWindowAlpha > 0
      && w.kCGWindowBounds.Width >= 200 && w.kCGWindowBounds.Height >= 140)
    .map((w) => w.kCGWindowOwnerPID);
  if (!owners(false).some((pid) => pids.includes(pid))) return "no window";
  const activate = $.NSAppleEventDescriptor
    .appleEventWithEventClassEventIDTargetDescriptorReturnIDTransactionID(0x6d697363, 0x61637476, $(), -1, 0);
  const how = $.NSDictionary.dictionaryWithObjectForKey(activate, $.NSWorkspaceLaunchConfigurationAppleEvent);
  // Deprecated, but its successor calls a completion handler on another thread, which crashes a JavaScript for it.
  $.NSWorkspace.sharedWorkspace.launchApplicationAtURLOptionsConfigurationError(url, 0, how, $());
  for (const end = Date.now() + 1000; Date.now() < end;) {
    $.NSThread.sleepForTimeInterval(0.02);
    if (pids.includes(owners(true)[0])) return "shown";  // the list is front to back
  }
  return "no window";
}
"""


def bring_forward(path: str, wanted: Callable[[], bool]) -> bool:
    """Bring the running app with this bundle forward; False when it was no longer wanted. Raises if macOS refuses."""
    if _activated(path):
        return True
    if not wanted():
        return False
    subprocess.run(["/usr/bin/open", "-a", path], check=True, capture_output=True, timeout=_OPEN_TIMEOUT_S)
    return True


def _activated(path: str) -> bool:
    """Whether the app came forward with a window; not when its windows are minimized or it has none."""
    try:
        said = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _ACTIVATE, path], check=True,
                              capture_output=True, text=True, timeout=_SCRIPT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("Could not activate the app, so it is opened as from the Dock: %s", type(error).__name__)
        return False
    return said.stdout.strip() == "shown"
