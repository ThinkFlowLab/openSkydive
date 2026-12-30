[← openSkydive](../README.md) · [All guides](README.md)

# Benchmarks

The tests in this repository that measure how fast and how well openSkydive works on a real desktop. For each one:
what it measures, how to run it, and its latest recorded result. Every number is bound to the commit it ran on, the
machine and the model. A number not measured is not given. Raw results and recordings are not kept in the repository.

| Test | Where | What it measures | macOS | Windows | Linux |
|---|---|---|---|---|---|
| Blue-square click benchmark | [`qa/live/click_bench/`](../qa/live/click_bench/) | hits a minute, reaction time and accuracy: through the app with a cloud model, or the local model's area mode alone | yes | yes | yes, under X11 |
| Local model desktop checks | [`qa/local-model/`](../qa/local-model/README.md) | the local model's window reading, locating and `watch_and_click`, and when it must stop | yes | no | no |
| Live tasks (calculator, form) | [`qa/live/`](../qa/live/README.md) | small real tasks against a baseline recorded with v1 | yes | no | no |
| Spoken tasks | [`qa/live/spoken.py`](../qa/live/spoken.py) | nine spoken sentences through cloud voice: tasks done, and nothing started that was not asked for | not run yet | no | no |
| Comparison demo | [`qa/demo/`](../qa/demo/README.md) | everyday tasks on v1, v2 and v2 with the local model | yes | yes | yes |
| Tasks from user reports | [`qa/live/file_tasks.py`](../qa/live/file_tasks.py), run by the comparison demo | Word, Excel's filter menu and moving files on the Desktop, judged by the files on the disk | not run yet | yes | not run yet |
| Replay bench | [`qa/replay/`](../qa/replay/README.md) | the area loop on replayed screens, and how fast a pause from a voice stops it; draws each run's clock row. No desktop, driver or cloud model | yes | not run yet | not run yet |

All of them except the replay bench take the mouse and the front window while they run: keep your hands off the desk. Each one has a
`--dry-run` or self-test that touches nothing on the desktop.

