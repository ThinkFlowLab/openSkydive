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

The window that opens asks for a model key and how you want to talk. [Cloud voice](#cloud-voice) is one choice and
needs its own key and speech models. Linux has no permissions for the window to request. Keys go to the Secret
Service keyring (GNOME Keyring or KWallet). The agent reads apps through AT-SPI, the Linux accessibility bus.
That part runs on the system Python, `/usr/bin/python3`. Set `COMPUTER_USE_PYTHON` to use another one. The agent's
authors test on Debian 13 and report that listing apps can time out on Debian 12.

What differs on Linux:

- The overlay can appear in the agent's screenshots. Tauri can't hide a window from screen capture on Linux.
- Dictation (the bar's microphone) works only where WebKitGTK, the Linux webview, has speech recognition. Without it,
  type the task, or use [Cloud voice](#cloud-voice).
- With the bar set to open by the tray icon, it opens at the top of the screen. openSkydive can't tell where the
  tray icon is, because Tauri does not report its position on Linux. The tray menu works.
- Guide mode places its rings on the whole X screen. With several monitors or display scaling, a ring can land
  off its target.

## Cloud voice

> **Experimental (preview).** [Cloud voice](live-voice.md), full-duplex voice you can talk over while a task runs,
> works on Linux as on macOS and Windows: the same ears (Gemini, GPT Realtime, OpenRouter, Qwen), the same two local speech
> models and the same rules for pausing, changing and stopping a task. The Linux audio device is newer and has been
> checked on a sound server without audio hardware only; see [what has been checked](#what-has-been-checked).

**What it needs**

- A sound server: PipeWire (with `pipewire-pulse`, the default on Ubuntu 22.10 and later and Debian 12 and later) or
  PulseAudio. The app uses its default microphone and default speaker.
- `libpulse0` and `libspeexdsp1`. The `.deb` depends on both; from source, they are in `scripts/linux-packages.txt`.
  The app loads them only while Cloud voice is on, so it builds and starts without them, and the switch names the one
  that is missing.
- The two local speech models: click **Download** under **Voice** in the panel or in the setup window (about 135 MB),
  or [fetch them by hand](live-voice.md#cloud-voice-the-two-local-speech-models). The `.deb` bundles their runtime
  (`sherpa-onnx`); from source, run
  `uv pip install --python bridge/.venv/bin/python -e "bridge[live,local-words]"` once.
- The ear's key. Pick the ear under **Voice** in the panel, then, for Gemini, GPT Realtime or OpenRouter, paste the key
  and click **Save key**: it goes to the Secret Service keychain (GNOME Keyring or KWallet), which must be running.
  A key set in your login shell's profile or in the environment the app starts in also works, for example
  `GEMINI_API_KEY=... openskydive`; click **Use this key**. The other ears' variables are in
  [Cloud voice](live-voice.md#from-nothing-to-talking-over-a-task).

**The microphone.** Linux has no permission prompt for apps outside a sandbox. If nothing is heard, check in
**Settings → Sound** that the right input is chosen and not muted, and on GNOME that **Settings → Privacy →
Microphone** is on. When the sound server refuses the app, the switch says so.

**Echo.** The app removes its own spoken replies from the microphone with Speex's echo canceller, inside the app,
with what it plays as the reference. Headphones avoid echo altogether. If your desktop already runs the sound
server's echo canceller as its default microphone and speaker (PipeWire's `libpipewire-module-echo-cancel` or
PulseAudio's `module-echo-cancel`), start the app with `OPENSKYDIVE_VOICE_AEC=off` so the echo is not removed twice.

**X11 and Wayland.** The audio does not depend on the display server: Cloud voice hears you and speaks on either. The
agent still needs X11 to see and act (above).

### What has been checked

On an Ubuntu 24.04 arm64 machine with PipeWire 1.0 and no audio hardware, whose default microphone is the monitor of
its dummy speaker (so the microphone hears exactly what the app plays): the device's replies reach the microphone,
the echo canceller removes 31 dB of them after it settles, and a cut leaves the speaker silent within 300 ms. The
real microphone and speakers of a computer, a room's echo, and a whole spoken task have not been checked on Linux
yet. The steps for that are in [Accepting Cloud voice on Linux](live-voice.md#accepting-cloud-voice-on-linux).

## The .deb package

The released `.deb` needs a system whose python3 is 3.11 to 3.14, such as Ubuntu 24.04 or 26.04 or Debian 12 or
13. Install it with `sudo apt install ./openSkydive-Linux.deb`. On Ubuntu 22.04, whose python3 is 3.10, apt refuses
it with `Depends: python3 (>= 3.11) but 3.10… is to be installed`: the agent's driver runs on the system python3 and
needs 3.11 or newer, so install openSkydive on Ubuntu 24.04 or newer. What the package depends on, and how to
build it yourself: [Build the installers](building.md#linux-deb).
