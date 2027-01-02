[← openSkydive](../README.md) · [All guides](README.md)

# Use openSkydive from other agents (MCP)

```mermaid
flowchart TB
  caller(["Claude Code, Codex or Cursor"]) -->|"MCP over stdio"| mcp["<b>openSkydive --mcp</b>"]
  mcp -->|"socket on 127.0.0.1, with token"| app["<b>openSkydive app</b><br/>overlay, Allow or Skip"]
  app -->|"Drive: the caller's act code"| apps[["Your apps"]]
  app -->|"Hand off: openSkydive's agent, your key"| apps

  classDef person fill:#dbeafe,stroke:#2563eb,stroke-width:2px,color:#1e3a8a
  classDef core fill:#ede9fe,stroke:#7c3aed,stroke-width:2px,color:#3b0764
  classDef outside fill:#f3f4f6,stroke:#6b7280,stroke-width:2px,color:#111827
  class caller person
  class mcp,app core
  class apps outside
```

Turn on Settings → Privacy and safety → *Let other agents use openSkydive (MCP)*. The MCP server is the app
itself, started with `--mcp`. It talks to the running app through a socket on 127.0.0.1 that only clients
with its token can use. The command depends on how you installed openSkydive:

| Installed from | Command |
| --- | --- |
| macOS disk image | `/Applications/openSkydive.app/Contents/MacOS/openskydive --mcp` |
| Windows setup `.exe` | `%LOCALAPPDATA%\openSkydive\openskydive.exe --mcp` |
| Linux `.deb` | `/usr/bin/openskydive --mcp` |
| Linux archive | `<folder>/openSkydive/bin/openskydive --mcp` |
| A checkout (`scripts/start.sh`) | `bridge/.venv/bin/openskydive-mcp`, on Windows `bridge\.venv\Scripts\openskydive-mcp.exe` |

Or run the installed app with `--mcp --print-config`: it prints the Claude Code, Codex and Cursor entries
below with the binary's full path filled in, then exits without starting the server.

On Windows the release build has no console window of its own, so in PowerShell use the `| Out-Host` pipe,
which makes PowerShell wait for the command and print what it says (not tried on Windows):

```powershell
& "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --mcp --print-config | Out-Host
```

For Claude Code on macOS:

```bash
claude mcp add openskydive -- /Applications/openSkydive.app/Contents/MacOS/openskydive --mcp
```

In PowerShell on Windows:

```powershell
claude mcp add openskydive -- "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --mcp
```

On Linux, put the `.deb` command after `--`. In a checkout, run
`claude mcp add openskydive -- "$PWD/bridge/.venv/bin/openskydive-mcp"` from its folder.

For Codex, in `~/.codex/config.toml` (allow 10 minutes, because a step waits while you decide on Allow or Skip):

```toml
[mcp_servers.openskydive]
command = "/Applications/openSkydive.app/Contents/MacOS/openskydive"
args = ["--mcp"]
tool_timeout_sec = 600
```

On Windows, `command = 'C:\Users\you\AppData\Local\openSkydive\openskydive.exe'`. TOML does not expand
`%LOCALAPPDATA%`, and single quotes keep the backslashes. On Linux, `command` is `/usr/bin/openskydive`. In a
checkout, `command` is the full path of `bridge/.venv/bin/openskydive-mcp`, with no `args`.

For Cursor, put this in `.cursor/mcp.json` in the project (or `~/.cursor/mcp.json` for every project). The
`--mcp --print-config` output fills in the full path for your install:

```json
{
  "mcpServers": {
    "openskydive": {
      "command": "/Applications/openSkydive.app/Contents/MacOS/openskydive",
      "args": ["--mcp"]
    }
  }
}
```

On Windows, `command` is `C:\\Users\\you\\AppData\\Local\\openSkydive\\openskydive.exe`. On Linux, it is
`/usr/bin/openskydive`. In a checkout, `command` is the full path of `bridge/.venv/bin/openskydive-mcp`, with no
`args`. Restart Cursor or reload its MCP servers after saving the file.

To have a coding agent install and connect it, paste this prompt:

```text
Install or update openSkydive on this computer. Open the README at
https://github.com/ThinkFlowLab/openSkydive#download
and follow the request under "Installing with an AI assistant?", including its checksum and safety steps.
This request changes one line there: connect MCP. Leave voice and all other settings unchanged.
Then connect MCP using the guide at
https://github.com/ThinkFlowLab/openSkydive/blob/main/docs/mcp.md:
Run the installed app's --mcp --print-config and add the openSkydive MCP entry to this client using the
exact command it prints.
Ask me to turn on Settings → Privacy and safety → Let other agents use openSkydive (MCP) in the app.
Do not change that setting yourself.
Only I can grant the macOS permissions (Accessibility and Screen Recording for Jiuwen CUA) and approve
system prompts; ask me to do that in System Settings instead of trying to grant them yourself.
Report the MCP connection status and any remaining steps.
```

