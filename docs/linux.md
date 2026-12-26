[← openSkydive](../README.md) · [All guides](README.md)

# openSkydive on Linux

openSkydive needs an X11 session. On Wayland the agent can read apps, but it can't take screenshots, click or
type. `start.sh` warns when the session is Wayland. Pick an X11 session, such as "GNOME on Xorg" or
"Plasma (X11)", at the login screen.

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org), Git and the
packages in `scripts/linux-packages.txt`. On Debian or Ubuntu:

```bash
git clone https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
sudo apt install $(cat scripts/linux-packages.txt)
scripts/start.sh
```

The window that opens asks only for a model key. Cloud voice does not run on Linux yet: it waits to be checked on
real hardware ([#337](https://github.com/ThinkFlowLab/openSkydive/issues/337)). Linux has no permissions for the
window to request. Keys go to the Secret Service keyring (GNOME Keyring or KWallet). The agent reads apps through AT-SPI, the Linux accessibility bus.
That part runs on the system Python, `/usr/bin/python3`. Set `COMPUTER_USE_PYTHON` to use another one. The agent's
authors test on Debian 13 and report that listing apps can time out on Debian 12.

The bridge starts the driver with its own Python. Where the driver is installed in another Python, set
`OPENSKYDIVE_DRIVER_PYTHON` to that program: the bridge checks the patches of the driver installed there, and starts it
with the same options. Keep that driver on the patches of this version: an older one may refuse a newer call. The
variable works the same on macOS and Windows, except that on Windows openSkydive may take such a driver's own console for
a terminal you have open, and ask before more steps. It counts only when the app itself, or a bridge
you run on its own, is started with it: the app does not look it up in your shell profile. `scripts/setup-agent.sh` does not
change that Python. The bridge's own Python still needs computer-use too: the agent's part of it and the list of running
apps run there, and on macOS so does the permission check. The check of patch 0009 is used only when both have that patch.

What differs on Linux:

- When you send a request from the bar, openSkydive asks the window manager to give the keyboard back to the window you were in, as on the
  other systems. It does not when that window was minimized meanwhile or is on another workspace.
- In Background mode, openSkydive asks before every step that clicks or types. The Linux driver may bring the app to the
  front and use the real mouse and keyboard for such a step, and does not say so beforehand.
- The overlay can appear in the agent's screenshots. Tauri can't hide a window from screen capture on Linux.
- Voice works only where WebKitGTK, the Linux webview, has speech recognition. Without it, type the task.
- Guide mode places its rings on the whole X screen. With several monitors or display scaling, a ring can land
  off its target.

## The .deb package

The released `.deb` needs a system whose python3 is 3.11 to 3.14, such as Ubuntu 24.04 or 26.04 or Debian 12 or
13. Install it with `sudo apt install ./openSkydive-Linux.deb`. On Ubuntu 22.04, whose python3 is 3.10, apt refuses
it with `Depends: python3 (>= 3.11) but 3.10… is to be installed`: the agent's driver runs on the system python3 and
needs 3.11 or newer, so install openSkydive on Ubuntu 24.04 or newer. What the package depends on, and how to
build it yourself: [Build the installers](building.md#linux-deb).
