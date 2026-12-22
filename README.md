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
  <a href="#what-it-can-do">Demos</a> ·
  <a href="#openskydive-vs-traditional-computer-use-agents">vs. traditional agents</a> ·
  <a href="#quick-start">Quick start</a> ·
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

Choose an installer below, then [try the demo or run your first task](#quick-start). Installers contain
the latest release. For changes still on `main`, [run from source](docs/install.md#run-from-source).

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-macOS.dmg"><img src="brand/download-macos.svg" width="260" alt="Download openSkydive for macOS 14 or later on Apple silicon (DMG)"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Windows-setup.exe"><img src="brand/download-windows.svg" width="260" alt="Download openSkydive for Windows x64 (setup .exe)"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Linux.deb"><img src="brand/download-linux.svg" width="260" alt="Download openSkydive for Linux x64 (.deb)"></a>
</p>

| System | First launch |
| --- | --- |
| macOS 14 or later, Apple silicon | Drag openSkydive to Applications and open it. macOS blocks the first launch because the app is not signed with an Apple Developer ID yet. [Allow it in System Settings](#first-launch-on-macos). |
| Windows x64 | SmartScreen warns because the installer is unsigned. Choose **More info → Run anyway**. If Windows blocks openSkydive and shows no **Run anyway**, see [Smart App Control](docs/install.md#smart-app-control-on-windows). |
| Linux x64 | `sudo apt install ./openSkydive-Linux.deb`. It needs an X11 session and a system whose python3 is 3.11 to 3.14, such as Ubuntu 24.04 or 26.04 or Debian 12 or 13. [More on Linux](docs/linux.md) |

Check a download against the latest release's
[SHA256SUMS](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/SHA256SUMS): save it next to
the installer and run `sha256sum -c --ignore-missing SHA256SUMS` (macOS:
`shasum -a 256 -c --ignore-missing SHA256SUMS`). `--ignore-missing` skips the installers for the other systems,
which you did not download. On Windows, run
`Get-FileHash openSkydive-Windows-setup.exe -Algorithm SHA256` in PowerShell and compare the hash it prints
with the `openSkydive-Windows-setup.exe` line in `SHA256SUMS`. The comparison ignores case:
`Get-FileHash` prints capital letters and `SHA256SUMS` has small letters.

[Update](docs/install.md#updates) · [All releases](https://github.com/ThinkFlowLab/openSkydive/releases) · [Build the installers yourself](docs/building.md)

openSkydive is a small glass overlay at the top of your screen. Press **⌥Space** (Windows: **Alt+Space**, Linux: **Ctrl+Shift+Space**),
say or type a task, and an agent clicks and types through your apps to do it. The pill shows each step as it
happens. **Esc Esc** stops it at any time.

### First launch on macOS

macOS says it could not verify openSkydive because the app is not signed with an Apple Developer ID or notarized by
Apple yet. Before you allow it, check the download against `SHA256SUMS` as described under [Download](#download).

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
    <td valign="top"><img src="assets/install/macos-1-not-opened.png" width="200" alt="The macOS message 'openSkydive Not Opened', with the buttons Move to Trash and Done."></td>
    <td valign="top"><img src="assets/install/macos-2-open-anyway.png" width="370" alt="The Security section of Privacy & Security in System Settings, with an Open Anyway button next to 'openSkydive was blocked to protect your Mac'."></td>
    <td valign="top"><img src="assets/install/macos-3-confirm.png" width="200" alt="The macOS message 'Open openSkydive?', with the buttons Move to Trash, Open Anyway and Done."></td>
  </tr>
</table>

Settings shows **Open Anyway** for about an hour after macOS blocks the app. If the button is missing, open openSkydive
again and return to that page. macOS may ask again after you install a new version.

## openSkydive vs. traditional computer-use agents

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
    <td>Before it pays, sends or deletes, the agent asks and waits for your answer.</td>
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

## Quick start

### Try the panel without a key

1. [Install openSkydive](#download) and open it. Skip permissions with **Not now**. On the model screen,
   choose **Use Demo → Start**. If setup is complete, choose **Settings → Models → Use Demo**.
   This replaces the selected model, so note its name if you want to switch back later.
2. Press **⌥Space** on macOS, **Alt+Space** on Windows or **Ctrl+Shift+Space** on Linux. You can also choose
   **Open openSkydive** from the menu bar or system tray.
3. Type anything and press **Run**. Demo plays four scripted export steps without calling a model or
   clicking in your apps. Run it again and press **Esc twice** to stop it.

### Run your first desktop task

1. **Choose a [model](docs/models.md) first**, in the setup window or in **Settings → Models**. Pick your provider and
   enter the ID of a model you can access. Leave **How tasks run** on **Cloud model** if shown.
2. **Add the provider's key.** If the page says the key is set, leave **API key** blank. Otherwise paste the key
   there. Ollama and LM Studio need no key. Choose **Save** (**Save and continue** during setup).
3. **On macOS**, open **Permissions and key…** from the menu bar after leaving Demo. Enable **Accessibility**
   and **Screen Recording** for **Jiuwen CUA**, the helper that reads and controls apps.
4. **Open Calculator.** Bring up the panel, choose **Act**, type *Clear Calculator, multiply 12 by 7 and
   leave the result on screen* and press **Run**. Check that Calculator shows **84**.

**Dry run** previews the steps without clicking or typing. Cloud models can still receive
[screen content](#what-leaves-your-computer) and charge for requests. [Check your setup](#check-your-setup).

### Run from source

On macOS and Linux, check [what your system needs](docs/install.md#run-from-source) first. On Linux, some of the packages
to install are listed in the checkout.

```bash
git clone https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
scripts/start.sh
```

On Windows, follow [the PowerShell steps](docs/install.md#windows).

## Guides

| I want to | Guide |
| --- | --- |
| Fix a blocked install, update, or run from source | [Install](docs/install.md) |
| Choose a mode, change shortcuts or the look | [Use openSkydive](docs/using.md) |
| Set up a provider, a custom server or a local model | [Models](docs/models.md) |
| Talk to the agent while it works (experimental) | [Cloud voice](docs/live-voice.md) |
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
| Models | Any: OpenRouter, Anthropic, OpenAI, Google, DeepSeek, Ollama, LM Studio or an OpenAI-compatible server | OpenAI's models |
| Source code | Open. You can read it, change it and fork it. | Closed |
| What the model gets | Your task, and the accessibility text and screenshots of the apps the agent works in, or of one app in [Private mode](docs/private-mode.md) | Live video of your screen and audio from your microphone in voice mode |
| Before risky steps | Tries to ask before sending, deleting or paying. Dry run, Guide and *Ask before every click or keystroke* limit it further. | Asks before it sends a message or shares sensitive information |

Details for OpenAI Skydive are from OpenAI's [access guide](https://learn.chatgpt.com/docs/features/skydive),
[Mac guide](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac) and
[announcement](https://openai.com/index/meet-skydive/), as of December 2026.

## Features

- **Built for long tasks.** The agent reads each app's accessibility tree as well as screenshots, and its
  harness is made for long work across several apps ([paper](https://arxiv.org/abs/2611.36988)).
- **Voice or text.** Speak while the bar is open, or type. A finished sentence starts the task. With the opt-in
  [Cloud voice](docs/live-voice.md) (macOS and Windows, experimental), you can talk over a running task to change it.
- **[Four modes](docs/using.md#modes).** Act does the task with the app in front. Background does it without bringing
  the app to the front. Dry run shows each step and clicks nothing, then offers to run it for real. Guide shows you each step to do yourself.
- **Asks before risky steps.** Before sending, deleting or paying, the agent tries to ask and waits for you. It misses
  some. For a hard guarantee, turn on *Ask before every click or keystroke*.
  [How sure is "asks first"?](docs/using.md#how-sure-is-asks-first)
- **Stop and pause.** Esc Esc stops the task. In Act mode, touching the mouse or keyboard pauses it, unless you turn
  that off. While the agent is clicking or typing, a brief touch may not count. If you keep going, it pauses when that
  step ends.
- **[Change course mid-task](docs/using.md#change-course-mid-task).** Type "not 30, make it 20" while it works.
- **[Private mode](docs/private-mode.md).** The agent works in one app you pick. openSkydive checks each step's
  code before it runs. Code written to get past the check could still reach another app.
- **[Any model](docs/models.md).** OpenRouter, Anthropic, OpenAI, Google, DeepSeek, Ollama, LM Studio, or any
  OpenAI-compatible server.
- **[MCP server](docs/mcp.md).** Claude Code, Codex, Cursor and other MCP clients can start tasks that show in the overlay.
- **[Your layout](docs/using.md#appearance).** The bar opens at the top of the screen or under the menu bar icon, and
  Glide the mascot sits in a corner until you turn it off.
- **Local history.** Finished tasks are listed on your computer, with no screenshots. **History** in the panel shows
  each one in full and puts its request back in the box to edit.
- **[Windows direct input](docs/using.md#windows-direct-input-to-controls-preview) (preview).** The agent can click and
  type in supported controls behind other windows.

## Coming soon

- **vLLM-Omni support.** Serve omni-modal models (speech, images and text in one model) with
  [vLLM-Omni](https://github.com/vllm-project/vllm-omni) and point openSkydive at them.
- **Local inference.** A model that runs inside openSkydive, with no key, no network and no separate server.

## How it works

```mermaid
flowchart TB
    U(["You: voice or text"])
    C(["Other agents via MCP"])

    subgraph app ["openSkydive"]
        O["<b>Overlay</b><br/>TypeScript"]
        R["<b>Rust core</b><br/>Tauri 2"]
        B["<b>Python bridge</b>"]
        A["<b>openJiuwen</b><br/>computer-use agent"]
    end

    M[("Model provider")]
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

The agent is openSkydive's own (v2), built on openJiuwen's `DeepAgent` and the native drivers of
[openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use). It reads each app's accessibility tree
and screenshots, then clicks and types through those drivers. You pick the model.
Its harness is described in [Towards Hyper Agents for Long-Horizon Computer Use](https://arxiv.org/abs/2611.36988)
(Yu et al., 2026).

## What leaves your computer

- **Your model provider** gets your task, and the screenshots and accessibility text of the apps the agent works
  in. With Ollama or LM Studio, model calls stay on your computer. With **Streaming** picked in Settings, Google gets these
  instead.
- **Voice** is turned into text on your Mac on macOS. On Windows, the speech recognition may send your audio to
  Microsoft.
- **Cloud voice** is off by default. It sends your speech to the provider you choose: Google, OpenAI,
  OpenRouter (which passes it on to OpenAI) or Alibaba Cloud. Google also gets a task's result and its approval questions, to read them aloud, unless you mute it.
  While you speak and no task runs, your model provider gets your words too, also words meant for somebody else.
  Pictures of your screen go with it only if you turn that on. The GPT-Live preview, which you start from a
  checkout, sends the microphone's sound all the time it is connected.
- **Other agents through MCP** are off by default. They get step titles, questions and results, which can name what
  is on your screen. An agent that drives also gets the screenshots and text its steps return.
  Whatever they get also goes to their own model provider.
- **GitHub** gets one request at launch and once a day, to check for updates. You can turn it off.
- **Your keys** go only to the provider they belong to.

**Text the agent types is kept on your computer in plain text, passwords included.** The computer-use driver writes it to
`.computer-use/logs` in your user folder, in Private mode too. The log also keeps the code of every step, and the titles
and text the agent read from your windows. openSkydive has no setting to turn it off, and the files stay until you
delete them.

[Privacy in detail](docs/privacy.md) has more on each of these, and on the other files openSkydive keeps.

## Check your setup

If every task plays the same export, Demo is on: pick a provider in **Settings → Models**. For anything else, run the
setup check. It names what is missing and how to fix it, and never prints a key. On macOS:

```bash
/Applications/openSkydive.app/Contents/MacOS/openskydive --doctor
```

[Windows, Linux and a checkout, and common problems](docs/setup-check.md)

## Frequently asked questions

### Is openSkydive free?

Yes. The app is open source under Apache-2.0 and needs no account. You pay only the model provider you pick. A
model that runs on your own computer through Ollama or LM Studio costs nothing.

### Does it work on Windows and Linux?

Yes. There are installers for Windows x64, for Linux x64 and for Macs with Apple silicon on macOS 14 or later.
Linux needs an X11 session: on Wayland the agent can read apps, but it can't take screenshots, click or type.
OpenAI Skydive runs only in the ChatGPT desktop app for Mac.

### Do I need a ChatGPT subscription?

No. openSkydive does not use ChatGPT. Use a key from OpenRouter, Anthropic, OpenAI, Google or DeepSeek, or a model on
your own computer with no key. See [Models](docs/models.md).

### Can it run with a local model?

Yes. Pick Ollama or LM Studio in Settings → Models, and model calls stay on your computer. See
[what we tested and the limits](docs/models.md#run-the-agent-on-a-local-model). Voice is separate:
on macOS it stays on your Mac; on Windows the speech recognition may send your audio to Microsoft. Type the task
to keep it local. See
[What leaves your computer](#what-leaves-your-computer).

### Can I try it without a key?

Yes. Pick **Demo** in Settings → Models, or in the Permissions and key window when no key is found. It plays a scripted task: no model runs, nothing is sent over the network, and nothing is clicked. From a checkout, `scripts/start.sh --demo` does the same.

### Will it click something I did not want?

It can make mistakes. The agent tries to ask before sending, deleting or paying, and that check misses some
risky steps. For a hard guarantee, turn on *Ask before every click or keystroke*. Dry run shows each step and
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

openJiuwen computer-use. It reads each app's accessibility tree as well as screenshots, and it is made for
long tasks across several apps. openSkydive adds the overlay, installers for all three systems, an MCP server,
Private mode for one app, and Dry run and Guide modes. See [Acknowledgements](#acknowledgements).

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

- [openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use) (Apache-2.0), the agent and its
  native drivers. Its harness mechanisms are described in Yu et al.,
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
  version = {0.2.1},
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
