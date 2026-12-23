# In-app updates without a paid certificate: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A person can check for a new version in Settings and install it with one click on macOS and Windows, and
keeps their permissions and saved keys.

**Architecture:** The existing watcher in `src-tauri/src/update.rs` finds the release. A new module, `install.rs`,
downloads and installs it with `tauri-plugin-updater`. A separate release job signs the Mac app with one self-signed
certificate and signs both update files with a Tauri update key.

**Tech stack:** Rust, Tauri 2, `tauri-plugin-updater` 2.14, TypeScript, Bash, PowerShell, GitHub Actions.

**Spec:** [issue 342](https://github.com/ThinkFlowLab/openSkydive/issues/342), option 2, with the changes under
"What the tests showed".

## What the tests showed

Tested on GitHub's machines on 2026-12-23 by updating v0.2.1 to v0.3.0, on the throwaway branch
`probe/in-app-updates`. Runs:
[1](https://github.com/ThinkFlowLab/openSkydive/actions/runs/51294080417),
[2](https://github.com/ThinkFlowLab/openSkydive/actions/runs/51295881116),
[3](https://github.com/ThinkFlowLab/openSkydive/actions/runs/51297480230).

| System | Result | Effect on the plan |
|---|---|---|
| macOS | With today's signing, Accessibility and Screen Recording go from on to off after the update | Task 2 is required before Task 6 |
| macOS | With one certificate, both stay on | The app's own setup check reports both as on after the update, on macOS 26 |
| macOS | Moving from today's signing to the certificate turns both off once | The release notes must say so |
| macOS | The app reuses an unpacked helper folder without checking its files. The folder's name comes from `manifest.json` | Signing must also update `manifest.json` and `backend.json` |
| macOS | Both the app itself and an unrelated app could replace it in `/Applications` | This proves nothing about a normal Mac, because GitHub's Macs run with System Integrity Protection off. Task 4 checks it by hand |
| Windows | With nothing running, the update finished and all 33,301 files matched a clean install | No change |
| Windows | With an `--mcp` session open, the installer stopped at Abort, Retry, Ignore and 702 files were wrong or missing | Task 6 refuses to install while such a session is open |
| Windows | After those processes ended, the same update took 40 s, repaired the files and restarted the app | Retrying is safe |
| Windows | A saved credential was kept | No change |
| Linux | `apt` upgraded the package while the old version ran, and the new version started | Linux needs only a regression test |

A local test with a throwaway keychain showed that a new version signed as today cannot read a key the old version
saved (error -25293). With one certificate it can.

## Global constraints

- No tag, release, merge or real signing key until the maintainer says so.
- Pull request workflows use throwaway keys made during the run.
- Nothing installs without a click. Installing is refused while a task runs.
- No change to `gate.py`, `arbiter.py`, `hands_off.py` or `scope.py`. MCP gets no tool that installs an update.
- Linux gets Check now and keeps the browser download.
- `require_signed_version` is on.
- Each pull request has at most 500 code lines and follows `.github/pull_request_template.md`.

## Review focus

1. The person clicks **Check now** twice, or leaves the page and returns: one request. A click while the daily check
   runs is answered by a second request right after it.
2. A task starts during the download: the file waits, and a second click installs it after the task ends.
3. The network drops at 90%: the app says so, deletes the partial file and offers **Install** and **Download**.
4. The Mac app runs from the disk image or another folder macOS made read-only: only **Download** is offered.
5. Another agent has an `--mcp` session open on Windows: the app names the problem before it downloads anything.

## Order

```mermaid
flowchart LR
  T1["1. Check now"] --> T6["6. Install and restart"]
  T2["2. One Mac identity"] --> T5["5. Update files"]
  T5 --> T3["3. Update tests in CI"]
  T3 --> T4["4. Hand check on a Mac"]
  T4 --> T6
  T5 --> T6
  S["Repository settings"] --> K["Real keys added"]
  T2 --> K
  T5 --> K
```

Each task is one pull request, except Task 4. Tasks 1 and 2 can start at the same time.

## Repository settings (a maintainer, before any real key is added)

- [ ] Limit `v*` tags to maintainers with a tag ruleset.
- [ ] Turn on secret scanning and push protection.
- [ ] Create the environment `release`: `v*` tags only, approval by a second maintainer, no admin bypass.
- [ ] Require one approving review for `.github/`, `scripts/` and `src-tauri/`.
- [ ] Name two maintainers who keep offline backups of both keys.

---

### Task 1: Check now

**Files:**
- Modify: `src-tauri/src/update.rs`, `src-tauri/src/app.rs`, `src/settings/api.ts`,
  `src/settings/tauriSettingsApi.ts`, `src/settings/settingsView.ts`, `docs/privacy.md`, `docs/install.md`
- Test: `src-tauri/tests/update.rs`, `tests/settingsView.test.ts`

**Interfaces:**
- Produces:

```rust
pub enum Wake { SwitchChanged, CheckNow(Sender<()>) } // the watcher answers a click once its check is over
pub enum LastCheck { NotYet, Done, Failed(String) }   // "notYet" | "done" | { "failed": reason }
pub fn check_now(wake: &Sender<Wake>) -> Result<(), String>;
// Host gains: fn checked(&self, outcome: LastCheck);
```

```ts
interface UpdateStatus { current: string; available: {...} | null; lastCheck: "notYet" | "done" | { failed: string } }
checkForUpdate(): Promise<UpdateStatus>; // resolves when the check is over
```

- [ ] **Step 1: Write the failing Rust tests** in `src-tauri/tests/update.rs`:
  - `check_now_asks_github_when_the_daily_check_is_off`: switch off, one `CheckNow`, one answer; `shown` is
    `[Some("v0.2.0")]`.
  - `what_check_now_found_stays_and_the_daily_check_stays_off`: one request in 50 hours.
  - `clicks_that_wait_together_make_one_request_and_all_hear_its_end`.
  - `a_failed_check_reports_its_reason_each_time_and_a_working_one_clears_it`.
  - `switching_checks_off_hides_the_update_and_asks_nothing` also expects `NotYet` as the last result.
- [ ] **Step 2: Write the failing page tests** in `tests/settingsView.test.ts`. The exact texts are `Checking…`,
  `Up to date`, `Update available: v0.2.0` and `Could not check: <reason>`. The button **Check now** is disabled
  while checking.
- [ ] **Step 3: Run both.** `cargo test --test update` and `npx vitest run tests/settingsView.test.ts` must fail.
- [ ] **Step 4: Implement.** `watch` takes all waiting wakes before a check. `Core` stores `LastCheck` beside `update`.
- [ ] **Step 5: Run `scripts/test.sh`** and open the pull request `[Feat] Check for updates from Settings`.

### Task 2: One Mac identity for every release

**Files:**
- Create: `scripts/sign-mac.sh`, `scripts/sign-mac-release.sh`, `scripts/import-mac-certificate.sh`,
  `scripts/throwaway-mac-certificate.sh`, `scripts/make-dmg.sh`, `scripts/helper_hashes.py`
- Modify: `scripts/build-dmg.sh` (making the disk image moves to `make-dmg.sh`), `.github/workflows/build.yml`,
  `.github/workflows/tests.yml`, `docs/building.md`
- Test: `scripts/tests/test_sign_mac.py`, `scripts/tests/test_helper_hashes.py`

**Interfaces:**
- `sign-mac.sh <openSkydive.app>` reads `MAC_SIGN_IDENTITY` and `MAC_SIGN_KEYCHAIN`. It signs the helper, writes its new
  hashes into the driver's two file lists, then signs the screen stream helper and the app.
- `helper_hashes.py <_resources>` prints the files whose hash changed.
- The job `sign-macos` signs the app in the built disk image. It is the only job that reads the certificate.
- The repository variable `SIGN_RELEASES` turns signing on. Until then releases are made as before.

**Tests:** two releases signed with one certificate have the same requirement; another certificate has another one; the
file lists name the signed files; signing stops without an identity.

The first release after this task asks Mac users for both permissions once more. The setup window already opens in
that case and offers **Reset and ask again**.

### Task 3: Update tests in CI

**Files:**
- Create: `qa/update/macos.sh`, `qa/update/keychain.c`, `qa/update/windows.ps1`, `qa/update/linux.sh`,
  `qa/update/signatures.sh`
- Modify: `.github/workflows/build.yml` (four jobs that use the installers it builds, every night and by hand),
  `.github/workflows/background-mode.yml` (its comment said hosted Macs cannot grant permissions)

**Checks:**
- macOS: both versions are signed with one throwaway certificate. The permissions given to the old one must be on after
  the update, and off after an update with another certificate. A key the old one saved must be readable.
- Windows: every file matches a clean install, a saved credential is kept and the app starts again.
- Linux: `apt` replaces the running version, every file is the new package's and the app starts.
- Signatures: minisign accepts both update files and refuses a changed one.

### Task 4: Hand check on real computers (gate for Task 6)

- [ ] **Mac.** macOS stores Accessibility and Screen Recording for the whole computer, also for other user accounts.
  Use a Mac whose permissions may change. Put a small self-signed test app in `/Applications`, let it replace itself,
  and note whether macOS asks for App Management or blocks it. Then update between two builds from Task 2 and record
  every prompt, including microphone, speech and keychain.
- [ ] **Windows 11 PC.** Update between two builds with Smart App Control on, then off. Note what is blocked.
- [ ] **Decide per system.** If a system blocks the update, Task 6 leaves it on **Download**.

### Task 5: Signed update files

**Files:**
- Create: `scripts/sign-updates.sh`, `scripts/update_manifest.py`
- Modify: `scripts/sign-mac-release.sh`, `.github/workflows/build.yml`, `docs/building.md`
- Test: `scripts/tests/test_update_manifest.py`

**Interfaces:**
- With `SIGN_RELEASES` on, a release also has `openSkydive-macOS.app.tar.gz` and `latest.json`. Platform names are
  `darwin-aarch64` and `windows-x86_64`. Every address starts with
  `https://github.com/ThinkFlowLab/openSkydive/releases/download/v<version>/`.
- `sign-updates.sh <tag> <folder>` reads `TAURI_SIGNING_PRIVATE_KEY` and its password, and writes `latest.json`.

**Tests:** a tag that is not the app's version, a missing signature, and a signature for another file or version, or for
no version, are refused.

### Task 6: Install and restart

**Files:**
- Create: `src-tauri/src/install.rs`, `src-tauri/tests/install.rs`
- Modify: `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`, `src-tauri/src/agent.rs`, `src-tauri/src/app.rs`,
  `src/settings/api.ts`, `src/settings/settingsView.ts`, `docs/privacy.md`, `docs/install.md`
- Test: `tests/settingsView.test.ts`

**Interfaces:**
- Consumes: `Update` and `LastCheck` from Task 1; `latest.json` from Task 5.
- Produces:

```rust
pub enum Refusal { Unsupported, ReadOnlyPlace, OtherAgentOpen }
pub enum Install { Idle, Downloading { percent: Option<u8> }, Ready, Installing, Failed(String) }
pub fn can_install(os: Os, app: &Path, others: &[PathBuf]) -> Result<(), Refusal>;
// Agent:
pub fn close_for_update(&self) -> bool; // false while a task runs; otherwise ends the bridge and refuses starts
pub fn reopen(&self);
```

- [ ] **Step 1: Write the failing Rust tests:**
  - `a_running_task_keeps_the_agent_open`: `close_for_update()` is `false` and the task goes on.
  - `a_closed_agent_refuses_a_start_from_the_bar_and_from_mcp`: the reason is
    `openSkydive is installing an update`.
  - `a_failed_install_accepts_tasks_again`.
  - `the_disk_image_and_a_translocated_app_cannot_install`: `/Volumes/openSkydive/…` and
    `/private/var/folders/…/AppTranslocation/…` give `ReadOnlyPlace`.
  - `an_mcp_session_from_the_install_folder_blocks_windows`: gives `OtherAgentOpen`.
  - `linux_cannot_install`: gives `Unsupported`.
- [ ] **Step 2: Write the failing update tests** against a local server with a throwaway key. Refuse a changed file,
  a wrong key, a signature without a version, and an old file offered as a newer version. A cancelled or broken
  download keeps no file and returns to `Idle` or `Failed`.
- [ ] **Step 3: Implement `install.rs`.** Read `latest.json` from the release that Settings showed. Limits: 30
  minutes for the download, 60 s without data, 1 GB in size. The public key is in `tauri.conf.json`. On macOS call
  `install`, then `app.restart()`. On Windows end the agent before `install`, because the plugin exits the app there.
- [ ] **Step 4: Write the page tests, then the page.** Buttons: **Install and restart**, **Cancel**, **Download**.
  Texts: `Downloading… 42%`, `Ready. Finish or stop the running task, then install.`,
  `Close the other agent that uses openSkydive, then try again.` **Download** stays visible after any failure.
- [ ] **Step 5: Extend `qa/update/`** with a full update: a build with the Cargo feature `update-test` installs
  the next build from a local server. A test asserts that release builds do not enable that feature.
- [ ] **Step 6: Update `docs/privacy.md` and `docs/install.md`.** Name `github.com` and
  `release-assets.githubusercontent.com`. Remove "openSkydive installs nothing itself". Open
  `[Feat] Install updates from Settings`.

## Not in this plan

- Automatic installs, and installing the `.deb` from inside the app.
- A paid Apple or Windows certificate. First-install warnings stay.
- `src-tauri/src/keys.rs:62` treats a keychain error as "no key saved". It needs its own fix.
- A Windows update leaves 26 metadata files of older Python packages behind. Updates by hand do this today too.