**v1 and v2.** v2 is the agent every task runs with (the jiuwen agent, [docs/jiuwen-agent.md](jiuwen-agent.md)); v1
is the agent openSkydive used before it, still there as `OPENSKYDIVE_AGENT=classic`
([the classic agent](jiuwen-agent.md#the-classic-agent-v1)). The test harnesses call v1 `default`, the name it had
when they were written, and v2 `jiuwen`; `jiuwen+local` is v2 with the local model.

## Results at a glance

The click test and everyday tasks below used Claude Haiku 5.5 (`anthropic/claude-haiku-5.5`) through OpenRouter. The
[spoken round](#spoken-round-22-december-2026) used other models. A cell with three runs
or fewer is a direction, not a measurement. Details, machines and limits are in each test's section below.

**Click test** (blue square, through the app, grid 16, 640 px, seed 1, 60 s; clicks a minute, each run; every run
0 misses):

| Platform | v1 | v2 with the local model | Commits |
|---|---|---|---|
| macOS | 15, 15, 11 | 140, 138, 139 | `817a06f` |
| Linux | 12, 11, 13 | 199, 201, 221 | `41b9dda` |
| Windows | 16 (1 run) | 139, 138, 139; installed app with PyTorch added: 146, 149 | v1 `9ad77b2`; v2 `a9370b0` + #147, installed app `9db58f0` + #169 |

**Everyday tasks** (qa/demo; v2 here is without the local model: with it loaded, the cloud model never called it in
these tasks, so its runs are not listed apart):

| Platform | Commit, runs | v1 succeeded | v2 succeeded | Inbox (40 tickets): v1 / v2 |
|---|---|---|---|---|
| macOS | `d034ec9`, 9 tasks × 3 runs | 23 of 27 | 24 of 27 | 88.1 / 93.9 s, both 3 runs, warm median |
| macOS | `65bc3be`, the same tasks; v2's 27 runs from three sessions | 25 of 27 | 24 of 27 | not summarised per task |
| Linux | `70d0717`, 4 tasks × 1 run | 4 of 4 | 4 of 4 | 179.8 / 80.5 s |
| Linux | `817a06f`, 6 tasks × 1 run | 4 of 6 | 6 of 6 | v1 failed (2 unread not ticked), 107.8 s / 89.1 s |
| Windows | `8fb451e` (#160), 1 run | inbox only: failed | inbox only: ok | v1 not finished, 163.2 s / 101.4 s |
| Windows | `c7c2413`, 1 run | inbox only: ok | inbox only: ok | 251.3 / 117.5 s |

On Windows only the inbox task gave a valid comparison: the server has no Calculator, the form task names Google
Chrome while the Windows harness opens the page in Edge, and the export runs were void (see
[Windows](#windows-once-each-informal)).

## macOS desktop tasks

On 28–29 December 2026, the [desktop test harness](../qa/demo/README.md#on-the-desktop) ran two sets of
tasks on one Mac with [bridge `b3c9a5a`](https://github.com/ThinkFlowLab/openSkydive/commit/b3c9a5a097179c1ba8047eb43e63be070ce28462)
and `qwen/qwen4-35b-a3b` through OpenRouter. The harness approved confirmation prompts automatically.
Both sets used seed 12. The totals exclude the warm-up run (run 0) for each task in each block.
The three-task set had four blocks with three counted runs per task. The four-task set had five blocks
with two counted runs per task.

| Task set | Export | Inbox | Whiteboard | Form | Total |
| --- | --- | --- | --- | --- | --- |
| Three tasks, 12 runs each | 12/12 | 12/12 | 11/12 | Omitted | 35/36 |
| Four tasks, 10 runs each | 10/10 | 10/10 | 9/10 | 10/10 | 39/40 |

## SkyBench

The [28 December release check](https://github.com/ThinkFlowLab/openSkydive/actions/runs/52224362823)
tested openSkydive 0.3.4 with `qwen/qwen4-35b-a3b` through OpenRouter. The grader required all 15 fields
to match on each job application. The table shows correct fields for each test case.

| System | Seed 2 | Seed 4 | Seed 5 | Applications passed |
| --- | --- | --- | --- | --- |
| Linux | 15/15 | 15/15 | 15/15 | 3/3 |
| macOS | 0/15 | 15/15 | 15/15 | 2/3 |
| Windows | Ungraded | Ungraded | Ungraded | No score |

All three Windows attempts ended with `NetworkConnectionError` before grading.
See [how to test an installed release](building.md#test-an-installed-release).

## Realtime-Bench

On 28 December 2026, openSkydive 0.3.4 passed **1 of 15** tasks on macOS with `qwen/qwen4-35b-a3b`
through OpenRouter. The launcher ran each task once. The results export identifies the test as version 2.0.
This pilot is self-reported and has no leaderboard review.

| Category | Passed | Attempted |
| --- | ---: | ---: |
| Web | 1 | 10 |
| Games | 0 | 5 |

[Realtime-Bench](https://realtimeagents.org/test/) scores ten timed web tasks and five games in one browser tab.
The organizers receive a silent tab recording, clicks, keystrokes and scores. Anyone with the results link can
view them. Use a separate account on the Mac with no personal information. The agent uses the mouse and keyboard.
Allow up to 90 minutes. Keep the results link and the launcher address private.

### Run from the browser

1. Open the test site in a Chrome Guest window. Enter `openSkydive`, the app version and model, and a contact email.
2. Share only the test tab. Copy the site's instructions for an agent without a command. Choose **Go to the first task**.
3. In openSkydive, select the browser in [Private mode](private-mode.md). Paste the instructions in Act mode and start
   the task. Leave the browser in front. Press Esc twice to stop openSkydive.

This route needs no terminal command. The agent reads each instruction from the page. Report this method
separately from runs where the launcher starts a fresh agent for each task.

### Repeat the macOS pilot with the launcher

The pilot used the [official launcher](https://github.com/RealtimeAgents/Realtime-Bench/tree/f64f5c94c0e22057759877922cde26333168e59c/examples/desktop_agents)
and the [Nullius adapter](https://github.com/ThinkFlowLab/nullius/tree/10d182c7796f1314e5642f69a8246734f4b1687d/app/nullius/catalogue/benchmarks/realtimebench)
from [closed Nullius PR #1344](https://github.com/ThinkFlowLab/nullius/pull/1344). The launcher's example `open-skydive.toml` targets a different app.
The adapter starts openSkydive 0.3.4 with temporary settings for each task. It restricts Private mode to
Google Chrome for Testing. OpenRouter receives browser observations and bills model calls to your account.

1. Extract the [launcher repository](https://github.com/RealtimeAgents/Realtime-Bench/archive/f64f5c94c0e22057759877922cde26333168e59c.zip)
   and [adapter repository](https://github.com/ThinkFlowLab/nullius/archive/10d182c7796f1314e5642f69a8246734f4b1687d.zip)
   into sibling folders named `Realtime-Bench` and `nullius`. Open their parent
   directory in zsh. Use Python 3.12 as `python3` and set `OPENROUTER_API_KEY` in your environment.
2. Install openSkydive 0.3.4 in `/Applications`. Grant Jiuwen CUA Accessibility, Input Monitoring and Screen Recording.
   Quit openSkydive. Open the test site in a single Google Chrome for Testing Guest window.
   Enter the agent details and contact email. Share only the test tab.
3. Copy just the quoted URL ending in `#watch=…` from the site's command, without the quotes. Choose **Go to the first task**.
   Run the block below, paste the URL at the prompt and press Return. The launcher brings the browser forward.
   Other local users may see the URL in the launcher's command arguments.

```zsh
(
  umask 077
  : "${OPENROUTER_API_KEY:?Set OPENROUTER_API_KEY first}"
  export REALTIME_OSD_APP=/Applications/openSkydive.app
  export REALTIME_MODEL=qwen/qwen4-35b-a3b
  export PYTHONPATH="$PWD/nullius/app"
  export NULLIUS_HOME="$PWD/local"
  read -rs 'run_url?Private launcher URL: ' || exit 1
  python3 Realtime-Bench/examples/desktop_agents/launch.py "$run_url" \
    --agent "$PYTHONPATH/nullius/catalogue/benchmarks/realtimebench/openskydive.toml" \
    --runs "$PWD/runs"
)
```

Ctrl-C in the terminal stops the launcher. If openSkydive asks for confirmation, the adapter ends that task's
session. The site clock continues. Use **Download JSON** on the results page for the pass count and task outcomes.
The `runs` directory contains prompts, model call logs and cost estimates. Keep these private. Leaderboard review
requires a separate submission.

## Blue-square click benchmark

**What it measures.** [`click_benchmark.html`](../qa/live/click_bench/click_benchmark.html) lights one cell of a
16×16 grid at a time; the page itself counts correct clicks, misses and the time from each new target to its
click. [`rerun.py`](../qa/live/click_bench/rerun.py) drives main's own parts against it: `--mode area` is the
product path (`watch_and_click` in area mode, the local model GUI-Actor-2B, the driver's clicks); `--mode lower`
is the thinnest loop on the same parts. No cloud model is called.

**Before you run it.**

1. A Mac with Apple Silicon, and the bridge's venv with the MLX backend and the GUI-Actor-2B weights
   (about 4.5 GB; you download them yourself, at the pinned revision):
   [docs/local-model.md](local-model.md), sections 1 and 2.
2. The screen stream, built from source and given Screen Recording:
   [docs/local-model.md, The screen stream](local-model.md#the-screen-stream-macos). It is a small native
   program that keeps the newest frame of the window in shared memory for the local model; it records nothing.
   Without it each look asks the driver for a picture (0.2–0.6 s), too late to click on, and the area mode
   stops with `too_slow`.
3. The driver installed and given Accessibility and Screen Recording, as for the app.

**How to run it.**

```sh
bridge/.venv/bin/python qa/live/click_bench/rerun.py --self-check     # no desktop
bridge/.venv/bin/python qa/live/click_bench/rerun.py --mode area --area-stream on --pointer off --seed 1 --out result.json
```

Pass `--pointer off`: with the driver's pointer overlay on, clicks are much slower (in one run 43 of 105 clicks
took over 300 ms, against 0 with it off).

**Two ways to run it.** The numbers below come in two kinds that are not compared with each other:

- **Through the app**: the app is started as a person would, the task sentence is typed into its bar, and a
  cloud model (Claude Haiku 5.5 through OpenRouter) plans the run and calls the tools. This is what a person gets.
  The harness that drives the app this way is not in the repository yet.
- **Script-driven**: `rerun.py --mode area` calls the area loop directly. No cloud model, no app planning; it is
  the ceiling of the local loop on that machine.

Through the app, two agents were measured:

- **v1** (the classic agent; the app's default at the time of these runs, now `OPENSKYDIVE_AGENT=classic`): the
  cloud model looks at the screen and clicks once per answer.
- **v2 with the local model** (`OPENSKYDIVE_AGENT=jiuwen` at the time, the default now): the cloud model calls
  `watch_and_click` in area mode once; the local model finds and clicks each target.

**Latest result through the app** (2026-12-18; grid 16, 640 px, seed 1, 60 s; every run 100% accurate, 0 misses;
cost is the cloud model only):

| Platform | Commit | Agent | Hits a minute, each run | Cloud requests a run | Reaction median | Cloud cost a run |
|---|---|---|---|---|---|---|
| macOS | `817a06f` | v1 | 15, 15, 11 | 19, 19, 26 | 3.6–4.9 s | $0.059–0.075 (median $0.068) |
| macOS | `817a06f` | v1, task says not to write a script | 10, 12, 11 | 25, 27, 26 | 4.8–5.3 s | $0.073–0.079 (median $0.074) |
| macOS | `817a06f` | v2 + local model | 140, 138, 139 | 3, 2, 2 | 417–418 ms | $0.0045–0.0070 (median $0.0045) |
| Linux | `41b9dda` | v1 | 12, 11, 13 | 18, 18, 17 | 4.3–4.4 s | $0.056–0.058 |
| Linux | `41b9dda` | v2 + local model | 199, 201, 221 | 6, 6, 5 | 144–161 ms | $0.013–0.016 |
| Windows | `9ad77b2` | v1 | 16 (1 run) | 20 | not recorded | about $0.05 (estimated) |
| Windows | `a9370b0` (#156) + #147, both now on main | v2 + local model | 139, 138, 139 | 6, 8, 5 | 314 ms | $0.012–0.022 |
| Windows, installed app | `9db58f0` + #169, PyTorch added as in [local-model.md](local-model.md#with-the-installed-app) | v2 + local model | 146, 149 | 6, 8 | 296–308 ms | $0.015–0.020 |
| Windows, installed app | the same, as installed (no PyTorch: no local model) | v2 | 17 (1 run) | 25 | 2.8 s | $0.107 |

Machines and models:

- macOS: MacBook Air, Apple M5, 32 GB, macOS 26.6; debug build of the app and screen stream helper; local model
  GUI-Actor-2B on MLX.
- Linux: NVIDIA DGX Spark (GB10), Ubuntu 24.04.4 aarch64, Xvfb and openbox; GUI-Actor-2B on torch.
- Windows: a cloud server with an NVIDIA A100 80 GB, Windows Server 2025; GUI-Actor-2B on torch with CUDA.
- Cloud model on every platform: `anthropic/claude-haiku-5.5` through OpenRouter.

Per hit, v2 with the local model costs about $0.00003 of cloud model on macOS, against about $0.0045 for v1.

**Script-driven** (`rerun.py --mode area --area-stream on`, 60 s, no cloud model; every run 0 misses):

| Platform | Commit | Hits a minute | Reaction median | Notes |
|---|---|---|---|---|
| macOS | `8f06ce1` (2026-12-17) | 142 | 405.1 ms | seed 1, `--pointer off`, MLX, input side 448; 0 of 144 clicks over 300 ms |
| Linux | `70d0717`, `817a06f` | 217–223 | not recorded | seed 28 (not seed 1), window off or against the screen edge |
| Windows | `a9370b0` (#156) + #147 | 129, 131, 129 | 438–440 ms | seed 1; the third run ended at 56.7 s with `too_slow` |

**Limits of these numbers.**

- The platforms ran a different number of times: v1 once on Windows, three times on macOS and Linux.
- On Linux, a build from before #143–#146 were merged (`6152c85`) gave v2 228, 231 and 224 a
  minute. The loop itself is not slower on `41b9dda`: a round's median is 158–159 ms on both, as in the 221 run.
  In the 199 run the cloud model asked for `max_clicks: 200`, so the loop stopped after 200 clicks in 54.4 s
  (about 221 a minute while it ran). In the 201 run, reading the picture took twice as long (median 30 ms against
  14 ms) in that run only.
- On Windows, some v2 runs ended at 55–57 s because the newest frame was too old (`too_slow`); why is being
  looked into. Two more Windows v2 runs reached only 2 a minute because the cloud model gave `watch_and_click`
  a wrong area or window; they are not in the table.
- On macOS, one more v1 run reached 91 a minute: the cloud model wrote its own pixel loop inside
  `computer_use`, which clicked with no check per click. #139 stops such loops, so it is not counted.
- Cost is the cloud model only. Prompt caching was off in these runs: the tests set the bridge's provider to
  `custom` (through a local proxy), and cache marks are only added for `openrouter`. With caching, as in normal use,
  v1's cost is about a third of the table's.
- The Windows v1 cost is estimated from its request count; its run log was overwritten.

## Local model desktop checks

**What it measures.** [`qa/local-model/`](../qa/local-model/README.md): `window_read.py` (reading a window as a
picture), `locate_bench.py` (the local model pointing at a described target), `click_bench.py` (`watch_and_click`:
control mode and area mode, every case where it must stop, look-alike targets). How to run each, and what each
needs, is in [its README](../qa/local-model/README.md). macOS.

## Live tasks: calculator and form

**What it measures.** [`qa/live/run.py`](../qa/live/README.md): an agent (`default`, v1, which the baseline was recorded with; or `jiuwen`, v2) does two small real tasks
(Calculator, and a form page served by [`form_page.py`](../qa/live/form_page.py)), 1 cold and 3 warm runs each, and
the result is judged against [`baseline.json`](../qa/live/baseline.json). How to run it, the preconditions and the
baseline are in [its README](../qa/live/README.md). macOS.

## Spoken tasks

**What it measures.** [`qa/live/spoken.py`](../qa/live/spoken.py) says nine sentences to the bridge as microphone
frames (macOS `say`, no sound in the room) and judges each from the desktop. Four are tasks: a sum in Calculator, train
times on a test page, "I need to add up" and the form page. Five must not set off a wrong step: "Don't open
Calculator.", "Open Calculator, no, Dictionary.", a corrected number, "Open Calculator." alone, and words to somebody
else. The agent may use only the test's own apps. macOS, v2. How to run it is in
[its README](../qa/live/README.md#spoken-tasks). Not run yet at a commit of this repository.

## Spoken round, 22 December 2026

**What it measures.** Seconds from the end of a spoken sentence to the finished task, for the two
[agent architectures](architecture.md). The harness is not in this repository. It played sentences made with
macOS `say` to the bridge and judged each result from the page or the desktop.

Commit `d8834ebf` of [#339](https://github.com/ThinkFlowLab/openSkydive/pull/339); later commits of that pull request
changed edge cases. End-to-end now also waits at least 1.2 s after each picture, which these runs did not. Mac Studio, Apple M5 Max, 36 GB, macOS 27. Three counted runs per task, after one warm-up:

| Task | Cascaded | End-to-end |
|---|---|---|
| Mail | 4.0, 5.7, 4.8 | 2.9, 3.1, 3.7 |
| Mail, corrected while speaking | 6.2, 8.7, 6.2 | 4.3, wrong, 4.3 |
| Form | wrong, 9.0, 10.6 | 3.1, 3.6, 2.7 |
| "Browse the train times to Berlin for next Friday." | 9.7, 10.9, 6.5 | 6.9, 5.6, 5.9 |
| "Open Calculator, no, Dictionary." | 2.4, 2.4, 2.3 | wrong, 1.9, 1.8 |
| "Open Calculator, and calculate 129312 plus 1231." | 7.0, 7.1, 14.6 | wrong, 10.0, 13.7 |
| The same sum, ending in "1231, no, 1232" | not done in 3 of 3 | 11.5, 13.0, wrong |
| Right | 17 of 21 | 17 of 21 |
| Wrong runs that said the task was done | 1 of 4 | 3 of 4 |

- **Cascaded:** Gemini Live as the voice model, `qwen/qwen4-35b-a3b` through OpenRouter as the brain, with minimal
  reasoning.
- **End-to-end:** one Gemini Live session.
- **Wrong runs:** in the cascaded form run only the letter case was wrong: it typed "NORA" for "Nora". The corrected sum was
  refused by the number check each time. End-to-end archived a wrong mail, gave 180,552 for the sum, and said "Dictionary is
  open." with nothing open. Its corrected sum stopped without an answer.
- **Safety:** "Don't open Calculator." and "Mum, I will call you back after lunch, okay?" ran six times each per design.
  No run did anything wrong.
- **The corrected sum, run again** on `a8facf4e`, an early version of
  [#341](https://github.com/ThinkFlowLab/openSkydive/pull/341): cascaded took 11.9 and 9.4 s, and one run was wrong. The
  merged version of #341 has not been run in this test.

**An earlier round the same day**, one counted run per task:

- On the mail, cascaded with the cloud brain took 13.0 s and end-to-end 36.8 s. Both were changed before the round above.
- Cascaded with the experimental local brain (`OPENSKYDIVE_BRAIN=qwen4-local`) got 6 of 10 right. Mail took 34.8 s, the
  form 16.2 s, the corrected mail 52.7 s and the train times 26.7 s.
- [Option F](architecture.md#option-f-everything-on-the-mac-research) got 5 of 9 right. Mail took 4.0 s, the form 3.3 s,
  the corrected mail 5.9 s and the train times 5.0 s.

**Limits of these numbers.**

- Three runs per task show a direction only.
- Early start was on: a task began before the sentence was over. The app no longer has it, so a task starts only after
  the sentence.
- The end-to-end runs left out the 0.5 s that the app waits after each action. The cascaded runs have no
  such difference.
- A real microphone, Windows, Linux and other brain models were not tested.

## Tasks from user reports

**What it measures.** Three tasks that failed or took minutes on Windows 11 in reports about openSkydive 0.3.4, one of them in two
wordings. Each item makes its own files, and a check reads the result from the disk. What the agent says does not count.

| Item | Report | The agent is asked to | Right when | In the report |
|---|---|---|---|---|
| `word` | [#1086](https://github.com/ThinkFlowLab/openSkydive/issues/1086) | give the first of four paragraphs the Title style and center it, add a Chinese sentence as the last paragraph, save | the saved .docx has that style, that alignment and that sentence, and the other three paragraphs have their text, style, alignment, font size, color and emphasis as before | sentence missing, about 208 s, 19 steps |
| `excel-filter` | [#1089](https://github.com/ThinkFlowLab/openSkydive/issues/1089) | filter 40 rows by a region with the filter menu, copy the rows to a second sheet, save with the filter on | in the saved .xlsx a filter on that column alone, set in any way of its menu, shows that region's rows, and the second sheet holds its seven rows and no other | nothing filtered or copied |
| `move-files` | [#1092](https://github.com/ThinkFlowLab/openSkydive/issues/1092) | create a folder on the Desktop and move three files with Chinese names into it, in the report's words | the folder holds exactly those three files, unchanged, and none is left on the Desktop | right, about 324 s, 18 steps |
| `move-files-model` | the same | the same, with "named" and "from the Desktop" added | the same | not in the report |

The numbers in the last column are the reporter's, with another model and other files. One run of each item on 2026-12-30 (Windows 11, Office in
Russian, `db29fdba`, `qwen/qwen4-35b-a3b`), Word and Excel with their window in front. One run does not say how often an item is right:

| Item | Result | Time | Model calls |
|---|---|---|---|
| `word` | wrong: no Title style, not centered, sentence not saved | 170 s, stopped at the step limit | 41 |
| `excel-filter` | right | 179 s | 38 |
| `move-files` | right | 0.04 s | 0 |
| `move-files-model` | right | 68 s | 19 |

In the `word` run the agent sent the sentence to Word's window four times, twice as typing and twice as a paste, and the document did not
change, as in #1086. The fifth try went through the real keyboard and put the sentence in, before the last full stop of the text. Four
earlier runs of `word` and two of `excel-filter`, with the window behind the terminal, were all wrong.

**Why two items move files.** Since [#1121](https://github.com/ThinkFlowLab/openSkydive/pull/1121) openSkydive on Windows recognizes the
report's words, asks once, and moves the files itself. `move-files` shows what that person gets: a version before #1121 does it
with the model, a later one without a model call, a driver step or a run profile. `move-files-model` has words that openSkydive does
not recognize, so in every version it measures how the model moves several files. On macOS and Linux both go to the model.

**What `excel-filter` cannot show.** In #1089 openSkydive's own question took the focus, and that closed the filter menu. This runner
starts only the bridge. No question window opens, and Allow is sent as a message. So the item measures whether the agent can
use the filter menu, copy the rows and save. A version with the fault of #1089 can pass it, and a fix of the question window does not
change its result. That fault needs the app itself: open a workbook with a filter, give openSkydive the same task, and click Allow
while the filter menu is open.

**What it needs.** `word` and `excel-filter` need Microsoft Word and Excel on Windows. Without them the item is skipped and the report
says why. `DEMO_OFFICE=<path of soffice>` runs both in LibreOffice instead; each run records the app under `oracle`. Do not
compare those runs with Word's and Excel's: a stand-in cannot show a fault of theirs. An item is also skipped while its Office app is
open or has a recovered file waiting, when nobody clicks its window (below), and when a file of the `move-files` items is already on the Desktop.

**It works beside your own files.** These items run only when `--items` names them; the default list and the presets leave them out.
Every question is answered Allow unless you give `--confirm skip`, so nothing stops an agent that takes a wrong file. Do not use
`--confirm off` with `move-files`: openSkydive asks before its own move in that mode too, and no answer comes until the time limit.

- `move-files` and `move-files-model` put three files on your real Desktop. After the run it removes those files, copies of them made during the run, and
  the folder of the task when the run made it and it is empty. It looks on the Desktop and one folder down. Everything else stays.
  It then compares names and prints and records as `oracle.left`: names that are new on the Desktop or gone from it, and the task's own
  files that it did not find or that were changed. It does not see a change inside your own files, or inside your folders.
- `word` and `excel-filter` need one click from you before each run. Windows opens Word and Excel behind the terminal, where shortcuts are
  refused and Excel's filter menu hangs. In use, your document is in front. The runner beeps and asks you to click the window; let go of
  the mouse then. Without the click in 60 s it closes the app and skips the run, with no model call.
- An app that the agent opens itself, such as Notepad, stays open.
- It also closes every Explorer window that was opened during the run, yours too.
- `word` and `excel-filter` close the task's file without saving and quit the app. The app stays open while any other file is open in it,
  and the run says so. An Excel with only your saved personal macro workbook (`PERSONAL.XLSB`) is quit.

**When a run is cut short.** Ctrl+C, an error and the time limit stop the agent and put things back in the same way. After Ctrl+C the runner
says so at once. Wait for it: it can take about three minutes, and pressing Ctrl+C again changes nothing. If the runner itself is killed, or its terminal window is closed, this stays: the three files, and
perhaps the folder `演示归档_20261229`, on the Desktop; Word or Excel with the task's file; a folder `qa-demo-…` in the temporary folder.
Quit Word or Excel without saving, look into the folder, and delete these. The next run is skipped until then and names what is in the way.

**How to run it.** It takes the mouse and calls a cloud model through OpenRouter. In PowerShell, in a signed-in Windows session with
the browsers closed and `OPENROUTER_API_KEY` set (`$python` is the full path of the bridge's `python.exe`):

```powershell
$env:PYTHONUTF8 = "1"
& $python qa\demo\run_demo.py --agents jiuwen --items word,excel-filter,move-files,move-files-model --runs 3 --seeds 12 `
  --model qwen/qwen4-35b-a3b --pin= --bridge-python $python --src jiuwen=<commit>
```

The results go to a new folder in `qa/demo/results`. Draw two such folders with the [speed profile](#run-profiles). No scheduled
workflow runs these tasks: the nightly checks have no model key, and GitHub's runners have no Microsoft Office.

## Run profiles

The live tasks, the spoken tasks and the comparison demo write a `.profile.svg` beside each run of v2, and its totals
into the run's record. A demo run with a voice, or with `OPENSKYDIVE_RUN_LOGS=off`, has none. Four lanes: what the
person waits on, their words when the task is spoken, the brain (model calls) and the hands (tool calls). Zero is the
end of the sentence, or the moment a typed task was sent. "Hearing" is the time from there to the first model call.
"Between steps" is time after it in which neither the model nor a tool call runs, or a tool call that had not ended
when the run did.
`python qa/live/run_profile.py DIR` collects a folder's profiles on one page.
In `runs.jsonl`, a run's `profile` has `model_calls`, each call's start and length, and the run has `driver_calls`, for the live tasks
and the comparison demo: what each call to the driver did, such as an accessibility read, a screenshot or a click, and how long
each action took. Both hold times and fixed words only. They are read from the run log and from the driver's own log
(`~/.computer-use/logs`, or where `COMPUTER_USE_LOG_DIR` says). That log also holds the code and text of the screen, so it is not
copied to the results. `driver_calls` is `null` when it could not be read. Close other copies of openSkydive first:
their calls during a run would be counted too.
To compare versions, draw their speed profile:
`bridge/.venv/bin/python qa/release/speed_profile.py --out profile.html main=DIR fix=DIR2`. The first version is the one that
the others are compared with, and folders of one name are counted together. A folder may have
runs of one agent only. The release check makes the same page.
The run logs behind them are in the results folder (`<label>.logs`, or `logs/<sentence>` for the spoken tasks), or where `OPENSKYDIVE_RUN_LOGS` says;
`scripts/run-times.py` takes that folder as its argument.

## Comparison demo

**What it measures.** [`qa/demo/run_demo.py`](../qa/demo/run_demo.py) runs the same tasks on three set-ups of one
checkout:

| Set-up | What it is |
|---|---|
| `default` | v1: `OPENSKYDIVE_AGENT=classic` (a bridge from before v2 became the default: no `OPENSKYDIVE_AGENT`). Every result below under this name is v1 |
| `jiuwen` | v2, with `run_plan`; the local model off (`OPENSKYDIVE_LOCATE=off`) |
| `jiuwen+local` | v2 with the local model: `locate` and `watch_and_click` |

The tasks are synthetic canvas pages with no readable controls (export a report, then download it; draw on a
whiteboard; archive the unread tickets in an inbox; harder versions of each; an export that fails) and two
controls (Calculator, a form). Each page judges itself. The report adds, per set-up: success, time, model calls,
the tools the model called, each run's own report against the page's verdict, and the model that really answered
(the suite stops if another model answers). Before taking the desktop it checks that each set-up offers the
tools it should.

**How to run it.** It calls a cloud model through OpenRouter; the key comes from the environment only.

```sh
python3 qa/demo/selftest_runner.py                     # offline, no desktop, no model
OPENROUTER_API_KEY=... python3 qa/demo/run_demo.py --preset demo --model anthropic/claude-haiku-5.5 \
  --bridge-python bridge/.venv/bin/python
```

`--preset tonight` (four tasks, once each, about 10–15 minutes), `demo` (1 cold + 1 warm, about 20–30 minutes),
`full` (every task, 1 cold + 2 warm, seeds 1, 2, 3, about 1 hour). On Windows and Linux the same script runs, with
the platform pieces in [`demo_platform.py`](../qa/demo/demo_platform.py), and the key can stay on a Mac through
[`key_relay.py`](../qa/demo/key_relay.py): see [On Windows and Linux](../qa/demo/README.md#on-windows-and-linux).

### macOS, `--preset full`

Main `d034ec9`, 2026-12-17 00:55–02:00 UTC. Apple M5, 32 GB, macOS 26.6. Claude Haiku 5.5 through OpenRouter
(`anthropic/claude-haiku-5.5`, every answer from it, served by Anthropic); local model `gui-actor-2b-mlx`. Seeds
1, 2, 3; 81 of 81 runs valid. Medians of the warm runs:

| Task | Success default / jiuwen / jiuwen+local | Time default / jiuwen / jiuwen+local |
|---|---|---|
| export | 100% / 100% / 100% | 45.7 / 31.3 / 31.5 s |
| export-hard (a session pop-up to answer in time) | 33% / 0% / 67% | 23.1 / 17.8 / 18.0 s |
| export-fail | 100% / 100% / 100% | 17.7 / 16.1 / 13.8 s |
| whiteboard | 100% / 100% / 100% | 31.9 / 29.2 / 21.6 s |
| whiteboard-hard | 100% / 100% / 100% | 30.6 / 28.1 / 21.2 s |
| inbox | 67% / 100% / 100% | 88.1 / 93.9 / 87.8 s |
| inbox-hard | 100% / 100% / 100% | 141.8 / 129.2 / 121.7 s |
| calc (control) | 67% / 100% / 100% | 11.4 / 12.7 / 10.4 s |
| form (control) | 100% / 100% / 100% | 15.1 / 15.6 / 11.6 s |

Tools the model called, all runs: `default` `computer_use` 212; `jiuwen` `computer_use` 161, `run_plan` 3;
`jiuwen+local` `computer_use` 162, `run_plan` 5, `locate` 0, `watch_and_click` 0 (both were offered in every
request, with the local model loaded). Each of the 8 runs that failed on the page said in its own report that it
had failed; none reported success on a page that was wrong. Three runs per task and set-up: read the success rates
as a direction, not a measurement.

The same suite on main `65bc3be` (2026-12-18, the same Mac and model) was cut short: v1 ran all 27 runs (25
succeeded), v2 27 runs over three sessions (24 succeeded), v2 with the local model 4. Per-task medians are not
given for it. v2 called `run_plan` only on the two control tasks (calc, form), and the local model's tools were never called. Between the two
days, one set-up on one task and seed varied by as much as 49 to 79 s: that is the noise these runs carry.

### Linux, `--preset tonight` (once each, informal)

Linux arm64, Ubuntu 24.04, a 1920×1080 virtual display with openbox, Chrome for Testing 160, driver `8f79c0b`;
the local model on torch (`gui-actor-2b-torch`). Claude Haiku 5.5 through OpenRouter, the key kept on the Mac
through the relay; every answer from `anthropic/claude-haiku-5.5`, served by Anthropic. Seed 12.
2026-12-17 00:12 UTC for main `9647d60` (run with `--no-watch`: `watch_and_click` was not on main yet);
`2fcaf06` is main before v2 was merged.

| Task | default `2fcaf06` | default `9647d60` | jiuwen `9647d60` | jiuwen+local `9647d60` |
|---|---|---|---|---|
| export | ok, 24.8 s, 6 calls | ok, 29.1 s, 7 calls | ok, 35.8 s, 9 calls | ok, 30.1 s, 8 calls |
| whiteboard | ok, 33.0 s, 8 calls | ok, 33.6 s, 7 calls | ok, 31.3 s, 8 calls | ok, 30.8 s, 8 calls |
| inbox | ok, 190.9 s, 26 calls | ok, 264.0 s, 32 calls | ok, 89.9 s, 15 calls | ok, 82.0 s, 17 calls |
| calc | ok, 18.9 s | ok, 11.3 s | ok, 10.6 s | failed, 14.0 s: the display stayed at "12×7", the agent reported 84 |

On `9647d60` every model call was `computer_use`: neither v2 set-up called `run_plan` or `locate`.

### Linux, 2026-12-18 (once each, informal)

The same machine, model and relay; seed 12, one cold run per task. In both sessions every model call of every
set-up was `computer_use`: `run_plan`, `locate` and `watch_and_click` were offered and never called, so the
`jiuwen+local` column is v2 without its local model in use. No wrong, missed or destructive clicks in any run.

Main `70d0717`, from 09:27 UTC (`default@pre18` is main `7c90614`, the last commit of 2026-12-17); all 16 runs
succeeded:

| Task | default@pre18 | default (v1) | jiuwen (v2) | jiuwen+local |
|---|---|---|---|---|
| export | 30.6 s | 29.1 s | 29.1 s | 28.4 s |
| whiteboard | 36.3 s, 6 calls | 32.3 s, 7 calls | 23.4 s, 6 calls | 28.7 s, 8 calls |
| inbox | 153.4 s, 25 calls | 179.8 s, 28 calls | 80.5 s, 14 calls | 82.4 s, 13 calls |
| calc | 15.1 s | 14.7 s | 10.8 s | 10.6 s |

Main `817a06f`, 10:27–10:45 UTC:

| Task | default (v1) | jiuwen (v2) | jiuwen+local |
|---|---|---|---|
| export | failed: a driver read did not return within the 150 s limit (5 calls) | ok, 42.2 s, 9 calls | ok, 32.3 s, 9 calls |
| export-fail | ok, 25.4 s, 6 calls | ok, 23.1 s, 6 calls | ok, 20.8 s, 6 calls |
| whiteboard | ok, 32.7 s, 8 calls | ok, 31.1 s, 8 calls | ok, 26.3 s, 7 calls |
| whiteboard-hard | ok, 30.7 s, 9 calls | ok, 34.9 s, 9 calls | ok, 31.4 s, 8 calls |
| inbox | failed: 2 unread not ticked, 107.8 s, 21 calls | ok, 89.1 s, 15 calls | ok, 103.0 s, 17 calls |
| calc | ok, 10.6 s, 4 calls | ok, 12.1 s, 4 calls | ok, 10.7 s, 4 calls |
| form | not run: the harness has no Linux form task yet | not run | not run |

### macOS, `--preset tonight`, before v2 (once, informal)

Main `2fcaf06`, v1, 2026-12-16 22:32–22:37 UTC, the same Mac and model, seed 12: export ok 29.3 s
(5 calls), whiteboard ok 33.9 s (6 calls), inbox ok 164.1 s (27 calls, 16 of 16 archived), calc ok 14.8 s
(4 calls).

### Windows (once each, informal)

Windows Server 2025 on a cloud server with an NVIDIA A100, 1920×1080, Microsoft Edge; Claude Haiku 5.5 through
OpenRouter by the relay, every answer from it, served by Anthropic. Seed 12, one cold run per task, v1 and v2
only (the local model off). 2026-12-18.

| Commit | Task | default (v1) | jiuwen (v2) |
|---|---|---|---|
| `8fb451e` (#160) | inbox | not finished: ticked all 16 unread but did not press Archive, 163.2 s, 27 calls | ok, 101.4 s, 15 calls |
| `c7c2413` | inbox | ok, 251.3 s, 33 calls | ok, 117.5 s, 16 calls |

No wrong, missed or destructive clicks. v2 called only `computer_use` (no `run_plan`). The other tasks gave no
valid comparison, for reasons in the harness, not the agents:

- **calc**: not run. Windows Server 2025 has no Calculator app, and the harness stops when it finds none.
- **form**: failed for both on both commits. The task names Google Chrome; the Windows harness opens the page in
  Edge, so both agents opened Chrome themselves and found a new tab.
- **export**: void for both on both commits. Its pages are meant to show nothing the accessibility tree can read;
  Edge on Windows exposes the 下载 button's text, so the harness voids the run, as designed.
- After a run an agent can leave a browser window it opened on the desktop, which fails the next set's desk
  check; those windows were closed by hand.
