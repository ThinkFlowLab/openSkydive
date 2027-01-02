# Contributing to openSkydive

Thanks for helping. openSkydive sees your screen and clicks and types in your apps, so a few rules below keep
it safe to run. Everything else is here to make your first pull request quick.

## Ways to help without writing code

- **Try it on your system** and say what happened. A result from another desktop is a contribution: another
  OS, display scale, keyboard layout, language or app. A success is useful too.
- **Reproduce an open bug**, or confirm that a fix works for you, on the issue or pull request.
- **Review a pull request.** Read the change, ask a question, or describe a case the author missed.
- **Answer a question** in [Q&A](https://github.com/ThinkFlowLab/openSkydive/discussions/categories/q-a).
- **Improve the docs.** If a step in the README did not work for you, the fix is a good first pull request.

## Find something to work on

- Issues labelled [`good first issue`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22good+first+issue%22)
  are small and say what done looks like. [`help wanted`](https://github.com/ThinkFlowLab/openSkydive/issues?q=is%3Aopen+label%3A%22help+wanted%22)
  issues are larger.
- Say on the issue that you are taking it, so two people do not build the same thing.
- Small fixes and docs can go straight to a pull request. For a new feature, a change to the protocol, or
  anything that changes when the agent asks first, open a [proposal](https://github.com/ThinkFlowLab/openSkydive/issues/new?template=proposal.yml)
  and agree on the scope before you build it.

## Set up a checkout

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org) and Git.
On macOS also the Command Line Tools (`xcode-select --install`); on Debian or Ubuntu, the packages in
`scripts/linux-packages.txt`.

```bash
git clone https://github.com/<you>/openSkydive && cd openSkydive
scripts/start.sh --demo
```

The first run takes a few minutes, once. It installs the agent and the bridge into `bridge/.venv` and the
overlay's packages into `node_modules`, then opens the overlay with a scripted agent. `--demo` needs no model
key and clicks nothing. To run the real agent, start without `--demo` and add a key:
[Quick start](README.md#quick-start). On Windows and Linux, while the installed app runs, set `OPENSKYDIVE_HOME` to
another folder first; otherwise only the installed app's bar opens.

The bridge is installed with the extras `dev`, `mcp` and `live`, as continuous integration installs it; the tests
that use `websockets` need `live`, and `dev` brings `opencc` (cloud voice compares traditional and simplified Chinese
with it). Existing setups made before these were added: run `uv pip install --python bridge/.venv -e "bridge[dev,mcp,live]"`.

Setup runs again at the next `scripts/start.sh` after a change raises `SETUP_VERSION` in it, such as a new driver
patch: it applies the patches again and rebuilds the driver's native helper. On macOS you may then have to grant the
helper Accessibility and Screen Recording again.

On Windows, in PowerShell: `scripts\setup-agent.ps1`, then `npm install` and `npx tauri dev`.

## Check your change

`scripts/test.sh` runs every suite. Run `scripts/start.sh --demo` once before it, so that the environments it
uses exist. In a git worktree, or when the app is not to be set up again, run `scripts/test-env.sh` instead: it makes
them inside that checkout, opens nothing, and leaves the driver the app uses, and its macOS permissions, as they are. Continuous integration runs the same suites, one job each. `overlay`, `core`, `bridge` and `actionlint` must
pass or be skipped before a pull request can merge:

| CI job | What it runs | One file at a time |
| --- | --- | --- |
| `overlay` | `npx tsc --noEmit`, `npx vitest run` | `npx vitest run tests/voice.test.ts` |
| `core` | `cargo test` and `cargo clippy -- -D warnings` in `src-tauri`, and the build scripts' tests in `scripts/tests` | `cargo test --lib keys` in `src-tauri` |
| `bridge` | `pytest` in `bridge`, in four parts at the same time (`bridge-tests`) | `bridge/.venv/bin/python -m pytest bridge/tests/test_gate.py -q` |
| `bridge-jiuwen` | The bridge tests' files that need the computer-use driver or openjiuwen, which `bridge` does not have. A file that asks for one with `pytest.importorskip` is run here by itself (`scripts/ci_driver_tests.py`) | `bridge/.venv/bin/python -m pytest bridge/tests/test_jiuwen_agent.py -q` |
| `demo-replay` | Five recorded jiuwen demos on Linux Xvfb for code changes, with no paid calls | `bridge/.venv/bin/python qa/demo/selftest_cassette.py` ([Linux replay](qa/demo/README.md#replay-on-linux-x11)) |
| `actionlint` | the workflow files in `.github/workflows` | CI only |

`linux-remote-start` also exercises [takeover, typing interruption, payment consent and Esc Esc](qa/live/README.md#linux-safety-checks)
in isolated Xvfb sessions. These checks use scripted replies.

`overlay-macos` also runs `qa/overlay-webkit/run.sh`: the bar's picture questions, and every screen in every interface
language, in Apple's WebKit, in a page that is never on screen (no model, no input). It fails when words are cut off or a
button leaves its window. Run it yourself on a Mac when you change a page, its styles or its text.

`driver-patches` checks on Ubuntu and Windows that the patches in `scripts/computer-use-patches` apply to the pinned
computer-use commit, and runs the driver tests that they add or change (`scripts/ci_patch_tests.py` lists them).
`driver-patches-macos` runs all but the Linux driver's tests on macOS when the pin or a patch changes. See that folder's README.md.

A pull request runs only the jobs that read a file it changes; a push to `main` runs all of them. The list is in
`scripts/ci_jobs.py`. When a job starts to read another file or folder, add it there. A file the list does not name
runs every job.

CI does not run the suites on draft pull requests. Mark yours ready for review when you want the checks. Until your first
pull request is merged, the checks on a pull request from a fork start after a maintainer approves the run.

`scripts/test-live.sh` runs the real agent and model in Dry run. It needs `OPENROUTER_API_KEY`, the macOS
permissions and a few cents of credit. It is optional; say in the pull request whether you ran it.

Two scripts do small real tasks on a Mac. They use the mouse and paid model calls, so CI does not run them
([how to run them](qa/live/README.md)). Run them before a release, and when a change touches what they cover:

- `qa/live/run.py`: how the agent sees, clicks and types. It runs the classic agent; `--agents jiuwen` runs the default one.
- `qa/live/e2e.py`: a task typed into the real app, and pausing and resuming it, with the default agent.

Neither covers Stop or the questions the agent asks. Try those by hand.

## Record clips and change the logo

`scripts/record-overlay.sh` records the demo agent and measures how the bar moves between frames, to catch
flicker (it needs ffmpeg, uv and Screen Recording permission). To record the README's scripted clips again, run
`uv run scripts/demo-grid/record.py` (it needs Chrome and ffmpeg).

To change the logo or the menu bar glyph, edit `brand/app-icon.svg` or `brand/tray-template.svg` and run
`scripts/export-icons.sh`. It renders both with transparent backgrounds and rebuilds `src-tauri/icons`.

## Where things live

The README says what openSkydive is, how to start it and what a person must know before running it. Settings,
steps and limits go into a guide in [`docs/`](docs/README.md). A new guide gets a line in that index.

`README.zh-CN.md` is a translation of `README.md`, with the same sections in the same order. Change both in the same pull
request. The guides are in English only.

| Area | Start here |
| --- | --- |
| The bar, screen ink, the mascot, voice | `src/ui/`: `view.ts`, `inkView.ts`, `mascotView.ts`, `voice.ts` |
| Overlay state, shortcuts, the protocol in TypeScript | `src/core/` |
| The Settings and welcome windows | `src/settings/`, `src/welcome/` |
| Windows, tray, hotkeys, keychain, the bridge process, the MCP socket | `src-tauri/src/` |
| When the agent asks first | `bridge/openskydive_bridge/gate.py`, `confirmation.py` |
| Pause, resume and stop | `bridge/openskydive_bridge/arbiter.py`, `hands_off.py` |
| Private mode: which apps the agent may use | `bridge/openskydive_bridge/scope.py` |
| Models and providers | `bridge/openskydive_bridge/providers.json`, `model_config.py` |
| The agents | `jiuwen_agent.py` (default), `real_agent.py` (classic, `OPENSKYDIVE_AGENT=classic`), `fake_agent.py` (`--demo` and tests) |
| The MCP server | `bridge/openskydive_bridge/mcp_server.py` |
| Keys kept out of text and logs | `bridge/openskydive_bridge/redact.py` |
| The contract every part tests against | `protocol/fixtures.jsonl` |
| Installers | `scripts/build-dmg.sh`, `scripts/build-exe.ps1`, `scripts/build-linux.sh`, `scripts/bundle-runtime.*` |
| Logo and icons | `brand/`, then `scripts/export-icons.sh` |

## Rules

1. **Tests never touch your real screen, the network or a model.** Use the scripted agent and the fakes in
   `bridge/tests/` (`desk_fakes.py`, `fake_app.py`). A test that needs the real thing is marked `live` and
   runs only from `scripts/test-live.sh`.
2. **Keep the safety behaviour.** Asking before risky steps, Esc Esc, pausing when you touch the mouse or
   keyboard, and Private mode's one app stay as they are. A change that makes the agent ask less often needs a
   proposal first.
3. **Keys never appear in text.** Not in logs, errors, events, tests or fixtures. Keys come from the keychain
   or the environment; `redact.py` scrubs what the bridge sends.
4. **No telemetry.** A new network destination, permission or file on disk is named in the pull request and in
   [docs/privacy.md](docs/privacy.md). Change the README's
   [summary](README.md#what-leaves-your-computer) only when it stops being true.
5. **Pin what you add.** Give a new dependency a version range and say why it is needed. Pin GitHub Actions by
   full commit SHA, as the existing workflows do.
6. **Change the protocol first.** A new or changed event goes into `protocol/fixtures.jsonl`, which the
   TypeScript, Rust and Python tests all read.
7. **Match the code around you.** Rust is formatted with `rustfmt` (`src-tauri/rustfmt.toml`) and must pass
   `clippy -D warnings`. TypeScript and Python have no formatter yet.

## Recipes

### Teach "asks first" another language

The agent asks before a step whose title, code or pressed button names something hard to take back: sending,
deleting, paying, buying, publishing.

1. Add the words to `_RISKY_ELSEWHERE` in `bridge/openskydive_bridge/gate.py`. Words that confirm a dialog
   ("OK", "Confirm") go into `_CONFIRM`, which is read only in a button's label. Chinese, Japanese and Korean go
   into `_RISKY_CJK`.
2. Leave out words that also have a harmless meaning, and say so in the comment above the list, as it does for
   German *zahlen* and Russian *перевести*.
3. Add cases to `bridge/tests/test_risky_elsewhere.py`: titles and labels that must ask, and harmless ones that
   must not.
4. Add the words for "cancel", "decline", "skip" and "not" to `_READS_AS_NO` in
   `bridge/openskydive_bridge/confirmation.py`. The button that approves a step then says "Allow" in their place.

[#41](https://github.com/ThinkFlowLab/openSkydive/pull/41) added Russian this way. Say on
[#83](https://github.com/ThinkFlowLab/openSkydive/issues/83) which language you are taking.

### Add an interface language

The interface's words are in `src/i18n`: one JSON file per language, with the same keys. `en.json` is the original.

1. Copy `src/i18n/en.json` to `src/i18n/<tag>.json`, add the bridge's sentences
   (`bridge/openskydive_bridge/messages.json`) under `bridge`, and translate the values. Keep each `{placeholder}`; it may move within
   its text. Where English has `one` and `other` forms, add the forms your language needs (`few`, `many`).
   The app's own checks of a spoken answer know English and Chinese only: where a text tells people to say “yes”, “no” or
   “continue”, keep that word as it is.
   A yes to a number that was read back also counts in the languages of `bridge/openskydive_bridge/spoken_yes.json`.
   To add one, list what is a clear yes on its own under `yes`, and what only counts beside a yes (“ok”, “right”) under
   `beside`. Leave out a word that means something else in another language there, and add cases to
   `bridge/tests/test_spoken_yes.py`.
   A spoken “continue” in Latin letters counts when all of it is in `bridge/openskydive_bridge/spoken_go_on.json`. Leave
   out what could also be English (French “continue”).
2. Add the tag and the language's own name to `src/i18n/locales.json`, and the file to `TEXT` in `src/i18n/index.ts`.
3. Add the language to `UiLanguage` in `src-tauri/src/settings.rs`, to `shown` and `interface_for` in
   `src-tauri/src/language.rs`, which take it for a system in that language, and to `native_text` in
   `src-tauri/src/native_text.rs`, for the menus and window titles.
4. Run `npx vitest run tests/i18n.test.ts` and `cargo test --lib` in `src-tauri`: they name each text or plural
   form that is missing or still English. `SCREENS_TO=<a folder> npx vitest run tests/screens.test.ts` then writes what every
   screen says in your language to that folder, to read through. On a Mac, `qa/overlay-webkit/run.sh dist/screens --no-window --gallery`
   also shows whether all of it fits, and saves a picture of every screen.

The bridge writes its sentences in English, in `bridge/openskydive_bridge/messages.json`, and sends each with its code
(`Message` in `messages.py`). The pages show the translation under `bridge` in the language's file, and code compares the code,
never the sentence. A value may be such a sentence itself: it then goes on in lower case after a word. A new sentence needs a code: a
test of the bridge fails when one that a person reads goes out without. What cloud voice says aloud or on the bar is in the language
spoken (`worded`), with the code of the same sentence for the page. The model's own words, such as the title of a step, have no code.

The core's sentences are under `core` in the language files, in English too. `said!("core.setup.model.set", model = name)`
(`src-tauri/src/said.rs`) makes the English sentence with its code and values, and a code that `en.json` lacks does not compile.
The pages show it with `wordsOf` (`src/core/said.ts`). In an event, and in what the bridge's Python prints for the core, `say` names
the code of each field beside the English (`Said::put`, `with_says`). `--doctor`, logs and other agents get the English.

macOS asks for the microphone and speech recognition with the text in `src-tauri/macos/<tag>.lproj/InfoPlist.strings`, in the
language of the system, or the one picked for openSkydive in System Settings. English is in `src-tauri/Info.plist`. Add the folder for
your language to `src-tauri/tauri.macos.conf.json`; `cargo test --lib` names one that is missing.

Still in English: in the setup check, the parts of the agent that do not load and why its helper cannot run; what a
provider, the system or a library says, within a sentence of ours; two errors of opening a link on Windows (`open_link`
in `update.rs`); and what the core tells other agents (`remote.rs`), as `--doctor` and MCP stay in English. Pages are laid out from left to right only.

Add a new text to every language file. One you cannot translate goes into `src/i18n/untranslated.json`, under the language:
people see it in English until someone does, and `tests/i18n.test.ts` fails on a gap that is not listed there. A word that
is the same in your language as in English, such as “Pause” in German, goes there too. When you
change what an English text says, translate it again, or delete the old translations and list the text. `tests/hardcoded.test.ts` fails when a screen in
`tests/screens.ts` shows one that is not from the files, or when no screen there shows a text of the files.

### Add a model provider

1. Add it to `bridge/openskydive_bridge/providers.json`: its id, name, address (`null` only when the person
   enters it), the variable that holds its key and the page where people get one. Use `null` for the key and its page
   when it runs locally. Set `suggestedModel` to one model whose maker documents image input and tool calls over the API
   the bridge uses, and say in the pull request whether you ran a desktop task with it. Leave it empty when the server
   names its own models. The bridge, the app's core and its windows all read this file: the welcome window and Settings
   then offer the provider, and `redact.py` scrubs its key.
2. If it needs more than an OpenAI-compatible client, choose its client in `resolve` in
   `bridge/openskydive_bridge/model_config.py`.
3. Add it to [docs/models.md](docs/models.md) and [docs/privacy.md](docs/privacy.md), and to the provider lists in the
   README.

Add its address and key variable to `bridge/tests/test_model_config.py`, and its key variable to the table in the
tests of `src-tauri/src/keys.rs`.

### Add an MCP tool

Tools live in `bridge/openskydive_bridge/mcp_server.py`, in the `drive` set (`begin`, `observe`, `act`,
`finish`) or the `handoff` set (`run_task`, `set_mode`). Add a test to `bridge/tests/test_mcp_server.py` and
describe the tool in [docs/mcp.md](docs/mcp.md).

## Pull requests

- **One change per pull request.** Two fixes are two pull requests.
- **Keep it small.** Aim for under 300 changed lines of code. Tests, docs and generated files such as lock
  files are not counted. Above 500, say in the description why it is one pull request.
- **Title:** `[Fix]`, `[Feat]`, `[Docs]`, `[CI]` or `[Chore]`, then what changes for the user, for example
  `[Fix] Grey out the mic and say so when voice is not available`. Pull requests are squash-merged, so the
  title becomes the commit on `main`.
- **Fill in the template.** Start with why: the problem, and who has it. The `pr-text` check reads the title
  and the description and lists what is still missing. Edit them and it runs again. It does not block a
  merge.
- **A fix comes with a test** that fails without it.
- **Anything you can see** comes with a before and after picture or clip.
- **Licence.** Contributions are licensed under [Apache-2.0](LICENSE). No sign-off line is needed.

The maintainers in [`.github/CODEOWNERS`](.github/CODEOWNERS) are asked for a review automatically. If a week
passes without a reply, mention one of them on the pull request.

## Using AI tools

AI tools are welcome. You are responsible for what you submit:

- **Read every line** of the change and be able to explain it without the tool.
- **Run the checks yourself** and paste what they printed. List the checks you could not run; a result the
  tool wrote is not a test result.
- **Say which tool you used** and for what, in the pull request.
- **Edit what it wrote** in issues and comments, so they are accurate and short.

Coding agents should read [AGENTS.md](AGENTS.md). A pull request its author has not checked or cannot
explain may be closed.

## Safety when you review

A branch can click and type in your apps and read your keys. Do not run someone else's unreviewed branch on
your own desktop or with your own keys. Read the diff first, including scripts and workflows, and try it in a
virtual machine or a spare user account.

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md). Everyone taking part follows the
[Code of Conduct](CODE_OF_CONDUCT.md).
