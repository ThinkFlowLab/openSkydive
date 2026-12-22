# openSkydive 中文安装与入门

[English](README.md) · **简体中文**

[下载安装包](#下载安装包) · [免密钥体验](#免密钥体验) · [第一次操作电脑](#第一次操作电脑) · [常见问题](#常见问题) · [运行最新源码](#运行最新源码)

**openSkydive 是一个开源桌面助手。** 在任意应用里按快捷键，用文字或语音描述任务。它会读取窗口中的文字、控件和截图，按步骤点击、输入，并在屏幕顶部显示进度。想随时收回控制权，**连续按两次 Esc**。

<p align="center">
  <img src="assets/appearance/panel.png" width="640" alt="openSkydive 面板示例，展示导出 PDF 的任务、执行步骤和结果">
</p>

| 你想做什么 | 可以这样说 | 选择模式 |
| --- | --- | --- |
| 在应用里完成操作 | 在计算器里算 12 乘以 7，把结果留在屏幕上。 | **Act** 允许点击和输入，并把应用切到前台 |
| 操作时不打断你看别的窗口 | 同上 | **Background** 与 Act 相同（同样会先问），但不把应用切到前台，你动鼠标键盘也不会让它暂停；要接管真实鼠标键盘的步骤仍会先问，并且在这一步执行期间，你动鼠标键盘会像 Act 一样让它暂停 |
| 先看操作计划 | 看看这张表，告诉我会怎样导出 PDF。 | **Dry run** 展示步骤，不点击或输入 |
| 跟着提示自己做 | 指给我看，在哪里修改这个应用的快捷键？ | **Guide** 由你动手操作 |

openSkydive 基于 openJiuwen 的 DeepAgent 和 [computer-use](https://github.com/openJiuwen-ai/computer-use) 桌面驱动。你可以连接云端模型或已有的本地模型服务，也可以让 Codex、Claude Code 等工具通过 [MCP](docs/mcp.md) 发起任务。

## 下载安装包

从 [GitHub Releases](https://github.com/ThinkFlowLab/openSkydive/releases/latest) 选择与你的电脑匹配的安装包。普通安装无需克隆仓库。发布版和 `main` 的更新节奏不同，需要尚未发布的改动时可[运行最新源码](#运行最新源码)。

| 平台 | 下载 | 安装方法 |
| --- | --- | --- |
| macOS 14 及以上，Apple 芯片 | [macOS .dmg](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-macOS.dmg) | 打开磁盘映像，将 **openSkydive** 拖入“应用程序”，再从那里启动。 |
| Windows x64 | [Windows .exe](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Windows-setup.exe) | 双击安装程序，按向导完成安装，从开始菜单启动。 |
| Linux x64，Debian / Ubuntu | [Linux .deb](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/openSkydive-Linux.deb) | 在下载目录运行 `sudo apt install ./openSkydive-Linux.deb`。使用 X11 桌面，系统 Python 需为 3.11–3.14。[Linux 说明](docs/linux.md) |

安装前可下载同一版本的 [SHA256SUMS](https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/SHA256SUMS)，按[校验说明](README.md#download)核对文件。如果系统提示开发者身份未验证，请先确认来源可信。macOS 可在“系统设置 → 隐私与安全性”里选择“仍要打开”，Windows 可在 SmartScreen 的“更多信息”里选择“仍要运行”。

### Windows 智能应用控制

智能应用控制（Smart App Control）是 Windows 11 的一项功能，与 SmartScreen 不同。openSkydive 目前还没有代码签名，因此可能被它拦截。它不提供“仍要运行”按钮，也不能只为某一个应用设置例外。

- **不确定时，请保持开启。** 在签名版本发布之前，openSkydive 在这台电脑上可能一直无法运行。
- **关闭后，这台电脑上的所有应用都会失去这项保护。** 设置位于“设置 → Windows 安全中心 → 应用和浏览器控制 → 智能应用控制”。关闭之前，请先按上文用 SHA256SUMS 核对安装包，并阅读[微软的常见问题](https://support.microsoft.com/zh-cn/windows/smart-app-control-frequently-asked-questions-285ea03d-fa88-4d56-882e-6698afdb7003)：重新开启时可能需要重置 Windows。

## 免密钥体验

先用 **Demo** 看一遍任务怎样开始、结束和停止。它播放固定的导出流程，无需 API 密钥或桌面权限，不调用模型，也不会真的导出文件。

1. 首次打开时，权限页可点 **Not now**。到密钥页选 **Use Demo instead → Start**。已完成设置的用户可从 **Settings → Models → Use Demo** 进入。Demo 会替换当前模型，建议先记下原模型名，方便切回。
2. 在 Mac 上按 **⌥ Option + 空格**，在 Windows 或 Linux 上按 **Ctrl + Shift + 空格**。也可以从菜单栏或系统托盘选择 **Open openSkydive**。
3. 输入任意文字，例如“导出一份报告”，点 **Run**。看到四个步骤完成就说明演示流程已跑通。
4. 再运行一次，中途连按两次 **Esc**，观察任务是否停止。

> 如果每次输入不同指令，面板都在演示导出文件，请按下一节切换到实际模型。

## 第一次操作电脑

### 1. 选择模型并保存

如果向导提示输入 OpenRouter 密钥，而你用的是其他服务商，选 **Not now → Start**。打开 **Settings → Models**，将 `demo/scripted` 或默认值改成 `服务商/模型名`，点击 **Save**。如果看到 **Desktop task model**，首次试用可保留 **Your model**。

| 使用方式 | Model 填写示例 | 还需要做什么 |
| --- | --- | --- |
| OpenRouter，默认配置 | `openrouter/anthropic/claude-haiku-5.5` | 使用 OpenRouter 密钥，对应 `OPENROUTER_API_KEY`。 |
| 直接使用 OpenAI | `openai/YOUR_MODEL_ID` | 将 `YOUR_MODEL_ID` 换成账号可用的模型 ID，确认页面显示 `OPENAI_API_KEY`。 |
| 直接使用 DeepSeek | `deepseek/deepseek-chat` | 使用 DeepSeek 密钥，对应 `DEEPSEEK_API_KEY`。 |
| Ollama | `ollama/qwen3-vl` | 启动本地服务并准备好模型，将斜杠后的名称换成本机实际模型名。 |
| LM Studio | `lmstudio/模型ID` | 在 LM Studio 加载模型、启动本地服务器，填入服务显示的模型 ID。 |

看到对应密钥 **is set** 即可继续。若显示 **is not set**，请在 **API key** 输入框粘贴该服务商的密钥，点 **Save key** 保存到系统钥匙串。同名环境变量优先。云端服务可能按用量收费。

桌面任务需要模型能调用工具，理解截图还需要视觉能力。其他选项包括 Anthropic、Google 和自定义兼容接口，详见[模型配置](README.md#models)。

### 2. 在 Mac 上授予必要权限

退出 Demo 并保存模型后，从菜单栏打开 **Permissions and key…**，按向导给 **Jiuwen CUA** 开启“辅助功能”和“屏幕录制”。前者用于读取控件、点击和输入，后者用于读取画面。列表中找不到它时，可把向导里的应用图标拖入对应的权限列表。只用文字时无需开启麦克风。

### 3. 用计算器验证

打开系统计算器，唤出 openSkydive 面板，选择 **Act**，输入下面这句话并点 **Run**。

> 请在计算器里清零，计算 12 × 7，把结果留在计算器屏幕上。

观察计算器窗口。显示 **84**，并且面板显示任务完成，说明这次操作成功。若想先看看它会做什么，选 **Dry run**。预演仍可能读取窗口并调用模型。

### 4. 在执行过程中接管

| 操作 | macOS | Windows / Linux |
| --- | --- | --- |
| 展开或收起面板 | ⌥ + 空格 | Ctrl + Shift + 空格 |
| 暂停或继续 | ⌘ + P | Ctrl + P |
| 切换 Act、Background、Dry run、Guide | ⌘ + 1、2、3、4 | Ctrl + 1、2、3、4 |
| 开关麦克风 | ⌘ + D | Ctrl + D |
| 停止当前任务 | 连按两次 Esc | 连按两次 Esc |

唤出面板和停止任务是全局快捷键，其余快捷键在面板获得焦点时生效。麦克风可用性取决于系统。需要查看屏幕并实时语音问答时，macOS 源码版提供 [GPT-Live 预览](docs/live-voice.md#gpt-live-12-preview)，桌面操作仍由单独配置的任务模型负责。

## 试用全双工语音（实验）

> **实验功能（预览）。** 全双工云端语音（Cloud voice）默认关闭，行为和设置可能会变，以后的版本会把它设为默认。
> 详细说明见 [Cloud voice](docs/live-voice.md)（英文）。

打开云端语音后，可以在智能体工作时直接跟它说话：改任务、排下一个任务、暂停，或回答它的确认，不用碰鼠标。下面是我们在
macOS 上做过的测试，Windows 上步骤相同。

**需要准备**

- **“耳朵”的 key**，也就是听你说话的云端模型。三选一：
  - **Gemini**（我们测试用的）：`GEMINI_API_KEY`。
  - **GPT Realtime**：`OPENAI_API_KEY`。
  - **Qwen**：`DASHSCOPE_API_KEY`、`DASHSCOPE_REGION` 和 `DASHSCOPE_WORKSPACE_ID`。
- **执行任务的模型的 key**：`OPENROUTER_API_KEY`。
- **两个本地语音模型**：下载命令见英文 README 的
  [Cloud voice: the two local speech models](README.md#cloud-voice-the-two-local-speech-models)。
- **麦克风权限**：macOS 第一次打开云端语音时会询问。Windows 要在 设置 → 隐私和安全性 → 麦克风 里打开
  “允许桌面应用访问麦克风”。

**启动**

1. 安装 App，或者从源码运行（见 [运行最新源码](#运行最新源码)）。
   - 从源码运行时，先装一次语音依赖：
     `uv pip install --python bridge/.venv/bin/python -e "bridge[live,local-words]"`。
2. 启动 App 时把耳朵的 key 放进环境变量。
   - macOS 从 Dock 打开的 App 读不到终端里的变量，请这样启动：
     `open -n /Applications/openSkydive.app --env GEMINI_API_KEY="$GEMINI_API_KEY"`。
   - 用别的耳朵时，用同样的方式传它的变量（每个变量一个 `--env`）。
   - 从源码运行时，在 `scripts/start.sh` 之前 export。
   - Windows 把 `GEMINI_API_KEY` 设成用户环境变量后，再打开 openSkydive。
3. 在 **Settings → Models** 里设置执行任务的模型：
   - 填 `openrouter/qwen/qwen4-35b-a3b`（Qwen qwen4-35b-a3b，我们测试用的）或 `openrouter/anthropic/claude-haiku-5.5`；
   - 在 **API key** 里粘贴 OpenRouter 的 key，点 **Save key**，再点 **Save**；
   - **Desktop task model** 保持 **Your model**。
4. 确认 **Settings → Privacy and safety → Approve confirmations by voice** 是打开的（默认打开）。
   说“确认”“可以”同意操作，说“不要”拒绝操作。“好的”“行”等附和语会让确认框保持打开。
   语音无法区分说话人。在多人环境中，建议关掉此选项，改用点击确认。
5. 打开面板（⌥Space，Windows 上是 Ctrl+Shift+Space），选 **Act**（⌘1 / Ctrl+1）。
6. 在 **Cloud voice** 旁边的列表里选耳朵（**Gemini**、**GPT Realtime** 或 **Qwen · voice**）。下面有两个可选的勾选框，默认都不勾：
   - **Show the task's window**（显示任务窗口）：任务进行时，你说的每句话都会附带一张任务窗口的小截图发给耳朵，
     这样你可以问它正在做什么。
   - **Show my screen when no task runs**（没有任务时显示我的屏幕）：没有任务时，每句话附带一张整个屏幕的截图，
     这样你可以问屏幕上的内容。

   截图会发给耳朵的服务商。两个都不勾时，耳朵只听得到你，看不到屏幕；勾不勾都能用 Cloud voice。
7. 点 **Cloud voice**。按提示允许麦克风，等一秒钟让本地模型加载。缺模型或缺 key 时，开关会说明缺什么，并保持关闭。
8. 说一个任务，然后在它工作时跟它说话：改任务、暂停（“停”）、继续（“继续”）或停止（“取消”）。
   每种说法的详细解释见 [Cloud voice](docs/live-voice.md#from-nothing-to-talking-over-a-task)（英文）。

**这个预览版已知的限制**

- 一句话要在说完、安静约半秒后才判断。
- 云端模型偶尔漏掉调用，这时任务保持暂停，再说一遍即可。
- 单独一个很短的字（比如只说“停”）有时识别不出来，任务会保持暂停。
- 旁边有人说话，也会像你说话一样让任务暂停。
- 每滚动一小时最多花费 5 美元。
- 更多见 [Known limits](docs/live-voice.md#known-limits)。

**出问题时**

- 开关会说明缺什么。
- 运行日志在 macOS 的 `~/Library/Application Support/dev.thinkflowlab.openskydive/runs`，Windows 的
  `%APPDATA%\dev.thinkflowlab.openskydive\runs`：每个任务一个文件，不记录你说的话。
- 驱动日志在 `~/.computer-use/logs`（Windows 上是 `%USERPROFILE%\.computer-use\logs`）。

## 数据与操作权限

- **哪些内容会发出去？** 使用云端模型时，任务描述、相关窗口的截图和界面文字可能发送给所选服务商。第一次试用建议打开不含敏感信息的应用。[数据说明](README.md#what-leaves-your-computer)
- **能否只操作一个应用？** 在 **Settings → Privacy and safety → Private mode** 选择已运行的应用。该模式限制操作范围，也不会把任务写入历史记录。共享应用内的信息仍可能发给模型，隔离能力有[明确边界](docs/private-mode.md)。
- **Windows 能否在后台操作？** 在 **Settings → Privacy and safety → Send input directly to controls (Windows)** 开启直接输入预览，默认关闭。目标窗口可以被遮挡，请勿最小化。支持的控件可以接收点击和文字输入，无法定向操作时需要人工接手。开启后禁用全局键鼠和连续点击工具。应用仍可能自行切到前台。确认设置保持不变，若开启 **Pause when I use the mouse or keyboard**，在 Act 模式下操作键鼠时任务仍会暂停。已有 Windows 源码环境需重新运行 `scripts\setup-agent.ps1` 更新驱动。
- **能否先征得同意？** 默认的风险识别可能漏掉敏感操作。希望逐步确认时，打开 **Ask before every click or keystroke**。涉及发送、付款或删除时，请核对目标和内容。

## 常见问题

| 现象 | 先检查这里 |
| --- | --- |
| 每次都播放同一段导出演示 | 在 **Settings → Models** 将 `demo/scripted` 改为实际模型并保存。如果是用 `--demo` 启动的源码版，退出后去掉该参数重新启动。 |
| 已有 OpenAI 密钥，却仍提示填写 OpenRouter 密钥 | 确认模型以 `openai/` 开头并已保存。旧版可退出 **Models** 再进入，确认显示 `OPENAI_API_KEY` 后再填写。两家服务商的密钥不能混用。 |
| 启动后找不到窗口 | 从菜单栏或托盘选择 **Open openSkydive**。Mac 上的 [Raycast](https://manual.raycast.com/settings) 也默认使用 ⌥ + 空格。如果唤出了其他应用，可在 openSkydive 的 **Settings → Shortcuts** 修改快捷键。 |
| Mac 能打开面板，无法读取画面 | 从 **Permissions and key…** 检查 **Jiuwen CUA** 的两项权限。屏幕录制与辅助功能需要分别开启。 |
| 本地模型连接失败 | 核实服务已启动、模型名完全一致。Ollama 和 LM Studio 默认端口分别为 `11434` 和 `1234`。 |
| Linux 能读取信息，却无法点击 | 检查是否使用 Wayland。注销后切换到 X11 会话再试。 |
| 提示 HTTP 413 | 模型接口拒绝了过大的请求。可新建任务继续剩余步骤，或检查网关的请求体上限。[主线截图压缩与重试机制](docs/jiuwen-agent.md#desktop-screenshots-and-http-413) |

<details>
<summary>怎样确认密钥会保存在哪个服务商名下？</summary>

点击 **Save key** 之前，核对 **API key** 输入框下方的变量名。下图使用模拟的密钥状态，`YOUR_MODEL_ID` 需换成实际模型 ID。

| 需要重新进入 Models | 已找到匹配的密钥 |
| --- | --- |
| ![模型已切换到 OpenAI，密钥框下方仍显示 OpenRouter](assets/appearance/models-stale-key.png) | ![模型和密钥框均显示 OpenAI，密钥状态为已设置](assets/appearance/models-openai.png) |
| 模型以 `openai/` 开头，密钥框却仍显示 `OPENROUTER_API_KEY`。请先不要填写。 | 密钥框下方是 `OPENAI_API_KEY`，且显示 **is set**。无需再次填写。 |

</details>

### 检查安装状态

使用安装包默认路径时，可以运行以下命令。它不会发起模型请求，也不会打印密钥值。

| 系统 | 命令 |
| --- | --- |
| macOS 终端 | `/Applications/openSkydive.app/Contents/MacOS/openskydive --doctor` |
| Windows PowerShell | `& "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --doctor \| Out-Host` |
| Linux 终端 | `/usr/bin/openskydive --doctor` |

先处理 `missing` 项。若只有快速本地模型显示 `warn`，可以先用已配置的桌面模型。源码版命令和各项含义见[安装诊断](docs/setup-check.md)。

## 运行最新源码

在 macOS 上先准备 Git、[Node.js](https://nodejs.org/)（建议使用 22.x 系列的 22.12 或更高版本）、[Rust](https://rustup.rs/)、[uv](https://docs.astral.sh/uv/) 和 Xcode Command Line Tools。首次运行会下载依赖并编译桌面驱动。

```bash
git clone https://github.com/ThinkFlowLab/openSkydive.git
cd openSkydive
scripts/start.sh --demo
```

退出演示后，在同一目录运行 `scripts/start.sh`，再按上面的说明设置权限和模型。需要构建独立安装包，或想在其他系统上开发，可查看[打包说明](docs/building.md)和[各平台源码启动步骤](README.md#run-from-source)。

[功能演示](README.md#what-it-can-do) · [MCP 接入](docs/mcp.md) · [贡献指南](CONTRIBUTING.md) · [Apache 2.0 许可证](LICENSE)
