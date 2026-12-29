<p align="center">
  <img src="brand/banner.svg" width="840" alt="openSkydive. 话音刚落，桌面就动。任意模型。比传统电脑操作智能体快 10 倍。">
</p>

# openSkydive：OpenAI Skydive 的开源替代

[English](README.md) · **简体中文**

**openSkydive 是一个免费的桌面智能体，支持 macOS、Windows 和 Linux。** 说出或输入一个任务，智能体就会在你的应用里点击和打字，把它完成。你可以使用任何模型，包括通过 Ollama 或 LM Studio 在自己电脑上运行的模型。Claude Code、Codex、Cursor 和其他 MCP 客户端也可以驱动它。

https://github.com/user-attachments/assets/86c48cc8-d33d-4a9b-8b21-6c6cd51c13e8

<p align="center"><sub>90 秒了解 openSkydive。点击测试是实时速度。四个任务是下面的脚本演示，经过加速。旁白由 AI 生成。</sub></p>

<p align="center">
  <b><a href="#下载">下载</a></b> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#检查安装状态">自检</a> ·
  <a href="#它能做什么">演示</a> ·
  <a href="#性能">性能</a> ·
  <a href="#openskydive-与-openai-skydive-对比">与 OpenAI Skydive 对比</a> ·
  <b><a href="#使用指南">使用指南</a></b> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="https://thinkflowlab.ai/openskydive/">网站</a>
</p>

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml"><img src="https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml/badge.svg" alt="构建安装包"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest"><img src="https://img.shields.io/github/v/release/ThinkFlowLab/openSkydive?label=alpha&color=orange" alt="最新 alpha 发布版"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="许可证：Apache-2.0"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-black?logo=apple" alt="macOS 14 或更高版本">
  <img src="https://img.shields.io/badge/Windows-supported-0078D4?logo=windows" alt="Windows">
  <img src="https://img.shields.io/badge/Linux-X11-FCC624?logo=linux&logoColor=black" alt="Linux，X11 会话">
  <img src="https://img.shields.io/badge/MCP-server-6E56CF" alt="MCP 服务器">
</p>

## 下载

