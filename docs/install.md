[← openSkydive](../README.md) · [All guides](README.md)

# Install, update and run from source

The download buttons, the first launch on each system and the checksum check are in the [README](../README.md#download).

## Smart App Control on Windows

Smart App Control is a Windows 11 feature, separate from SmartScreen. It may block openSkydive because the app is not
signed yet. It has no **Run anyway** button and no exception for a single app.

- **Keep it on** if you are unsure. openSkydive may stay blocked on this PC until a signed release is available.
- **Turning it off** removes its protection for every app on the PC. The setting is in **Settings → Windows Security →
  App & browser control → Smart App Control**. First check the installer against `SHA256SUMS` as described under
  [Download](../README.md#download), and read [Microsoft's FAQ](https://support.microsoft.com/en-us/windows/smart-app-control-frequently-asked-questions-285ea03d-fa88-4d56-882e-6698afdb7003).
  Turning it on again may require resetting Windows.

## Updates

Once at launch and once a day after, openSkydive asks GitHub for the latest
[release](https://github.com/ThinkFlowLab/openSkydive/releases). When it is newer than the version you run, the
tray menu shows **Update available: vX.Y.Z** and Settings → Updates shows a Download button. Both open the
installer for your system in the browser, or the release page if that installer is missing. openSkydive never
installs anything itself: download the new version and install it as you did the first one. Turn the check off
in Settings → Updates → *Check for updates*.

What stays on Windows after you uninstall openSkydive: [Privacy](privacy.md#files-openskydive-keeps-on-your-computer).

## Run from source

For all platforms, use a recent Node.js 22 release (22.12 or later in the 22.x line) to match CI.

### macOS

```bash
git clone https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
scripts/start.sh
```

The first run sets everything up (a few minutes, once). Then a window asks for the two things the agent needs,
and skips any you already have:

1. **Permissions.** Accessibility and Screen Recording. The window opens System Settings at the right place;
   turn on **Jiuwen CUA**, the helper openSkydive sees and clicks through. The window moves on by itself once
   each permission is on.
2. **A model.** Pick any [provider](models.md), enter a model ID and paste its key, which goes to the system keychain.
   OpenRouter with `anthropic/claude-haiku-5.5` is filled in. The window skips this step when that provider's key is
   already in your shell profile, such as `OPENROUTER_API_KEY`.

Open that window again any time from the menu bar: **Permissions and key…**

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org) and the
Command Line Tools (`xcode-select --install`). `start.sh` says which one is missing.

On Windows and Linux the window opens once, even when a key is already found, and again whenever the model has none:

1. **A model.** The list says which providers have a key, and whether it comes from an environment variable or was saved
   in the app. Paste a key to replace a saved one. A variable wins over a saved key: change it there and choose
   **Check again**, with no restart. After removing a variable, restart openSkydive.
2. **How you talk** (Windows only). Dictation, [Cloud voice](live-voice.md) or Streaming.
3. **How it works.** The shortcut, how to pause and stop the agent, and when it asks.

Open it again from the tray icon: **Setup and keys…**

Without a key, `scripts/start.sh --demo` plays a scripted agent. It needs no key and clicks nothing.

### Windows

You need Windows x64 with .NET Framework 4.8 (the agent's Windows driver is compiled with its C# compiler),
[uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org), Git and the Visual
Studio C++ Build Tools. In PowerShell:

```powershell
git clone https://github.com/ThinkFlowLab/openSkydive; cd openSkydive
Set-ExecutionPolicy -Scope Process Bypass -Force
scripts\build-exe.ps1 -Install
```

`build-exe.ps1 -Install` builds the agent and the setup `.exe`, then installs it for the current user.
If you already run the bridge from a source checkout, run `scripts\setup-agent.ps1` again after this driver
upgrade to rebuild the Windows helper.
`Set-ExecutionPolicy -Scope Process Bypass -Force` lets this PowerShell window run the script. SmartScreen warns
on first run because the installer is unsigned. Choose More info → Run anyway. [Smart App Control](#smart-app-control-on-windows)
may also block an app you build yourself, because it is unsigned.

### Linux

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

The window that opens asks only for a model key. The overlay, voice and Guide mode differ a little on Linux: see
[openSkydive on Linux](linux.md).
