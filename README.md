<p align="center">
  <img src="brand/banner.svg" width="840" alt="openSkydive. Command your desktop as fast as you can say it. Any model. 10x faster than traditional computer-use agents.">
</p>

# openSkydive: the open-source alternative to OpenAI Skydive

**English** · [简体中文](README.zh-CN.md)

**openSkydive is a free desktop agent for macOS, Windows and Linux.** Say or type a task, and an agent clicks
and types through your apps to do it. Use any model, including one that runs on your own computer with Ollama
or LM Studio. Claude Code, Codex, Cursor and other MCP clients can drive it too.

https://github.com/user-attachments/assets/86c48cc8-d33d-4a9b-8b21-6c6cd51c13e8

<p align="center"><sub>openSkydive in 90 seconds. The click test runs in real time. The four tasks are the scripted demos below, sped up. The narration is AI-generated.</sub></p>

<p align="center">
  <b><a href="#download">Download</a></b> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#check-your-setup">Setup check</a> ·
  <a href="#what-it-can-do">Demos</a> ·
  <a href="#performance">Performance</a> ·
  <a href="#openskydive-vs-openai-skydive">Compare with OpenAI Skydive</a> ·
  <b><a href="#guides">Guides</a></b> ·
  <a href="#frequently-asked-questions">FAQ</a> ·
  <a href="https://thinkflowlab.ai/openskydive/">Website</a>
</p>

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml"><img src="https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml/badge.svg" alt="Build installers"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest"><img src="https://img.shields.io/github/v/release/ThinkFlowLab/openSkydive?label=alpha&color=orange" alt="Latest alpha release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-black?logo=apple" alt="macOS 14 or later">
  <img src="https://img.shields.io/badge/Windows-supported-0078D4?logo=windows" alt="Windows">
  <img src="https://img.shields.io/badge/Linux-X11-FCC624?logo=linux&logoColor=black" alt="Linux, X11 sessions">
  <img src="https://img.shields.io/badge/MCP-server-6E56CF" alt="MCP server">
</p>

## Download