选择适合你电脑的安装包。包里已包含桌面智能体，**无需克隆仓库或安装开发工具**。安装后按[快速开始](#快速开始)完成配置。

<p align="center">
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-macOS.dmg"><img src="brand/download-macos.svg" width="260" alt="下载 openSkydive：macOS 14 或更高版本，Apple 芯片（DMG）"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Windows-setup.exe"><img src="brand/download-windows.svg" width="260" alt="下载 openSkydive：Windows x64（安装程序 .exe）"></a>
  <a href="https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Linux.deb"><img src="brand/download-linux.svg" width="260" alt="下载 openSkydive：Linux x64（.deb）"></a>
</p>

**安装并打开应用。** 可以先[校验安装包](#verify-the-download)。

| 系统 | 安装与启动 |
| --- | --- |
| macOS 14 或更高版本，Apple 芯片 | 打开 DMG，将 **openSkydive** 拖入“应用程序”，再从“应用程序”打开。如果被拦截，点**完成**，再到**系统设置 → 隐私与安全性**点**仍要打开**。下方有截图。 |
| Windows x64（Windows 10 2004，内部版本 19041 或更高，.NET Framework 4.8） | 运行安装程序，从“开始”菜单打开 **openSkydive**。如果已校验的安装包触发 SmartScreen 提醒，选**更多信息 → 仍要运行**。没有此选项时，查看[智能应用控制说明](docs/install.md#smart-app-control-on-windows)。 |
| Linux x64，Debian 或 Ubuntu | 使用 X11 桌面，系统 Python 版本需为 3.11–3.14。运行 `sudo apt install ./openSkydive-Linux.deb`，然后用普通用户运行 `/usr/bin/openskydive`。[Linux 系统要求](docs/linux.md) |

Mac 版尚未经过 Apple 公证，Windows 安装包尚未签名。请保持系统安全保护开启。

**已经安装过？** Apple 芯片 Mac 和 Windows x64 用户在 **Settings → Updates** 点击 **Install and restart** 即可更新。Linux 用户，或从 0.3.1 及更早版本升级时，请[手动更新](#update-by-hand)。没有这个按钮？请看[更新说明](docs/install.md#updates)。

<details>
<summary>macOS 首次启动的截图步骤</summary>

macOS 会提示无法验证 openSkydive，因为这个应用还没有用 Apple Developer ID 签名，也没有经过 Apple 公证。允许它运行之前，请先按下方“校验安装包”的说明，用 `SHA256SUMS` 核对下载的文件。

1. 在“未打开 openSkydive”的提示里点击**完成**。突出显示的按钮**移到废纸篓**会把应用从“应用程序”里移除。
2. 打开**系统设置 → 隐私与安全性**，向下滚动到**安全性**，在提示 openSkydive 已被阻止以保护 Mac 的那一项旁边，点击**仍要打开**。
3. 再次点击**仍要打开**（在某些 macOS 版本上是**打开**）。如果 macOS 要求，请用密码或触控 ID 确认。

<table>
  <tr>
    <th>1. 点击“完成”</th>
    <th>2. 在设置里点击“仍要打开”</th>
    <th>3. 再次点击“仍要打开”</th>
  </tr>
  <tr>
    <td valign="top"><img src="assets/install/macos-1-not-opened.png" width="200" alt="macOS 的英文提示 'openSkydive Not Opened'，带有 Move to Trash 和 Done 两个按钮。"></td>
    <td valign="top"><img src="assets/install/macos-2-open-anyway.png" width="370" alt="英文系统设置中 Privacy & Security 的 Security 部分，'openSkydive was blocked to protect your Mac' 旁边有 Open Anyway 按钮。"></td>
    <td valign="top"><img src="assets/install/macos-3-confirm.png" width="200" alt="macOS 的英文提示 'Open openSkydive?'，带有 Move to Trash、Open Anyway 和 Done 三个按钮。"></td>
  </tr>
</table>

macOS 拦截应用后，设置里的**仍要打开**按钮会显示大约一小时。如果找不到这个按钮，请再次打开 openSkydive，然后回到那个页面。安装新版本后，macOS 可能会再次询问。

</details>

<a id="verify-the-download"></a>
<details>
<summary><b>校验安装包</b></summary>

把 [SHA256SUMS](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/SHA256SUMS) 和安装包放到同一目录。如果要装[指定版本](https://github.com/ThinkFlowLab/openSkydive/releases)，两个文件都从该版本下载。在这个目录打开终端，运行对应命令。

| 系统 | 校验命令 | 通过标准 |
| --- | --- | --- |
| macOS | `shasum -a 256 -c --ignore-missing SHA256SUMS` | 显示 `openSkydive-macOS.dmg: OK` |
| Windows（PowerShell） | `Get-FileHash openSkydive-Windows-setup.exe -Algorithm SHA256` | 与 `SHA256SUMS` 中 `openSkydive-Windows-setup.exe` 那行的哈希值一致，忽略大小写 |
| Linux | `sha256sum -c --ignore-missing SHA256SUMS` | 显示 `openSkydive-Linux.deb: OK` |

如果找不到对应文件或哈希值不一致，请停止安装，重新下载这两个文件。

</details>

<a id="update-by-hand"></a>
<details>
<summary><b>手动更新（Linux，或从 0.3.1 及更早版本升级）</b></summary>

先结束正在运行的任务，从菜单退出 openSkydive。如果旧版是自行编译的，请先备份。再按上方表格安装最新版，覆盖旧版。保留现有设置和密钥。Mac 用户从 0.3.1 或更早版本升级后，需要为 Jiuwen CUA 重新授权。

如果你在 2026 年 12 月 25 日签名版上传前下载过 Mac 版 0.3.2，请重新下载 DMG，覆盖安装，再重新授权。

</details>

<details>
<summary><b>交给 AI 助手安装？复制下面这段话。</b></summary>

```text
请在这台电脑上安装或更新 openSkydive，按这份 README 操作
https://github.com/ThinkFlowLab/openSkydive/blob/main/README.zh-CN.md#下载
先检查系统和处理器架构，从 GitHub 最新发布版下载匹配的安装包和 SHA256SUMS。
打开前校验安装包。如果系统不兼容或校验失败，请停止安装。
保留已有设置、快捷键和凭据。缺少密钥时让我在应用内填写，系统授权由我确认。不要在聊天中索取密钥。
保留语音和 MCP 设置。用安装版运行 --doctor --json，即使 healthy 为 true 也要逐项核对。
报告当前运行的版本、模型、权限和还需完成的步骤。
调用付费 API 或操作真实桌面测试前先征得我的同意。单独说明 Demo 的结果。
```

</details>

[更新](docs/install.md#updates) · [所有发布版](https://github.com/ThinkFlowLab/openSkydive/releases) · [自己构建安装包](docs/building.md)

## 快速开始

1. **选择用什么执行任务。** 向导提供三个选项：云端模型、自己的模型和 [Demo](#不用密钥先试试面板)。
2. **连接模型。** 多数服务商都有一个建议模型。点 **Connect** 会保存配置，并向模型发送一次简短请求。
3. **唤出面板。** Mac 按 **Option + 空格**，Windows 按 **Alt + 空格**，Linux 按 **Ctrl + Shift + 空格**，然后[运行第一个任务](#运行第一个桌面任务)。

| 选择 | 连接 | Mac 上开启两项权限 |
| --- | --- | --- |
| ![向导第一页询问用什么执行任务：云端模型、自己的模型或 Demo](assets/appearance/setup-start.png) | ![连接页：六个服务商选项、ChatGPT 套餐、建议模型、密钥栏和 Connect 按钮](assets/appearance/setup-model.png) | ![权限页列出辅助功能和录屏，并显示各自的状态](assets/appearance/setup-permissions.png) |

如果快捷键无响应或被其他应用占用，从菜单栏或系统托盘选择 **Open openSkydive**，再到 **Settings → Shortcuts** 修改。**连按两次 Esc** 可停止任务。

### 不用密钥，先试试面板

在向导第一页选择 **Demo**，再点 **Open the panel**。输入任意内容，点 **Run**，应看到四步导出演示。演示不会调用模型，也不会操作你的应用。已有可用模型时建议跳过这一步，切换到 Demo 会替换当前模型选择。

### 运行第一个桌面任务

向导会跳过已完成的步骤。Mac 可从菜单栏的 **Permissions and key…** 重新打开向导，Windows 和 Linux 可从托盘的 **Setup and keys…** 打开。

> 请用不含敏感信息的窗口测试。**Dry run** 只预览步骤，不点击或打字。即使在此模式下，云端模型也可能收到[屏幕内容](#哪些内容会离开你的电脑)并产生费用。

1. **选择模型。** 选 **Cloud model** 或 **Your own model**，再选服务商或服务器。要用建议以外的模型，选 **Another model** 并填写模型 ID。模型需支持图像输入和工具调用。

   | 服务商 | 建议模型 | 密钥 |
   | --- | --- | --- |
   | OpenRouter（默认） | `qwen/qwen4-35b-a3b` | [OpenRouter API 密钥](https://openrouter.ai/keys) |
   | OpenAI | `gpt-6.1-terra`，或[其他可用的模型](docs/models.md#openai-models) | [OpenAI API 密钥](https://platform.openai.com/api-keys) |
   | Ollama | `qwen3.5:9b` | 无需密钥 |
   | LM Studio 或其他服务器 | 无。请填写服务器使用的完整模型 ID。 | 仅在服务器要求时填写 |

   [所有服务商和建议模型](docs/models.md)。使用本地模型时，需要你自己运行模型服务，例如 Ollama 或 LM Studio。使用 Ollama 时，先打开 [Ollama](https://ollama.com/download)，运行 `ollama pull qwen3.5:9b`（下载约 7 GB）。内存允许时，将上下文长度设为 64k。Ollama 和 LM Studio 也可以运行在另一台电脑上，修改 **Address** 即可。[本地模型要求](docs/models.md#run-the-agent-on-a-local-model)

2. **连接模型。** 使用云端模型时，在 **API key** 栏填写对应服务商的密钥。若已显示密钥可用，留空即可。点 **Connect**，模型响应后点 **Continue**。
3. **在 Mac 上给 Jiuwen CUA 授权。** 在向导中点 **Open System Settings**，分别在**辅助功能**和**录屏与系统录音**中开启 **Jiuwen CUA**。列表里没有时，把引导中的应用图标拖入列表。两项都开启后，向导会自动进入下一步。[开关已开启但仍在等待？](#检查安装状态)
4. **核实任务结果。** 打开计算器，在面板选 **Act**，输入“把计算器清零，计算 12 乘以 7，把结果留在屏幕上”，点 **Run**。确认计算器窗口实际显示 **84**。执行期间尽量别动鼠标键盘，否则任务可能暂停。如果失败，请[检查安装状态](#检查安装状态)。

连接过的模型都会保留在 **Settings → Models** 中，点 **Use** 即可切换。

<details>
<summary><b>在任务执行期间用语音打断或改令（macOS 和 Windows 预览版）</b></summary>

打开 **Settings → Voice**，选择 **Gemini** 或 **GPT Realtime**。点 **Use this key** 使用已有密钥，或输入对应服务商的密钥并点 **Save key**。如有提示，点 **Download** 下载两个本地语音模型。然后点面板里的麦克风按钮，并允许麦克风访问。

配置好 Gemini 后，打开面板可能会自动开始收音。即使桌面模型在本地，云端语音仍会把语音发给对应的服务商。要保持云端语音关闭，选择 **Dictation**。

任务执行时说“等一下”，确认任务暂停后说“继续”。如果修改的指令未送达，请重说修改内容。[语音配置和已知限制](docs/live-voice.md)

</details>

## 检查安装状态

先在 **Settings → Updates** 核对运行版本是否与下载的版本一致。用登录桌面的普通用户运行对应命令。自检不会调用模型。去掉 `--json` 可查看文字报告。

**macOS 终端**

```bash
/Applications/openSkydive.app/Contents/MacOS/openskydive --doctor --json
```

**Windows PowerShell（默认安装路径）**

```powershell
& "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --doctor --json | Out-Host
```

**Linux 的 X11 桌面终端**

```bash
/usr/bin/openskydive --doctor --json
```

准备运行真实任务时，确认 `healthy` 为 `true`，再检查 `checks` 中的各项状态。有警告时退出码仍可能为 0。

- 三个平台的 `model`、`model_key` 和 `agent_runtime` 都应为 `ok`。从 `model` 项的 `text` 核对服务商和模型。如果看到 `demo/scripted`，当前只会播放演示。
- Mac 的 `accessibility_permission` 和 `screen_recording_permission` 都应为 `ok`。若 `permissions` 显示 `warn`，说明权限尚未验证。
- Linux 的 `desktop_session` 应为 `ok`。如果当前使用 Wayland，请改用 X11 登录。
- `local_model` 提示 `Fast local model: off` 仅表示可选的快速定位模型未启用，不影响普通任务。

出现 `missing` 时，先阅读对应的 `fix` 建议，解决问题后再运行自检。要验证模型连接，可在 `--doctor` 后加 `--ping`，这会发送一次可能收费的请求。确认 `model_reply` 的文字包含 `answered`。实际桌面控制请用[计算器任务](#运行第一个桌面任务)验证。

<details>
<summary><b>Mac 升级后权限开关已开启，自检仍未通过</b></summary>

开关可能仍指向旧版 **Jiuwen CUA**。从菜单栏打开 **Permissions and key…**，在权限页停留约 15 秒，点 **Reset and ask again**，再把引导中的 **Jiuwen CUA** 拖入对应列表并开启。

如果无法拖入，在引导中点**复制应用路径**。若系统设置中仍有旧的 **Jiuwen CUA** 条目，只选中该条目并点 **−** 移除。点 **+**，按 **Shift + Command + G**，粘贴路径，打开选中的应用。辅助功能和录屏需分别检查。若系统提示重新打开应用，按提示操作后再运行自检。驱动路径可能随版本变化。

</details>

| 现象 | 处理方法 |
| --- | --- |
| 任何任务都播放同一段导出演示 | 到 **Settings → Models**，在已连接的模型旁点 **Use**，或连接一个模型并保存。 |
| 应用要求填写另一家服务商的密钥 | 先选对服务商。OpenAI 使用 `OPENAI_API_KEY`，OpenRouter 使用 `OPENROUTER_API_KEY`。环境变量的优先级高于已保存的密钥。 |
| 连不上本地模型 | 启动本地服务，核对地址和模型 ID。Ollama 默认端口为 `11434`，LM Studio 为 `1234`。 |

[更多排查方法](docs/setup-check.md) · [其他模型](docs/models.md)

## 性能

2026 年 12 月 28 至 29 日的测试使用 OpenRouter 提供的 Qwen4 35B A3B。各项测试的任务不同。

| 基准测试 | 实测结果 | 测试范围 |
| --- | --- | --- |
| [桌面任务](docs/benchmarks.md#macos-desktop-tasks) | 35/36 和 39/40 | 两组 macOS 任务，测试程序自动确认操作 |
| [SkyBench](docs/benchmarks.md#skybench) | Linux 3/3，macOS 2/3，Windows 未评分 | 每个平台填写三份求职申请 |
| [Realtime-Bench 2.0](docs/benchmarks.md#realtime-bench) | 1/15 | 一轮 macOS 试测，网页任务 1/10，游戏 0/5 |
| [OSWorld 2.0](#更长的工作流程脚本演示) | 无分数 | 脚本演示 |

### openSkydive 与传统电脑操作智能体对比

传统的电脑操作智能体每点击一次或按一次键，都要调用一次模型：截图、询问模型、操作，然后重复。openSkydive 的智能体可以在一次模型调用里完成好几步。装上[本地模型](docs/models.md#the-agent-and-the-local-model-opt-in)后，它能自己点击移动的目标。下面的左侧是 openSkydive 的经典智能体（[v1](docs/jiuwen-agent.md#the-classic-agent-v1)），它按传统方式工作。右侧是 openSkydive 的智能体。两者都通过 OpenRouter 使用 Claude Haiku 5.5。

<p align="center"><img src="assets/demo/vs-click-test.gif" width="100%" alt="Linux 上的并排对比：一分钟内，传统智能体点击移动的蓝色方块 10 次，openSkydive 点击 218 次。"></p>

<p align="center"><sub>蓝色方块每次移动后都点击它。一分钟内：传统智能体 10 次，openSkydive 218 次。加速 3.5 倍。在 Linux 上重复测试：11 到 13 次，对 199 到 221 次。</sub></p>

<p align="center"><img src="assets/demo/vs-inbox.gif" width="100%" alt="macOS 上的并排对比：两个智能体都在归档一个有 40 张工单的收件箱里的未读工单；openSkydive 先完成。"></p>

<p align="center"><sub>归档一个有 40 张工单的收件箱里的所有未读工单。openSkydive：57 秒，11 次模型调用。传统智能体：98 秒，18 次模型调用。各运行一次，经过加速。重复测试时差距会变化，在 macOS 上差距会消失：见基准测试。</sub></p>

更多测试结果和测试方法见[基准测试](docs/benchmarks.md#results-at-a-glance)。

## 它能做什么

这些是真实智能体的录像，通过 OpenRouter 使用 Claude Haiku 5.5。部分片段经过加速，关键时刻有停顿和放大。在一些录像里，智能体的提问由录制脚本代替人来回答。

<table>
  <tr>
    <th width="50%">说出你想做的事</th>
    <th width="50%">付款前先问你</th>
  </tr>
  <tr>
    <td><img src="assets/demo/real-hotkey-form.gif" width="100%" alt="Option+Space 打开面板条，输入任务，智能体填写表单时屏幕边缘变蓝，提交前先询问。"></td>
    <td><img src="assets/demo/real-ask-first.gif" width="100%" alt="智能体填写一笔供应商付款，在按下 Pay now 之前询问是否支付发票 INV-2041。"></td>
  </tr>
  <tr>
    <td>按 ⌥Space，输入任务。智能体工作时屏幕边缘是蓝色，等你时是琥珀色。</td>
    <td>在安全模式（Safe mode）下，付款、发送或删除之前，智能体会先问你，并等你回答。</td>
  </tr>
  <tr>
    <th>动一下鼠标就暂停</th>
    <th>由 Claude Code 通过 MCP 驱动</th>
  </tr>
  <tr>
    <td><img src="assets/demo/real-pause-stop.gif" width="100%" alt="用户移动鼠标，智能体暂停，按要求继续，Esc Esc 让它停止。"></td>
    <td><img src="assets/demo/real-mcp.gif" width="100%" alt="Claude Code 通过 openSkydive 的 MCP 工具填写表单，Esc Esc 停止它的第二个任务。"></td>
  </tr>
  <tr>
    <td>移动鼠标或按一个键，智能体就会暂停。准备好后再继续。Esc Esc 停止它。</td>
    <td>Claude Code 通过 openSkydive 的 MCP 工具发起任务。Esc Esc 也能停止这些任务。</td>
  </tr>
</table>

<p align="center"><img src="assets/demo/real-everyday.gif" width="100%" alt="Linux 上的五个日常任务：归档未读邮件，用计算器算 12 乘以 7，填写并提交表单，在报告准备好后下载，在白板上绘制和拖动。"></p>

<p align="center"><sub>不只是点方块：收件箱、计算器、表单、报告下载和白板，在 Linux 上运行。经过加速。</sub></p>

### 更长的工作流程（脚本演示）

每个片段都截取自 [OSWorld 2.0](https://osworld-v2.xlang.ai/) 的一个长流程，OSWorld 2.0 是一个电脑操作任务的基准测试。这些是脚本演示，步骤由 `scripts/demo-grid/` 里的脚本播放。为了看得清楚，胶囊条画得比应用里的大。

<table>
  <tr>
    <th width="50%">根据收据提交报销</th>
    <th width="50%">让采购表与聊天保持同步</th>
  </tr>
  <tr>
    <td><img src="assets/demo/expense-claim.gif" width="100%" alt="智能体在 Thunderbird 里找到订单邮件，填写 ExpenseFlow 报销单，并在提交前询问。"></td>
    <td><img src="assets/demo/purchase-sheet.gif" width="100%" alt="智能体把团队聊天里已批准的采购申请抄到 LibreOffice Calc，并加上工作期间新到的一条批准。"></td>
  </tr>
  <tr>
    <td>在 Thunderbird 里找到订单，填写报销单。提交前会先问你。<br><sub>改编自 OSWorld 2.0 的 ExpenseFlow 流程</sub></td>
    <td>智能体工作时，Sarah 批准了两台显示器。智能体在完成前加上了她的那一行。<br><sub>改编自 OSWorld 2.0 的 Task035</sub></td>
  </tr>
  <tr>
    <th>根据图纸为支架建模</th>
    <th>两处信息不一致时先问你</th>
  </tr>
  <tr>
    <td><img src="assets/demo/cad-bracket.gif" width="100%" alt="智能体读取支架图纸，在 FreeCAD 里逐个特征建出零件，并导出 STEP 文件。"></td>
    <td><img src="assets/demo/ask-first.gif" width="100%" alt="智能体发现发票和报价单的总额不同，屏幕边缘变成琥珀色，并在采用发票总额之前询问。"></td>
  </tr>
  <tr>
    <td>从图纸上读取尺寸，在 FreeCAD 里建出零件，并导出 STEP 文件。<br><sub>改编自 OSWorld 2.0 的 FreeCAD 支架任务</sub></td>
    <td>发票和报价单的总额不同。屏幕边缘变成琥珀色，智能体等你回答。<br><sub>灵感来自 OSWorld 2.0 的主动交互类别</sub></td>
  </tr>
</table>

## 从源码运行

要修改代码时，可从源码运行。先安装 Git、[uv](https://docs.astral.sh/uv/)、[Rust](https://rustup.rs) 和 [Node.js](https://nodejs.org) 22.x（至少 22.12）。Mac 如果缺少命令行工具，先运行 `xcode-select --install`。

运行 `git clone https://github.com/ThinkFlowLab/openSkydive` 下载源码，然后运行 `cd openSkydive`。

- **macOS** 运行 `scripts/start.sh`。
- **Debian 或 Ubuntu（X11）** 先运行 `sudo apt install $(cat scripts/linux-packages.txt)`，再运行 `scripts/start.sh`。
- **Windows x64** 还需安装 Visual Studio C++ 生成工具和 .NET Framework 4.8。要直接运行源码版，请在仓库根目录打开 PowerShell，逐条执行以下命令。等第一条命令输出 `Done.` 后再继续。

  ```powershell
  .\scripts\setup-agent.ps1
  npm ci
  npx tauri dev
  ```

  如果欢迎窗口提示 **Agent runtime: not found**，并显示路径 `bridge\runtime\python.exe`，请重新运行 `.\scripts\setup-agent.ps1`，成功后点击 **Try again**。这个脚本会创建 `bridge\.venv` 并编译 Windows 驱动。驱动更新后也要重新运行该脚本。

  如需构建安装包并为当前用户安装，请运行 `.\scripts\build-exe.ps1 -Install`。[Windows 构建说明](docs/install.md#windows)

首次启动时，按[快速开始](#快速开始)配置。

在 macOS、Linux 或 Windows 上，配置好智能体后，可在仓库根目录运行以下命令检查源码版。Windows 用户请先停止 `npx tauri dev`，以便 Cargo 在需要时重新构建可执行文件。

```sh
cargo run --manifest-path src-tauri/Cargo.toml --quiet -- --doctor --json
```

该命令检查本地运行环境，不会调用模型。安装版请参阅[检查安装状态](#检查安装状态)。

## 使用指南

| 我想 | 指南 |
| --- | --- |
| 解决安装被拦截、更新，或从源码运行 | [安装](docs/install.md) |
| 选择模式，修改快捷键或外观 | [使用 openSkydive](docs/using.md) |
| 设置服务商、自定义服务器或本地模型 | [模型](docs/models.md) |
| 在智能体工作时跟它说话（实验功能） | [云端语音](docs/live-voice.md) |
| 了解智能体怎样工作，以及我们的测试结果 | [智能体架构](docs/architecture.md) |
| 只让智能体操作一个应用 | [Private mode](docs/private-mode.md) |
| 了解发送了什么、发给谁，以及保存了什么 | [隐私](docs/privacy.md) |
| 连接 Claude Code、Codex 或 Cursor | [MCP](docs/mcp.md) |
| 找出不能正常工作的原因 | [检查安装状态](docs/setup-check.md) |

[所有指南](docs/README.md)，包括 Linux、基准测试和智能体。这些指南目前是英文的。

## openSkydive 与 OpenAI Skydive 对比

两者都能让你用语音或文字控制桌面。使用 openSkydive 时，系统、模型和智能体的操作范围都由你选择。

| | openSkydive | OpenAI Skydive |
| --- | --- | --- |
| 系统 | macOS 14 或更高版本、Windows x64 和 Linux x64（X11） | Mac 版 ChatGPT 桌面应用，需要 macOS 26 或更高版本 |
| 使用条件 | 按 [Apache-2.0](LICENSE) 许可免费使用，不需要账号。你向模型服务商付费；在自己电脑上运行的模型不花钱。 | ChatGPT Pro（欧洲经济区、英国和瑞士除外），或 Business Premium 席位。ChatGPT Plus 不包含。 |
| 模型 | 任意：OpenRouter、Anthropic、OpenAI、ChatGPT 套餐、Google、DeepSeek、Ollama、LM Studio 或兼容 OpenAI 接口的服务器 | OpenAI 的模型 |
| 源代码 | 开放。你可以阅读、修改和复刻。 | 不开放 |
| 模型得到什么 | 你的任务，以及智能体所操作应用的无障碍文本和截图；在 [Private mode](docs/private-mode.md) 下只有一个应用的。打开云端语音时，语音服务商会收到你说的话。 | 语音模式下的实时屏幕视频和麦克风声音 |
| 有风险的步骤之前 | 默认的普通模式会直接运行命令，只在永久删除、付款时你没说清金额和收款人、输入密码，或在 Windows 上用你的键盘按快捷键时，才尽量先问你。在安全模式（Safe mode）下，发送、删除、付款或运行并非无害的命令前，也会尽量先问你。Dry run、Guide 和 *Ask before every click or keystroke* 可以进一步限制它。 | 在发送消息或分享敏感信息前会先问你 |

OpenAI Skydive 的信息来自 OpenAI 的[使用条件说明](https://learn.chatgpt.com/docs/features/skydive)、[Mac 指南](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac)和[发布公告](https://openai.com/index/meet-skydive/)，截至 2026 年 12 月。

## 功能

- **为长任务设计。** 智能体除了看截图，还会读取每个应用的无障碍树。它的运行框架是为跨多个应用的长时间工作设计的（[论文](https://arxiv.org/abs/2611.36988)）。
- **语音或文字。** 面板条打开时直接说话，或者打字。说完一句话，任务就开始。打开[云端语音](docs/live-voice.md)（macOS 和 Windows，实验功能）后，可以在任务运行时说话来修改它。
- **[两种智能体架构](#两种智能体架构)。** 你说的话转成文字，交给你选择的大脑模型；或者由一个 Gemini Live 会话直接听你说话并操作（**Streaming**，实验功能）。
- **[四种模式](docs/using.md#modes)。** Act 会把所操作的应用切到前台来完成任务。Background 完成任务时不把应用切到前台。Dry run 显示每一步，不点击任何东西，完成后可以选择真正执行。Guide 显示每一步，由你自己操作。
- **普通模式和安全模式。** 默认是[普通模式（Normal mode）](docs/using.md#normal-and-safe-mode)，按你说的直接做，不再确认，也会直接在终端运行命令；只在永久删除、付款时你没说清金额和收款人、输入密码，或在 Windows 上用你的键盘按快捷键时，才尽量先问你。在安全模式（Safe mode）下，发送、删除、付款或运行命令前，智能体也会尽量先问你，并等你回答。两种模式都可能漏掉一些。如果需要严格保证，请打开 *Ask before every click or keystroke*。[“先问你”有多可靠？](docs/using.md#how-sure-is-asks-first)
- **停止和暂停。** Esc Esc 停止任务。在 Act 模式下，动鼠标或键盘会让它暂停，除非你关掉了这个设置。智能体正在点击或打字时，短暂碰一下可能不算：持续移动鼠标约半秒，它会立刻暂停。在 Linux（X11）上，按键、点击或滚动滚轮也会让它立刻暂停。其他情况（Windows 和 macOS 上的按键、点击和滚轮，正在拖动的步骤，以及 Wayland）会在这一步结束时暂停（前提是你还在继续操作）。
- **[中途改变任务](docs/using.md#change-course-mid-task)。** 在它工作时输入“不是 30，改成 20”。
- **[Private mode](docs/private-mode.md)。** 智能体只在你选择的一个应用里工作。openSkydive 会在每一步运行前检查它的代码。故意绕过检查的代码仍可能接触到其他应用。
- **[任意模型](docs/models.md)。** OpenRouter、Anthropic、OpenAI、[ChatGPT 套餐](docs/chatgpt-plan.md)、Google、DeepSeek、Ollama、LM Studio，或任何兼容 OpenAI 接口的服务器。
- **[MCP 服务器](docs/mcp.md)。** Claude Code、Codex、Cursor 和其他 MCP 客户端可以发起任务，任务会显示在浮层里。
- **[界面布局](docs/using.md#appearance)。** 操作条在屏幕顶部打开，可以拖到任意位置；吉祥物 Glide 默认待在角落里，可以关闭。
- **本地历史记录。** 完成的任务列在你的电脑上，不含截图。面板里的 **History** 显示每个任务的完整内容，也可以把它的请求放回输入框里修改。
- **[Windows 直接输入](docs/using.md#windows-direct-input-to-controls-preview)（预览）。** 智能体可以在被其他窗口挡住的受支持控件里点击和打字。

## 工作原理

```mermaid
flowchart TB
    U(["你：语音或文字"])
    C(["通过 MCP 连接的其他智能体"])

    subgraph app ["openSkydive"]
        O["<b>浮层</b><br/>TypeScript"]
        R["<b>Rust 核心</b><br/>Tauri 2"]
        B["<b>Python 桥接程序</b>"]
        A["<b>智能体</b><br/>基于 openJiuwen"]
    end

    M[("模型，<br/>云端或本地")]
    P[["你的应用"]]

    U --> O
    C -->|"127.0.0.1 套接字"| R
    O <-->|"命令和事件"| R
    R <-->|"双向，每条一行 JSON"| B
    B --> A
    A <--> M
    A -->|"点击和按键"| P
    P -.->|"无障碍树、<br/>截图"| A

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

浮层发送命令（`start`、`stop`、`pause`、`answer`），并绘制返回的事件（`step`、`confirm`、`done`、`failed`）。Rust 核心启动桥接程序，注册全局快捷键，并从钥匙串读取密钥。TypeScript、Rust 和 Python 的测试都检查同一份协议 `protocol/fixtures.jsonl`。

智能体是 openSkydive 自己的，基于 openJiuwen 的 `DeepAgent` 和 [openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use) 的原生驱动。它读取每个应用的无障碍树和截图，然后通过这些驱动点击和打字。运行框架见论文 [Towards Hyper Agents for Long-Horizon Computer Use](https://arxiv.org/abs/2611.36988)（Yu 等，2026）。

### 两种智能体架构

智能体可以用两种方式接收你的请求。在 **Settings → Models → How tasks run** 里选择。

```mermaid
flowchart TB
    subgraph cascaded ["级联流式（默认）"]
        direction LR
        U1(["你"]) -->|"语音"| V1["语音模型<br/>或听写"]
        V1 -->|"文字"| M1["大脑模型<br/>云端或本地"]
        M1 -->|"操作"| H1["先检查，再<br/>点击和按键"]
        H1 -.->|"窗口文字，<br/>需要时附截图"| M1
    end

    subgraph endtoend ["端到端流式（实验功能）"]
        direction LR
        U2(["你"]) -->|"语音"| L2["一个实时模型<br/>Gemini Live"]
        L2 -->|"操作"| H2["先检查，再<br/>点击和按键"]
        H2 -.->|"窗口文字<br/>和截图"| L2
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

| | 级联流式（cascaded streaming） | 端到端流式（end-to-end streaming） |
| --- | --- | --- |
| 设置里的名称 | **Cloud model** 或 **Your model** | **Streaming** |
| 由哪个模型操作 | 你选择的模型，在云端或你的电脑上 | 只有 Gemini Live |
| Private mode | 可用，用听写或打字 | 不可用 |
| Linux | 打字输入的任务，[部分系统](docs/linux.md)也支持听写 | 不可用 |
| 邮件任务，3 次运行的中位数 | 4.8 秒 | 3.1 秒 |
| 计算器求和，正确的运行 | 7.0、7.1 和 14.6 秒 | 10.0 和 13.7 秒，另一次出错 |
| 正确完成的语音任务 | 21 次中 17 次 | 21 次中 17 次 |
| 出错却说“已完成”的运行 | 4 次出错中 1 次 | 4 次出错中 3 次 |

这些是 2026 年 12 月 22 日在一台 Mac 上的测试结果，我们预计实际应用会更慢。测试时任务在一句话说完之前就会开始（early start），应用现在已经没有这个功能。端到端流式在应用里每次操作后会等待 0.5 秒，现在每次发送截图后还会再等待至少 1.2 秒，测试时没有这两段等待，所以端到端流式现在不一定更快。[智能体架构](docs/architecture.md)（英文）说明了两种设计、它们的局限，以及一个完全在 Mac 上运行的实验。

## 哪些内容会离开你的电脑

- **你的模型服务商**会收到你的任务，以及智能体所操作应用的截图和无障碍文本。不用 [Private mode](docs/private-mode.md) 时，还会收到正在运行的应用的名字；找不到应用时，也会收到已安装应用的名字。在 Windows 上（同样不含 Private mode），每次执行可能打开文件或应用的动作后，还会收到最多三个新出现窗口的其他应用的名字，以及每个应用最多两个窗口标题。使用 Ollama 或 LM Studio 时，模型调用留在你的电脑上，除非你填写了另一台电脑的地址。如果在设置里选了 **Streaming**，这些内容会改为发送给 Google；选了 **Qwen Omni (realtime)**，则改为发送给阿里云。窗口内容很长时，文字会分段发送给它们，后面的部分在模型需要时才发送。
- **听写**（Dictation）在 macOS 上由你的 Mac 把语音转成文字。在 Windows 上，语音识别可能会把你的声音发送给 Microsoft。
- **云端语音**：给应用提供 Gemini 密钥并下载语音模型后，打开面板条时 Gemini 就会开始听，除非 **Settings → Voice** 里选中了 **Dictation**（旧版本保存的设置可能已选中它）。没有这些条件时，或使用其他服务商时，它默认关闭，由你打开。你没有关掉的云端语音，会在下次打开面板条时重新开始。它会把你说的话发送给你选择的服务商：Google、OpenAI、OpenRouter（它会转发给 OpenAI）或阿里云。使用需要你自行配置的 **Local ASR + Chat** 时，语音在你的电脑上转成文字，发送给你选择的聊天服务器的是文字，不是声音。除非你静音，任务结果和需要你确认的问题也会发送给 Google，用来朗读。只有你打开相应选项时，屏幕图片才会一起发送。GPT-Live 预览需要从源码启动，它在连接期间会一直发送麦克风的声音。
- [天气预报](docs/privacy.md#optional-weather-forecasts)默认关闭。开启后，应用会在 Act 模式下将你查询的城市的大致经纬度发送给挪威气象局（MET Norway）。
- **其他智能体通过 MCP 连接**的功能默认关闭。它们会得到步骤标题、问题和结果，其中可能提到你屏幕上的内容。自己驱动操作的智能体还会得到它的步骤返回的截图和文字。它们得到的内容也会发送给它们自己的模型服务商。
- **GitHub** 会在应用启动时和之后每天收到一次请求，用来检查更新；你点击 **Check now** 时也会收到一次。每天的检查可以关掉。只有在你点击 **Install and restart** 或 **Download** 时才会下载新版本。
- **你的密钥**只会发送给它所属的服务商，或你设置的网关（[models](docs/models.md)）。

**智能体输入的文字会以明文保存在你的电脑上，包括密码。** computer-use 驱动会把它写到你的用户文件夹下的 `.computer-use/logs`，在 Private mode 下也一样。这份日志还保存每一步的代码，以及智能体从你的窗口读到的标题和文字。openSkydive 没有关闭它的设置，这些文件会一直保留，直到你删除它们。

[隐私详情](docs/privacy.md)对以上各项和 openSkydive 保存的其他文件有更多说明。

## 常见问题

### openSkydive 免费吗？

免费。这个应用以 Apache-2.0 许可开源，不需要账号。你只需要向自己选择的模型服务商付费。通过 Ollama 或 LM Studio 在自己电脑上运行的模型不花钱。

### 能在 Windows 和 Linux 上用吗？

可以。Windows x64、Linux x64，以及运行 macOS 14 或更高版本的 Apple 芯片 Mac 都有安装包。Linux 需要 X11 会话：在 Wayland 上，智能体可以读取应用，但不能截图、点击或打字。OpenAI Skydive 只能在 Mac 版 ChatGPT 桌面应用里运行。

### 需要订阅 ChatGPT 吗？

不需要。你可以使用 OpenRouter、Anthropic、OpenAI、Google 或 DeepSeek 的密钥，或者不用密钥，使用自己电脑上的模型。见[模型](docs/models.md)。如果你有 ChatGPT 套餐，也可以[登录后用它运行任务](docs/chatgpt-plan.md)，不需要密钥。

### 能用本地模型吗？

可以，但模型服务需要你自己运行。先安装 Ollama 或 LM Studio，在里面下载模型，并让服务保持运行；它可以在这台电脑上，也可以在你的另一台电脑上。然后在 Settings → Models 里选择它。模型调用会留在你的电脑上，除非你填写了另一台电脑的地址。见[我们测试过什么，以及有哪些限制](docs/models.md#run-the-agent-on-a-local-model)。模型设置不影响语音。使用 **Dictation**（听写）时，在 macOS 上语音留在你的 Mac 上；在 Windows 上，语音识别可能会把你的声音发送给 Microsoft。云端语音会把你的声音发送给语音服务商，使用本地模型时也一样；**Local ASR + Chat** 只把文字发送给你配置的聊天服务器。想留在本地，请打字输入任务。见[哪些内容会离开你的电脑](#哪些内容会离开你的电脑)。

**本机点击助手**（快速本地模型）是另一个可选模型，不需要服务器。它帮智能体在屏幕上找到目标，例如“蓝色按钮”，还可以连续点击。openSkydive 在这台电脑上直接加载它。模型文件需要你自己下载；在 Windows 和 Linux 上还要安装 PyTorch，并且默认需要 NVIDIA 显卡。在 Linux 上，连续点击还需要 RapidOCR。它目前主要加快连续点击，任务仍由你在 Settings → Models 里选择的模型执行。[设置本机点击助手](docs/local-model.md#with-the-installed-app)（英文）

### 没有密钥能试用吗？

可以。在 Settings → Models 里选择 **Demo**，或者在设置向导里选择。它会播放一个写好的任务：不运行模型，不通过网络发送任何内容，也不点击任何东西。在源码版里，`scripts/start.sh --demo` 的效果相同。

### 它会点到我不想点的东西吗？

它可能会出错。默认的普通模式按你说的直接做，不再确认，也会直接运行命令。在安全模式下（在设置的 Privacy and safety 里选），智能体在发送、删除或付款前会尽量先问你，但这项检查会漏掉一些有风险的步骤。如果需要严格保证，请打开 *Ask before every click or keystroke*。Dry run 显示每一步，不点击任何东西；**Esc Esc** 随时可以停止任务。见[“先问你”有多可靠？](docs/using.md#how-sure-is-asks-first)

### 它用什么语言回答？

默认由模型根据你说的和输入的内容判断。判断错时（比如英文请求得到中文步骤，或云端语音把“继续”写成繁体“繼續”），在 **Settings → Appearance → My language** 里选你的语言：任务模型会用它写步骤和回答，云端语音（GPT Realtime、OpenRouter、Gemini）和麦克风识别也按它来听。Qwen 和 GPT-Live 不会收到语言提示，仍由它们自己判断。只有语言的名字会随请求或语音发给你已经在用的服务商。见 [My language](docs/using.md#my-language)。

### Claude Code、Codex 或 Cursor 能用它吗？

可以。openSkydive 是一个 MCP 服务器。其他智能体可以自己驱动每次点击，也可以把整个任务交给 openSkydive 的智能体。每一步都显示在浮层里，有风险的步骤会等你选择 Allow 或 Skip。见[在其他智能体里使用](docs/mcp.md)。

### openSkydive 用的是什么智能体？

openSkydive 自己的智能体，基于 openJiuwen 的 `DeepAgent` 和 openJiuwen computer-use 的原生驱动。它除了看截图，还会读取每个应用的无障碍树，是为跨多个应用的长任务设计的。openSkydive 增加了浮层、三个系统的安装包、MCP 服务器、只操作一个应用的 Private mode，以及 Dry run 和 Guide 模式。见[工作原理](#工作原理)和[致谢](#致谢)。

### openSkydive 与 OpenAI 有关联吗？

没有。openSkydive 是 [ThinkFlow Lab](https://thinkflowlab.ai/) 的独立项目。

## 参与贡献

欢迎提交 pull request，也欢迎告诉我们在你的系统上的测试结果。[CONTRIBUTING.md](CONTRIBUTING.md) 介绍了环境设置、检查、代码位置，以及怎样添加语言或模型服务商。可以从带 [`good first issue`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22good+first+issue%22) 标签的 issue 开始，或者在 [Discussions](https://github.com/ThinkFlowLab/openSkydive/discussions) 里提问。

```bash
scripts/start.sh --demo  # 设置源码环境并运行脚本智能体：不需要密钥，不点击任何东西
scripts/test.sh          # 全部测试：TypeScript、Rust 和 Python
```

## 致谢

- [openJiuwen computer-use](https://github.com/openJiuwen-ai/computer-use)（Apache-2.0），提供原生驱动和经典智能体；以及 openJiuwen 的 `DeepAgent`，openSkydive 的智能体以它为基础。运行框架的机制见 Yu 等人的论文，[arXiv:2611.36988](https://arxiv.org/abs/2611.36988)。
- [Tauri](https://tauri.app)，桌面应用的外壳。
- [GUI-Actor](https://github.com/microsoft/GUI-Actor)（MIT，Copyright (c) 2025 Microsoft），`locate` 的本地模型代码改编了它的指针头（`bridge/openskydive_bridge/gui_actor*.py`）；以及这段代码运行的 [GUI-Actor-2B-Qwen2-VL](https://huggingface.co/microsoft/GUI-Actor-2B-Qwen2-VL) 权重（MIT；基于 [Qwen2-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct)，Apache-2.0），权重不随应用提供。

## 引用

如果你在研究中使用 openSkydive，请引用它。GitHub 的 **Cite this repository** 按钮会根据 [CITATION.cff](CITATION.cff) 生成引用。

```bibtex
@software{yuan2026openskydive,
  author  = {Yuan, Kai and Wang, Hongxing and Chang, Zherui and
             Tsvirka, Zakhar and Singh, Shashank and Sirata, Aleh},
  title   = {{openSkydive}: An Open-Source Desktop Overlay for Computer-Use Agents},
  year    = {2026},
  version = {0.3.4},
  url     = {https://github.com/ThinkFlowLab/openSkydive}
}
```

如果你使用了智能体，也请引用 openJiuwen 的论文：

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

## 许可证

Apache-2.0。见 [LICENSE](LICENSE)。

openSkydive 是独立项目，与 OpenAI 没有关联。
