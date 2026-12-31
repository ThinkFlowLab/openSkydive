[← openSkydive](../README.md) · [All guides](README.md)

# Install, update and run from source

The download buttons and the checksum check are in the [README](../README.md#download).

## If your system blocks the first launch

macOS and Windows warn about openSkydive or block it because it is not signed yet. Before you allow it, check the download against `SHA256SUMS` as described under [Download](../README.md#download).

### macOS could not verify openSkydive

macOS says it could not verify openSkydive because the app is not signed with an Apple Developer ID or notarized by
Apple yet.

1. In the "openSkydive" Not Opened message, click **Done**. The highlighted button, **Move to Trash**,
   removes the app from Applications.
2. Open **System Settings → Privacy & Security**, scroll down to **Security** and click **Open Anyway** next to
   "openSkydive" was blocked to protect your Mac.
3. Click **Open Anyway** again (**Open** on some macOS versions), then confirm with your password or Touch ID if macOS
   asks.

<table>
  <tr>
    <th>1. Click Done</th>
    <th>2. Click Open Anyway in Settings</th>
    <th>3. Click Open Anyway again</th>
  </tr>
  <tr>
    <td valign="top"><img src="../assets/install/macos-1-not-opened.png" width="200" alt="The macOS message 'openSkydive Not Opened', with the buttons Move to Trash and Done."></td>
    <td valign="top"><img src="../assets/install/macos-2-open-anyway.png" width="370" alt="The Security section of Privacy & Security in System Settings, with an Open Anyway button next to 'openSkydive was blocked to protect your Mac'."></td>
    <td valign="top"><img src="../assets/install/macos-3-confirm.png" width="200" alt="The macOS message 'Open openSkydive?', with the buttons Move to Trash, Open Anyway and Done."></td>
  </tr>
</table>

Settings shows **Open Anyway** for about an hour after macOS blocks the app. If the button is missing, open openSkydive
again and return to that page. macOS may ask again after you install a new version.

### Windows SmartScreen

SmartScreen warns when you run the installer because it is unsigned. Choose **More info**, then **Run anyway**. If
Windows blocks openSkydive and shows no **Run anyway**, see [Smart App Control](#smart-app-control-on-windows).

### Smart App Control on Windows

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
tray menu shows **Update available: vX.Y.Z** and Settings → Updates offers it. Turn the check off in Settings →
Updates → *Check for updates*.

- **Install and restart** downloads the new version, checks its signature, replaces the app and opens it again. Nothing
  is installed without this click. While a task runs, the download waits: finish or stop the task, then click again. If
  another agent uses openSkydive through MCP, close that agent first.
- **Download** opens the installer in the browser. Install it as you did the first one.

The first time a newer version starts, Settings opens on **Updates** and names the version, the shortcut that opens the
bar and a link to what changed. That is also so after you install the version by hand. When something is still missing
for a task, the setup window opens instead.

You see **Install and restart** on an Apple silicon Mac and on Windows x64, when the release has signed update files.
A Mac app that you opened from the disk image shows only **Download**: move it to Applications first. On Linux,
install the new `.deb` as you did the first one, or [replace the unpacked folder](linux.md#other-distributions). When the download or its check fails, the page says why and your
version stays. On Windows, openSkydive closes before the installer replaces its files: if the installer then reports a
problem, download the new version and install it by hand. A Mac asks for an administrator's password when your account
cannot change the app's folder.

**Settings → Updates → Check now** asks GitHub at once, also when the daily check is off. It says whether you are up to
date, which release is newer, or why it could not check.

On Windows and Linux one copy of openSkydive runs for each settings folder. Opening it again shows the bar of the copy that
runs, so quit that copy before you open a new version. To run a second copy from source beside the installed app, set
`OPENSKYDIVE_HOME` to another folder for it.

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
2. **A model.** Pick any [provider](models.md), enter a model ID and paste its key, which goes to the system keychain. With a [ChatGPT plan](chatgpt-plan.md), sign in instead.
   OpenRouter with `qwen/qwen4-35b-a3b` is filled in. The window skips this step when that provider's key is
   already in your shell profile, such as `OPENROUTER_API_KEY`.

Open that window again any time from the menu bar: **Permissions and key…**

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org) and the
Command Line Tools (`xcode-select --install`). `start.sh` says which one is missing.

On Windows and Linux the window opens once, even when a key is already found, and again whenever the model has none:

1. **A model.** The list says which providers have a key, and whether it comes from an environment variable or was saved
   in the app. Paste a key to replace a saved one. A variable wins over a saved key: change it there and choose
   **Check again**, with no restart. After removing a variable, restart openSkydive.
2. **How you talk** (Windows only). Dictation, [Cloud voice](live-voice.md) or Streaming. With a Gemini key saved in the app, Gemini is
   picked already, and it listens when you open the bar once its speech models are downloaded.
3. **How it works.** The shortcut, how to pause and stop the agent, and when it asks.

Open it again from the tray icon: **Setup and keys…**

Without a key, `scripts/start.sh --demo` plays a scripted agent. It needs no key and clicks nothing.

### Windows

You need Windows 10 version 2004 (build 19041) or later, x64, with .NET Framework 4.8 (the agent's Windows driver is compiled with its C# compiler),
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

- **ARM64.** Windows on ARM is not supported: the app and its driver are built for x64 only.
- **Blur.** The blur behind the bar needs Windows 11. On Windows 10 the bar has a plain dark background.
- **Windows N and Windows Server.** They do not have the Windows component that openSkydive records your voice with
  (Voice Capture DSP). On Windows N, install the Media Feature Pack in Settings → Optional features.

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