The agent can use openSkydive in two ways:

| Way | Tools | Who decides each click |
| --- | --- | --- |
| Drive | `begin`, `observe`, `act`, `finish` | The calling agent, with its own model. No openSkydive key needed; with one, openSkydive asks you less. |
| Hand off | `run_task`, `set_mode` | openSkydive's own agent, with your key. The caller gets the result. |

`set_mode` sets the mode of the tasks you start yourself next. An agent can change it to Dry run or Guide. It cannot
change Dry run or Guide to Act: only you can, and the agent's call fails with the reason. In Background, `act` leaves
Background on. An agent cannot set Background for your tasks. While a task runs, `set_mode` is refused. The mode an agent
names in `run_task` or `begin` is for that task alone, and these limits do not apply to it. Without one the task runs in
Act, whatever mode your panel is in.

With `mode: "background"`, `run_task` and `begin` work as [Background](using.md#modes) in the panel does: the app is left
where it is, and you go on using the computer. These still need you, or your mouse and keyboard:

- A step that uses the real mouse or keyboard, such as a click at a point on the screen, brings its app forward. In Safe
  mode it asks first. On Linux any input to an app counts as such a step. Your mouse and keyboard pause the task only while
  such a step runs; Esc Esc stops it at any time. With
  *Send input directly to controls (Windows)* on in Settings, such a step is refused.
- On Windows a `run_task` that is an [instant command](using.md#instant-commands-no-model-call), such as "next tab", uses the
  real keyboard on the window in front, without that question.
- A question waits in the overlay for your Allow or Skip, and `task_status` says `waiting_for_user`. The agent cannot
  answer it.

`wait: false` is a separate choice: it returns the task's id at once, and the task still runs in Act unless `mode` says
otherwise. `task_status` and the result of `run_task` name the `mode` that openSkydive started the task in. It is left out
for a task that you started, or continued after its end, and for one that this connection did not start.

On Windows, an Act task with the default agent returns `outcome: "failed"` and `blocked: "session-locked"`
when Windows reports a locked session, or `blocked: "app-modal"` for a recognized Word recovery dialog or
Notepad missing-file dialog. Unlock the session or review the dialog and check the last step before retrying.
Word's Document Recovery pane alone does not stop a task: the document beside it can still be edited. The task stops
when Word then asks whether to keep the recovered files, in English or Chinese. The agent does not answer that.

A `run_task` that only says to open one app ("open Calculator") opens it without a model call, in Act mode and with
openSkydive's default agent, when exactly one installed app has that name. On Windows and macOS the same goes for your own
folders and Settings pages ("open the Downloads folder", "open Wi-Fi settings"). It asks first where the agent's step would.

`task_status` and `stop` work for both. When driving, `act` takes a step title and computer-use Python code,
such as `computer.app('Mail').read()`. Each step shows in the overlay like your own. Which ones wait for your Allow or
Skip is up to [Normal or Safe mode](using.md#normal-and-safe-mode), as for your own tasks. The
model you set up in openSkydive judges whether a step deletes for good or pays, so that step and the text of the app it works in
[go to that model's provider](privacy.md). What the agent says of your wishes does not count, so openSkydive asks before every step
judged to pay, before one it could not judge, and before input to an app that the agent has not read yet. In Private mode, or with
no such model, nothing is sent and openSkydive asks as in Safe mode. When it reads the app again to judge a step, the
agent gets that text with the step's answer. Using the mouse pauses it (in Background only during a step that takes over the mouse and keyboard), and Esc Esc stops it: the agent's waiting `act` then returns `stopped_by_user`. Only one task runs at a time,
whoever started it.

A task that an agent drives, or waits for with `run_task`, does not outlive that agent. When the agent disconnects, the
task is ended at once and the bar says why. Turning MCP off in Settings disconnects every agent, so it ends such a task
too. When the agent's call is cancelled, or times out on the agent's side, the task is ended 30 seconds later unless the
agent makes another call before that; `task_status` is enough,
and a start that is refused does not count. A task you continued with your own words goes on; Resume
or Allow alone does not make it yours. A task started with `run_task` and `wait=False` goes on without its agent, as
openSkydive's own agent carries it out. An agent that stays connected and sends no more steps keeps its task until you
stop it.

`run_task` and `task_status` say how a task ended: `done`, `answered` (no step was taken: the summary is
an answer or a question), `failed` or `stopped`.

Of a task you started in openSkydive, a connected agent sees only its id and phase in `task_status` (working, waiting
for you, paused, over), not its steps, question, summary or failure, and it can stop it. `--tools drive` or
`--tools handoff` after the command offers only one way.