Use the installer for your computer. It includes the desktop agent. **You don't need to clone the
repository or install developer tools.** After installing, follow [Quick start](#quick-start).

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-macOS.dmg"><img src="brand/download-macos.svg" width="260" alt="Download openSkydive for macOS 14 or later on Apple silicon (DMG)"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Windows-setup.exe"><img src="brand/download-windows.svg" width="260" alt="Download openSkydive for Windows x64 (setup .exe)"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Linux.deb"><img src="brand/download-linux.svg" width="260" alt="Download openSkydive for Linux x64 (.deb)"></a>
</p>

**Install and open the app.** You can [verify the download](#verify-the-download) first.

| System | Install and launch |
| --- | --- |
| macOS 14 or later, Apple silicon | Open the DMG, drag **openSkydive** into **Applications**, then open it from there. If macOS blocks this build, click **Done**, then **System Settings → Privacy & Security → Open Anyway**. [Screenshots](docs/install.md#macos-could-not-verify-openskydive) |
| Windows x64 (Windows 10 version 2004, build 19041 or later, .NET Framework 4.8) | Run the setup EXE, then open **openSkydive** from Start. For a SmartScreen warning on the verified installer, choose **More info → Run anyway**. If unavailable, check [Smart App Control](docs/install.md#smart-app-control-on-windows). |
| Linux x64, Debian or Ubuntu | Use an X11 desktop with system Python 3.11–3.14. Run `sudo apt install ./openSkydive-Linux.deb`, then launch `/usr/bin/openskydive` as your regular user. [Linux requirements](docs/linux.md) |

The Mac build has no Apple notarization and the Windows installer is unsigned. Keep system protections enabled.

**Already installed?** On Apple silicon Macs and Windows x64, choose **Settings → Updates → Install and restart**.
On Linux, or from 0.3.1 or earlier, [update by hand](#update-by-hand). No such button? See [Updates](docs/install.md#updates).

<a id="verify-the-download"></a>
<details>
<summary><b>Verify the download</b></summary>

Save [SHA256SUMS](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/SHA256SUMS)
and the installer in the same folder. For a [specific release](https://github.com/ThinkFlowLab/openSkydive/releases),
take both files from that release. Run the command in that folder.

| System | Command | Expected result |
| --- | --- | --- |
| macOS | `shasum -a 256 -c --ignore-missing SHA256SUMS` | `openSkydive-macOS.dmg: OK` |
| Windows (PowerShell) | `Get-FileHash openSkydive-Windows-setup.exe -Algorithm SHA256` | Match the `openSkydive-Windows-setup.exe` line in `SHA256SUMS`. The comparison ignores case. |
| Linux | `sha256sum -c --ignore-missing SHA256SUMS` | `openSkydive-Linux.deb: OK` |

If your file is missing or the hash differs, stop and download both files again.

</details>

<a id="update-by-hand"></a>
<details>
<summary><b>Update by hand (Linux, or from 0.3.1 or earlier)</b></summary>

Finish any running task and quit openSkydive from its menu. If you built the old app yourself, back it up. Then install
the latest release over the old app, as in the table above. Keep your settings and saved keys.
On a Mac, grant Jiuwen CUA its permissions again when you come from 0.3.1 or earlier.

Did you download 0.3.2 for Mac on 25 December 2026, before the signed build replaced it? Download the DMG again,
install it over the old app and grant the permissions again.

</details>

<details>
<summary><b>Installing with an AI assistant? Copy this request.</b></summary>

```text
Install or update openSkydive on this computer. Use the README at
https://github.com/ThinkFlowLab/openSkydive#download
Check the OS and CPU. Download the matching installer and SHA256SUMS from the latest GitHub release.
Verify the installer before opening it. Stop if the system is unsupported or the checksum fails.
Preserve existing settings, shortcuts and credentials. Ask me to enter any missing key in the app
and to approve system prompts. Never ask for secrets in chat. Leave voice and MCP settings unchanged.
Run the installed app's --doctor --json and inspect each check, even if healthy is true.
Report the running version, model, permissions and any remaining steps.
Ask before using a paid API or controlling my desktop for a test. Label Demo results separately.
```

</details>

[Updates](docs/install.md#updates) · [All releases](https://github.com/ThinkFlowLab/openSkydive/releases) · [Build the installers yourself](docs/building.md)

## Quick start

1. **Choose what runs your tasks.** The setup window offers a cloud model, your own model and the [Demo](#try-the-panel-without-a-key).
2. **Connect it.** Most providers start with one suggested model. **Connect** saves it and sends it one short request.
3. **Press Option + Space** on Mac, **Alt + Space** on Windows or **Ctrl + Shift + Space** on Linux, and [run a first task](#run-your-first-desktop-task).

| Choose | Connect | On a Mac, turn on two permissions |
| --- | --- | --- |
| ![The first setup page asks what should run your tasks: a cloud model, your own model or the Demo](assets/appearance/setup-start.png) | ![The Connect page: six providers, the ChatGPT plan, the suggested model, a key field and Connect](assets/appearance/setup-model.png) | ![The permissions page lists Accessibility and Screen Recording, each with its state](assets/appearance/setup-permissions.png) |

If the shortcut fails or opens another app, choose **Open openSkydive** in the menu bar or system tray, then change
**Settings → Shortcuts**. **Esc twice** stops a task.

### Try the panel without a key

Choose **Demo** on the first setup page, then **Open the panel**.
Type anything and press **Run**. Four scripted export steps should play without a model call or desktop input.
Skip this on an existing setup unless you want to replace the selected model with Demo.

### Run your first desktop task

Setup skips steps you've already completed. Reopen it from **Permissions and key…** on Mac or
**Setup and keys…** in the Windows or Linux tray.

> Use a test window without private data. Cloud models can receive [screen content](#what-leaves-your-computer)
> and charge for requests even in **Dry run**, which previews steps without clicking or typing.

1. **Choose a model.** Pick **Cloud model** or **Your own model**, then a provider or server. To use another model than the
   suggested one, choose **Another model** and type its ID. It needs to accept images and call tools.

   | Provider | Suggested model | Key |
   | --- | --- | --- |
   | OpenRouter (default) | `qwen/qwen4-35b-a3b` | [OpenRouter API key](https://openrouter.ai/keys) |
   | OpenAI | `gpt-6.1-terra`, or [another model that works here](docs/models.md#openai-models) | [OpenAI API key](https://platform.openai.com/api-keys) |
   | Ollama | `qwen3.5:9b` | None |
   | LM Studio or another server | None. Enter the exact ID your server uses. | Only if your server needs one |

   [All providers and their suggested models](docs/models.md). A local model needs a server that you run yourself, such as
   Ollama or LM Studio. For Ollama, open [Ollama](https://ollama.com/download) and run
   `ollama pull qwen3.5:9b` (about 7 GB). Set its context length to 64k if memory allows.
   Ollama and LM Studio can also run on another computer: change **Address**.
   [Local model requirements](docs/models.md#run-the-agent-on-a-local-model)

2. **Connect it.** For a cloud provider, enter its key in **API key**. Leave it blank if already set. Choose **Connect**.
   When the model has answered, choose **Continue**.
3. **On Mac, grant access to Jiuwen CUA.** Click **Open System Settings** in the setup window.
   Enable **Jiuwen CUA** under both **Accessibility** and **Screen & System Audio Recording**.
   Drag the app tile from the guide into the list if missing. Setup goes on by itself once both are on.
   [Already on but still waiting?](#check-your-setup)
4. **Verify the result.** Open Calculator, choose **Act** in the bar and type
   *Clear Calculator, multiply 12 by 7 and leave the result on screen.* Click **Run** and check that Calculator itself
   shows **84**. Keep the mouse and keyboard still while it works. Using them can pause the task.
   If it fails, [check your setup](#check-your-setup).

Every model you connect stays in **Settings → Models**, where **Use** switches to it.

<details>
<summary><b>Talk to the agent while it works (macOS and Windows, preview)</b></summary>

Open **Settings → Voice**, choose **Gemini** or **GPT Realtime** and select **Use this key** or
enter that provider's key and choose **Save key**. Click **Download** if prompted to install both local
speech models. Then click the microphone in the bar and allow access to it.
Gemini can start listening when the bar opens once configured. Cloud voice sends speech to its provider,
even with a local desktop model. Choose **Dictation** to keep cloud voice off.

During a task, say “Wait” and check that it pauses. Say “Continue” to resume.
If a change didn't get through, repeat the change. [Voice setup and limits](docs/live-voice.md)

</details>

## Check your setup

Compare the running version in **Settings → Updates** with the release you downloaded.
Run the command below as the desktop user. It checks the setup without calling a model.
Omit `--json` for a text report.

**macOS · Terminal**

```bash
/Applications/openSkydive.app/Contents/MacOS/openskydive --doctor --json
```

**Windows · PowerShell** (default install folder)

```powershell
& "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --doctor --json | Out-Host
```

**Linux · Terminal in the X11 session**

```bash
/usr/bin/openskydive --doctor --json
```

For a real desktop task, confirm `healthy` is `true` **and** inspect `checks`. A warning can still give exit code 0.

- On every system, `model`, `model_key` and `agent_runtime` should be `ok`. Read the `text` of the `model`
  entry to confirm the provider and model. `demo/scripted` only runs the demo.
- On a Mac, both `accessibility_permission` and `screen_recording_permission` should be `ok`.
  A `permissions` warning means access is unverified.
- On Linux, `desktop_session` should be `ok`. On Wayland, sign in to an X11 session.
- `Fast local model: off` is a `local_model` warning. This accelerator is optional for ordinary tasks.

If a check says `missing`, review its `fix`, correct the problem and rerun the check. For a real model, adding `--ping` after
`--doctor` sends one short request that may cost money. Look for `answered` in the `model_reply` text.
Use the [Calculator task](#run-your-first-desktop-task) to verify actual desktop control.

<details>
<summary><b>Mac permissions look on but the check fails after an update</b></summary>

The switches can point to an older copy of **Jiuwen CUA**. Open **Permissions and key…** in the menu bar.
On the permissions page, wait about 15 seconds, click **Reset and ask again**, then drag **Jiuwen CUA** from
the guide into the list and enable it.

If dragging fails, use **Copy App Path** in the guide. In System Settings, remove only the stale **Jiuwen CUA**
entry with **−** if still present. Click **+**, press **Shift + Command + G**, paste the path and open the selected
app. Repeat for the other permission if needed. Reopen the app if prompted and rerun the check.
The helper's path can change with each build.

</details>

| Symptom | What to check |
| --- | --- |
| Every task plays the same export | In **Settings → Models**, choose **Use** beside a model you connected, or connect one and save. |
| The app asks for the wrong key | Choose the provider first. OpenAI uses `OPENAI_API_KEY`, OpenRouter uses `OPENROUTER_API_KEY`. An environment variable takes priority over a saved key. |
| Local model won't connect | Start the server and check the address and the model ID. Default ports are `11434` for Ollama and `1234` for LM Studio. |

[More troubleshooting](docs/setup-check.md) · [Other models](docs/models.md)

## Performance

Results from 28–29 December 2026 with Qwen4 35B A3B through OpenRouter. Each test scores a different task set.

| Benchmark | Observed result | Scope |
| --- | --- | --- |
| [Desktop tasks](docs/benchmarks.md#macos-desktop-tasks) | 35/36 and 39/40 | Two macOS task sets with automatic confirmations |
| [SkyBench](docs/benchmarks.md#skybench) | Linux 3/3, macOS 2/3, Windows ungraded | Three job applications per platform |
| [Realtime-Bench 2.0](docs/benchmarks.md#realtime-bench) | 1/15 | One macOS pilot, web 1/10 and games 0/5 |
| [OSWorld 2.0](#longer-workflows-scripted) | No score | Scripted demos |

### openSkydive vs. traditional computer-use agents

A traditional computer-use agent calls the model once for every click or keystroke: take a screenshot, ask the
model, act, and again. openSkydive's agent can carry out several steps in one model call, and with the
[local model](docs/models.md#the-agent-and-the-local-model-opt-in) installed it clicks a moving target by itself. Below, the left
side is openSkydive's classic agent ([v1](docs/jiuwen-agent.md#the-classic-agent-v1)), which works the traditional
way. The right side is openSkydive's agent. Both use Claude Haiku 5.5 through OpenRouter.

<p align="center"><img src="assets/demo/vs-click-test.gif" width="100%" alt="Side by side on Linux: the traditional agent clicks a moving blue square 10 times in one minute, openSkydive 218 times."></p>

<p align="center"><sub>Click the blue square every time it moves. In one minute: 10 clicks for the traditional agent, 218 for openSkydive. Sped up 3.5 times. In repeated runs on Linux: 11 to 13 against 199 to 221.</sub></p>

<p align="center"><img src="assets/demo/vs-inbox.gif" width="100%" alt="Side by side on macOS: both agents archive the unread tickets in a 40-ticket inbox; openSkydive finishes first."></p>

<p align="center"><sub>Archive every unread ticket in a 40-ticket inbox. openSkydive: 57 seconds and 11 model calls. The traditional agent: 98 seconds and 18 model calls. One run each, sped up. Over repeated runs the gap changes, and on macOS it closes: see Benchmarks.</sub></p>

More runs and the method are in [Benchmarks](docs/benchmarks.md#results-at-a-glance).

## What it can do

These are recordings of the real agent with Claude Haiku 5.5 through OpenRouter. Parts are sped up, and the key
moments are held and enlarged. In some takes the recording script answered the agent's question in the person's
place.

<table>
  <tr>
    <th width="50%">Say what you want done</th>
    <th width="50%">Ask before paying</th>
  </tr>
  <tr>
    <td><img src="assets/demo/real-hotkey-form.gif" width="100%" alt="Option+Space opens the bar, the task is typed, the screen edge turns blue while the agent fills in a form, and it asks before it submits."></td>
    <td><img src="assets/demo/real-ask-first.gif" width="100%" alt="The agent fills in a supplier payment and asks Pay invoice INV-2041 before it presses Pay now."></td>
  </tr>
  <tr>
    <td>Press ⌥Space and type the task. The screen edge is blue while the agent works and amber while it waits for you.</td>
    <td>In Safe mode, the agent asks before it pays, sends or deletes, and waits for your answer.</td>
  </tr>
  <tr>
    <th>Touch the mouse to pause</th>
    <th>Driven by Claude Code over MCP</th>
  </tr>
  <tr>
    <td><img src="assets/demo/real-pause-stop.gif" width="100%" alt="The person moves the mouse, the agent pauses, resumes when asked, and Esc Esc stops it."></td>
    <td><img src="assets/demo/real-mcp.gif" width="100%" alt="Claude Code fills in a form through openSkydive's MCP tools, and Esc Esc stops its second task."></td>
  </tr>
  <tr>
    <td>Move the mouse or press a key and the agent pauses. Resume when you are ready. Esc Esc stops it.</td>
    <td>Claude Code starts tasks through openSkydive's MCP tools. Esc Esc stops them too.</td>
  </tr>
</table>

<p align="center"><img src="assets/demo/real-everyday.gif" width="100%" alt="Five everyday tasks on Linux: archive unread mail, work out 12 times 7 in a calculator, fill in and submit a form, download a report when it is ready, and draw and drag on a whiteboard."></p>

<p align="center"><sub>Not just clicking squares: an inbox, a calculator, a form, a report download and a whiteboard, on Linux. Sped up.</sub></p>

### Longer workflows (scripted)

Each clip is a short slice of a long workflow from [OSWorld 2.0](https://osworld-v2.xlang.ai/), a benchmark of
computer-use tasks. These are scripted demos. The steps play from a script in `scripts/demo-grid/`. The pill is drawn
larger than in the app so it stays readable.

<table>
  <tr>
    <th width="50%">File an expense claim from a receipt</th>
    <th width="50%">Keep a purchase sheet in sync with chat</th>
  </tr>
  <tr>
    <td><img src="assets/demo/expense-claim.gif" width="100%" alt="The agent finds an order email in Thunderbird, fills in an ExpenseFlow claim form, and asks before it submits the claim."></td>
    <td><img src="assets/demo/purchase-sheet.gif" width="100%" alt="The agent copies approved purchase requests from a team chat into LibreOffice Calc and adds an approval that arrives while it works."></td>
  </tr>
  <tr>
    <td>Finds the order in Thunderbird and fills in the claim form. It asks before it submits.<br><sub>Adapted from the OSWorld 2.0 ExpenseFlow workflow</sub></td>
    <td>Sarah approves two monitors while the agent works. The agent adds her row before it finishes.<br><sub>Adapted from OSWorld 2.0 Task035</sub></td>
  </tr>
  <tr>
    <th>Model a bracket from a drawing</th>
    <th>Ask when two sources disagree</th>
  </tr>
  <tr>
    <td><img src="assets/demo/cad-bracket.gif" width="100%" alt="The agent reads a bracket drawing, builds the part in FreeCAD feature by feature, and exports a STEP file."></td>
    <td><img src="assets/demo/ask-first.gif" width="100%" alt="The agent finds different totals on an invoice and a quote, turns the screen edge amber, and asks before it uses the invoice total."></td>
  </tr>
  <tr>
    <td>Reads the dimensions off the drawing, builds the part in FreeCAD and exports a STEP file.<br><sub>Adapted from the OSWorld 2.0 FreeCAD bracket task</sub></td>
    <td>The invoice and the quote give different totals. The screen edge turns amber and the agent waits for your answer.<br><sub>Inspired by the OSWorld 2.0 proactive-interaction category</sub></td>
  </tr>
</table>

## Run from source

Use this route if you want to change the code. Install Git, [uv](https://docs.astral.sh/uv/),
[Rust](https://rustup.rs) and [Node.js](https://nodejs.org) 22.12 or later in the 22.x series.
On Mac, install the Command Line Tools with `xcode-select --install` if missing.

Clone the repository with `git clone https://github.com/ThinkFlowLab/openSkydive`, then `cd openSkydive`.

- **macOS** — Run `scripts/start.sh`.
- **Debian or Ubuntu (X11)** — Run `sudo apt install $(cat scripts/linux-packages.txt)`, then `scripts/start.sh`.
- **Windows x64** — Install the Visual Studio C++ Build Tools and .NET Framework 4.8. To run from the checkout,
  open PowerShell in the repository root and run each command in order. Wait for `Done.` from the first command
  before continuing.

  ```powershell
  .\scripts\setup-agent.ps1
  npm ci
  npx tauri dev
  ```

  If the welcome window says **Agent runtime: not found** and shows `bridge\runtime\python.exe`, run
  `.\scripts\setup-agent.ps1` again, then choose **Try again**. The script creates `bridge\.venv` and builds
  the Windows driver. Run it again after a driver update.

  To build and install the app for the current user instead, run `.\scripts\build-exe.ps1 -Install`.
  [Windows build details](docs/install.md#windows)

On first launch, follow [Quick start](#quick-start).

To check a source checkout on macOS, Linux or Windows, run this command from the repository root after setting
up the agent. On Windows, stop `npx tauri dev` first so Cargo can rebuild the executable if needed.

```sh
cargo run --manifest-path src-tauri/Cargo.toml --quiet -- --doctor --json
```

This checks the local setup without calling a model. For an installed app, see [Check your setup](#check-your-setup).

## Guides

| I want to | Guide |
| --- | --- |
| Fix a blocked install, update, or run from source | [Install](docs/install.md) |
| Choose a mode, change shortcuts or the look | [Use openSkydive](docs/using.md) |
| Set up a provider, a custom server or a local model | [Models](docs/models.md) |
| Talk to the agent while it works (experimental) | [Cloud voice](docs/live-voice.md) |
| See how the agent works and what we measured | [Agent architecture](docs/architecture.md) |
| Limit the agent to one app | [Private mode](docs/private-mode.md) |
| See what is sent, to whom, and what is stored | [Privacy](docs/privacy.md) |
| Connect Claude Code, Codex or Cursor | [MCP](docs/mcp.md) |
| Find out why something does not work | [Check your setup](docs/setup-check.md) |

[All guides](docs/README.md), including Linux, benchmarks and the agent.

## openSkydive vs. OpenAI Skydive

Both let you control your desktop by voice or text. With openSkydive you choose the system, the model and how
much the agent may do.

| | openSkydive | OpenAI Skydive |
| --- | --- | --- |
| Systems | macOS 14 or later, Windows x64 and Linux x64 (X11) | The ChatGPT desktop app for Mac, on macOS 26 or later |
| Access | Free under [Apache-2.0](LICENSE), with no account. You pay your model provider; a model on your own computer costs nothing. | ChatGPT Pro, except in the EEA, the United Kingdom and Switzerland, or a Business Premium seat. Not included in ChatGPT Plus. |
| Models | Any: OpenRouter, Anthropic, OpenAI, a ChatGPT plan, Google, DeepSeek, Ollama, LM Studio or an OpenAI-compatible server | OpenAI's models |
| Source code | Open. You can read it, change it and fork it. | Closed |
| What the model gets | Your task, and the accessibility text and screenshots of the apps the agent works in, or of one app in [Private mode](docs/private-mode.md). With Cloud voice on, the voice provider gets your speech. | Live video of your screen and audio from your microphone in voice mode |
| Before risky steps | In Normal mode, the default, it runs commands directly and tries to ask only before deleting for good, paying when you did not say how much and to whom, or, on Windows, pressing [a few shortcuts](docs/using.md#normal-and-safe-mode), such as one that sends, discards, quits, closes a document or pastes a command. In Safe mode it also tries to ask before sending, deleting, paying or running a command that is not harmless. Dry run, Guide and *Ask before every click or keystroke* limit it further. | Asks before it sends a message or shares sensitive information |

Details for OpenAI Skydive are from OpenAI's [access guide](https://learn.chatgpt.com/docs/features/skydive),
[Mac guide](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac) and
[announcement](https://openai.com/index/meet-skydive/), as of December 2026.

## Features

- **Built for long tasks.** The agent reads each app's accessibility tree as well as screenshots, and its
  harness is made for long work across several apps ([paper](https://arxiv.org/abs/2611.36988)).
- **Voice or text.** Speak while the bar is open, or type. A finished sentence starts the task. With
  [Cloud voice](docs/live-voice.md) (macOS and Windows, experimental), you can talk over a running task to change it.
- **[Two agent architectures](#two-agent-architectures).** Your words go to a brain model that you pick, or one Gemini Live
  session hears you and acts (**Streaming**, experimental).
- **[Four modes](docs/using.md#modes).** Act does the task with the app in front. Background does it without bringing
  the app to the front. Dry run shows each step and clicks nothing, then offers to run it for real. Guide shows you each step to do yourself.
- **Normal and Safe mode.** [Normal mode](docs/using.md#normal-and-safe-mode), the default, does what you asked without
  asking again, and that includes running commands in a terminal. It tries to ask only before deleting for good,
  paying when you did not say how much and to whom, or, on Windows, pressing a few shortcuts, such as one that sends, discards, quits, closes a document or pastes a command. In Safe mode the agent also tries to ask before sending, deleting,
  paying or running a command, and waits for you. Both miss some. For a hard guarantee, turn on *Ask before every click
  or keystroke*.
  [How sure is "asks first"?](docs/using.md#how-sure-is-asks-first)
- **Stop and pause.** Esc Esc stops the task. In Act mode, touching the mouse or keyboard pauses it, unless you turn
  that off. While the agent is clicking or typing, a brief touch may not count: keep moving the mouse for about half a
  second to pause it there and then. On Linux (X11), a key, a click or the wheel does so too. In the other cases (keys,
  clicks and the wheel on Windows and macOS, moving the mouse during a step that drags, Wayland) it pauses when that step ends, if you keep going.
- **[Change course mid-task](docs/using.md#change-course-mid-task).** Type "not 30, make it 20" while it works.
- **[Private mode](docs/private-mode.md).** The agent works in one app you pick. openSkydive checks each step's
  code before it runs. Code written to get past the check could still reach another app.
- **[Any model](docs/models.md).** OpenRouter, Anthropic, OpenAI, your [ChatGPT plan](docs/chatgpt-plan.md), Google, DeepSeek, Ollama, LM Studio, or any
  OpenAI-compatible server.
- **[MCP server](docs/mcp.md).** Claude Code, Codex, Cursor and other MCP clients can start tasks that show in the overlay.
- **[Your layout](docs/using.md#appearance).** The bar opens at the top of the screen and goes where you drag it, and
  Glide the mascot sits in a corner until you turn it off.
- **Local history.** Finished tasks are listed on your computer, with no screenshots. **History** in the panel shows
  each one in full and puts its request back in the box to edit.
- **[Windows direct input](docs/using.md#windows-direct-input-to-controls-preview) (preview).** The agent can click and
  type in supported controls behind other windows.

## How it works

```mermaid
flowchart TB
    U(["You: voice or text"])
    C(["Other agents via MCP"])

    subgraph app ["openSkydive"]
        O["<b>Overlay</b><br/>TypeScript"]
        R["<b>Rust core</b><br/>Tauri 2"]
        B["<b>Python bridge</b>"]
        A["<b>Agent</b><br/>built on openJiuwen"]
    end

    M[("Models,<br/>cloud or local")]
    P[["Your apps"]]

    U --> O
    C -->|"127.0.0.1 socket"| R
    O <-->|"commands and events"| R
    R <-->|"one JSON line each way"| B
    B --> A
    A <--> M
    A -->|"clicks and keystrokes"| P
    P -.->|"accessibility tree,<br/>screenshots"| A

    classDef person fill:#dbeafe,stroke:#2563eb,stroke-width:2px,color:#1e3a8a
    classDef core fill:#ede9fe,stroke:#7c3aed,stroke-width:2px,color:#3b0764
    classDef agent fill:#dcfce7,stroke:#16a34a,stroke-width:2px,color:#14532d
    classDef outside fill:#f3f4f6,stroke:#6b7280,stroke-width:2px,color:#111827
    class U,C person
    class O,R,B core
    class A agent
    class M,P outside
    style app fill:transparent,stroke:#a78bfa,stroke-width:2px,stroke-dasharray:6 4
```

The overlay sends commands (`start`, `stop`, `pause`, `answer`) and draws the events that come back (`step`,
`confirm`, `done`, `failed`). The Rust core starts the bridge, registers the global hotkeys and reads keys from
the keychain. The TypeScript, Rust and Python tests all check the same contract, `protocol/fixtures.jsonl`.

The agent is openSkydive's own, built on openJiuwen's `DeepAgent` and the native drivers of
[openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use). It reads each app's accessibility tree
and screenshots, then clicks and types through those drivers.
The harness is described in [Towards Hyper Agents for Long-Horizon Computer Use](https://arxiv.org/abs/2611.36988)
(Yu et al., 2026).

### Two agent architectures

The agent can get your request in two ways. You pick one in **Settings → Models → How tasks run**.

```mermaid
flowchart TB
    subgraph cascaded ["Cascaded streaming (default)"]
        direction LR
        U1(["You"]) -->|"voice"| V1["Voice model<br/>or dictation"]
        V1 -->|"text"| M1["Brain model<br/>cloud or local"]
        M1 -->|"action"| H1["Checks, then<br/>clicks and keys"]
        H1 -.->|"window text,<br/>screenshot when asked"| M1
    end

    subgraph endtoend ["End-to-end streaming (experimental)"]
        direction LR
        U2(["You"]) -->|"voice"| L2["One live model<br/>Gemini Live"]
        L2 -->|"action"| H2["Checks, then<br/>clicks and keys"]
        H2 -.->|"window text<br/>and screenshot"| L2
    end

    cascaded ~~~ endtoend

    classDef person fill:#dbeafe,stroke:#2563eb,stroke-width:2px,color:#1e3a8a
    classDef model fill:#ede9fe,stroke:#7c3aed,stroke-width:2px,color:#3b0764
    classDef hands fill:#dcfce7,stroke:#16a34a,stroke-width:2px,color:#14532d
    class U1,U2 person
    class V1,M1,L2 model
    class H1,H2 hands
    style cascaded fill:transparent,stroke:#a78bfa,stroke-width:2px,stroke-dasharray:6 4
    style endtoend fill:transparent,stroke:#a78bfa,stroke-width:2px,stroke-dasharray:6 4
```

| | Cascaded streaming | End-to-end streaming |
| --- | --- | --- |
| In Settings | **Cloud model** or **Your model** | **Streaming** |
| Which model acts | The one you pick, in the cloud or on your computer | Gemini Live only |
| Private mode | Yes, with dictation or typing | No |
| Linux | Typed tasks, and dictation on [some systems](docs/linux.md) | No |
| Mail task, median of 3 runs | 4.8 s | 3.1 s |
| Sum in Calculator, correct runs | 7.0, 7.1 and 14.6 s | 10.0 and 13.7 s, one wrong |
| Spoken tasks done right | 17 of 21 | 17 of 21 |
| Wrong runs that said "done" | 1 of 4 | 3 of 4 |

These are test runs on one Mac on 22 December 2026. We expect the app to be slower. In the tests a task started
before the sentence was over (early start), which the app no longer does. The tests also left out the 0.5 s that the app waits after each end-to-end action, and the 1.2 s or more that it now waits after each picture, so end-to-end may no longer be the faster one. [Agent architecture](docs/architecture.md) explains both designs, their limits and an experiment that runs
fully on the Mac.

## What leaves your computer

- **Your model provider** gets your task, and the screenshots and accessibility text of the apps the agent works
  in. Outside Private mode it also gets the names of running apps, on Windows of your default browser, and of installed apps when an app is not found.
  On Windows, also only outside Private mode, after each action that can open something it gets the names of up to three other apps that newly show
  a window, each with up to two window titles.
  With Ollama or LM Studio, model calls stay on your computer, unless you enter another computer's address.
  With **Streaming** picked in Settings, Google gets these
  instead, and with **Qwen Omni (realtime)**, Alibaba Cloud does. Both get a long window's text in parts, the later ones when
  the model asks for them.
- **Dictation** turns your voice into text on your Mac on macOS. On Windows, the speech recognition may send your audio
  to Microsoft.
- **Cloud voice** with Gemini starts when you open the bar, once you have given the app a Gemini key and downloaded the speech
  models, unless **Dictation** is picked in **Settings → Voice** (settings saved by an earlier version may have it picked). Without them, and with the other providers, it is off until you turn it on. A voice you left on starts again with the bar. It sends your speech to the provider you choose: Google, OpenAI,
  OpenRouter (which passes it on to OpenAI) or Alibaba Cloud. With **Local ASR + Chat**, which you set up yourself, your speech
  becomes text on your computer and the text goes to the chat server you chose, not the sound. Google also gets a task's result and its approval questions, to read them aloud, unless you mute it.
  Pictures of your screen go with it only if you turn that on. The GPT-Live preview, which you start from a
  checkout, sends the microphone's sound all the time it is connected.
- [Weather forecasts](docs/privacy.md#optional-weather-forecasts) are off by default. If you opt in, Act mode sends MET Norway the approximate coordinates of the city you ask about.
- **Other agents through MCP** are off by default. They get step titles, questions and results, which can name what
  is on your screen. An agent that drives also gets the screenshots and text its steps return.
  Whatever they get also goes to their own model provider.
- **GitHub** gets one request at launch and once a day, to check for updates, and one when you click **Check now**. You can turn the daily check off. A new version is downloaded only when you click **Install and restart** or **Download**.
- **Your keys** go only to the provider they belong to, or to the gateway you set ([models](docs/models.md)).

**Text the agent types is kept on your computer in plain text, passwords included.** The computer-use driver writes it to
`.computer-use/logs` in your user folder, in Private mode too. The log also keeps the code of every step, and the titles
and text the agent read from your windows. openSkydive has no setting to turn it off, and the files stay until you
delete them.

[Privacy in detail](docs/privacy.md) has more on each of these, and on the other files openSkydive keeps.

## Frequently asked questions

### Is openSkydive free?

Yes. The app is open source under Apache-2.0 and needs no account. You pay only the model provider you pick. A
model that runs on your own computer through Ollama or LM Studio costs nothing.

### Does it work on Windows and Linux?

Yes. There are installers for Windows x64, for Linux x64 and for Macs with Apple silicon on macOS 14 or later.
Linux needs an X11 session: on Wayland the agent can read apps, but it can't take screenshots, click or type.
OpenAI Skydive runs only in the ChatGPT desktop app for Mac.

### Do I need a ChatGPT subscription?

No. Use a key from OpenRouter, Anthropic, OpenAI, Google or DeepSeek, or a model on
your own computer with no key. See [Models](docs/models.md). If you have a ChatGPT plan, you can
[sign in and run tasks on it](docs/chatgpt-plan.md) without a key.

### Can it run with a local model?

Yes, on a model server you run yourself. Install Ollama or LM Studio, download a model there and keep the
server running, on this computer or another one of yours. Then pick it in Settings → Models. Model calls stay
on your computer, unless you enter another computer's address. See
[what we tested and the limits](docs/models.md#run-the-agent-on-a-local-model). The model setting
does not cover your voice. With **Dictation** it stays on your Mac on macOS, and on Windows the speech recognition may
send it to Microsoft. Cloud voice sends it to the voice provider, even with a local model; **Local ASR + Chat** sends only
its text, to the chat server you set up. Type the task to keep it local. See [What leaves your computer](#what-leaves-your-computer).

The **click helper** (fast local model) is a separate, optional model that needs no server. It finds things on
the screen for the agent, such as "the blue button", and can click them repeatedly. openSkydive loads it on
this computer. You download its files yourself; on Windows and Linux you also install PyTorch, and it expects
an NVIDIA card. On Linux, repeated clicking also needs RapidOCR. Today the click helper mainly speeds up
repeated clicking. Tasks still run on the model you chose in Settings → Models.
[Set up the click helper](docs/local-model.md#with-the-installed-app)

### Can I try it without a key?

Yes. Pick **Demo** in Settings → Models, or in the setup window. It plays a scripted task: no model runs, nothing is sent over the network, and nothing is clicked. From a checkout, `scripts/start.sh --demo` does the same.

### Will it click something I did not want?

It can make mistakes. In Normal mode, the default, it does what you asked without asking again, and runs commands directly. In Safe mode (Settings →
Privacy and safety) it tries to ask before sending, deleting or paying, and that check misses some risky steps. For a hard guarantee, turn on *Ask before every click or keystroke*. Dry run shows each step and
clicks nothing, and **Esc Esc** stops a task at any time. See [How sure is "asks first"?](docs/using.md#how-sure-is-asks-first)

### Which language does it answer in?

By default, the language it hears or reads from you. If it guesses wrong, for example Chinese steps for a short
English request, pick yours in Settings → Appearance → **My language**. The task model, cloud voice and dictation then
follow it. See [My language](docs/using.md#my-language).

### Can Claude Code, Codex or Cursor use it?

Yes. openSkydive is an MCP server. Another agent can drive each click itself, or hand a whole task to
openSkydive's agent. Each step shows in the overlay, and risky ones wait for your Allow or Skip. See
[Use it from other agents](docs/mcp.md).

### What agent does openSkydive use?

Its own. It is built on openJiuwen's `DeepAgent` and the native drivers of openJiuwen computer-use. It reads each app's
accessibility tree as well as screenshots, and it is made for long tasks across several apps. openSkydive adds the
overlay, installers for all three systems, an MCP server, Private mode for one app, and Dry run and Guide modes.
See [How it works](#how-it-works) and [Acknowledgements](#acknowledgements).

### Is openSkydive affiliated with OpenAI?

No. openSkydive is an independent project by [ThinkFlow Lab](https://thinkflowlab.ai/).

## Contributing

Pull requests are welcome, and so are test results from your system. [CONTRIBUTING.md](CONTRIBUTING.md) covers
setup, the checks, where things live and how to add a language or a model provider. Start with an issue labelled
[`good first issue`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22good+first+issue%22),
or ask in [Discussions](https://github.com/ThinkFlowLab/openSkydive/discussions).

```bash
scripts/start.sh --demo  # set up a checkout and run the scripted agent: no key, clicks nothing
scripts/test.sh          # all suites: TypeScript, Rust and Python
```

## Acknowledgements

- [openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use) (Apache-2.0), the native drivers
  and the classic agent, and openJiuwen's `DeepAgent`, which openSkydive's agent is built on. The harness mechanisms are
  described in Yu et al.,
  [arXiv:2611.36988](https://arxiv.org/abs/2611.36988).
- [Tauri](https://tauri.app), the desktop shell.
- [GUI-Actor](https://github.com/microsoft/GUI-Actor) (MIT, Copyright (c) 2025 Microsoft), the pointer head
  that `locate`'s local model code adapts (`bridge/openskydive_bridge/gui_actor*.py`), and the
  [GUI-Actor-2B-Qwen2-VL](https://huggingface.co/microsoft/GUI-Actor-2B-Qwen2-VL) weights it runs (MIT; built on
  [Qwen2-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct), Apache-2.0), which are not shipped.

## Citation

If you use openSkydive in your research, please cite it. GitHub's **Cite this repository** button builds a citation
from [CITATION.cff](CITATION.cff).

```bibtex
@software{yuan2026openskydive,
  author  = {Yuan, Kai and Wang, Hongxing and Chang, Zherui and
             Tsvirka, Zakhar and Singh, Shashank and Sirata, Aleh},
  title   = {{openSkydive}: An Open-Source Desktop Overlay for Computer-Use Agents},
  year    = {2026},
  version = {0.4.1},
  url     = {https://github.com/ThinkFlowLab/openSkydive}
}
```

If you use the agent, please also cite the openJiuwen paper:

```bibtex
@misc{yu2026hyperagents,
  title         = {Towards Hyper Agents for Long-Horizon Computer Use: Harness Mechanisms in {openJiuwen}},
  author        = {Tao Yu and Xinyu Zhang and Kwangyang Chia and Zhiwen Huang and Xiaoneng Xiang and
                   Yangkai Ding and Ruifeng Shi and Zheng Wang and Bingzheng Gan and Lan Hu and Tuo Xu and
                   Hongbo Wang and Qi Ye and Xuefeng Jin and Zhangchun Zhao},
  year          = {2026},
  eprint        = {2611.36988},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  doi           = {10.48550/arXiv.2611.36988},
  url           = {https://arxiv.org/abs/2611.36988}
}
```

## License

Apache-2.0. See [LICENSE](LICENSE).

openSkydive is an independent project and is not affiliated with OpenAI.
