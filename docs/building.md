[← openSkydive](../README.md) · [All guides](README.md)

# Build the installers

Installers use the same computer-use commit as local setup on every platform: `ref` in `scripts/computer-use.ref`,
with the patches in `scripts/computer-use-patches` applied. A patch that does not apply stops the build. How to add a
patch: [README.md](../scripts/computer-use-patches/README.md). How to move to a newer commit:
[UPGRADING.md](../scripts/computer-use-patches/UPGRADING.md). The agent's runtime build (`scripts/bundle-runtime.sh`,
`scripts\bundle-runtime.ps1`) ends with a table of the runtime's 20 largest packages and folders
(`scripts/runtime_sizes.py`), and a run of the Build installers workflow shows that table for each system in its summary.

## macOS app and DMG

```bash
scripts/build-dmg.sh
```

This builds `openSkydive.app` and a disk image you drag into Applications. The app includes the agent: a
portable Python 3.12 with computer-use and its helper, built by `scripts/bundle-runtime.sh` (about 4 minutes on an
Apple silicon Mac). On Apple silicon the runtime also has the local model's MLX backend (about 460 MB unpacked,
without the dataset, audio and video packages mlx-vlm asks for and GUI-Actor never loads); the model's weights are
not bundled ([docs/local-model.md](local-model.md)). The disk image (not with `--universal`) is compressed with LZMA
(`ULMO`) in a separate `hdiutil convert` step, because `hdiutil create` leaves unused space in a compressed image. The app
also includes the screen stream helper, `Contents/Helpers/OpenSkydiveScreenStream.app`, built by
`scripts/build-screen-stream.sh` and signed on its own with the fixed identifier `dev.thinkflowlab.openskydive.capture`
(with `APPLE_SIGNING_IDENTITY`: that identity and the hardened runtime), so the user's Screen Recording permission
for it survives updates. On first use the app copies it to `~/Library/Application Support/openSkydive/` and runs that
copy ([docs/local-model.md](local-model.md#the-screen-stream-macos)). Add `--install` to copy the app into `/Applications` straight away. Without `APPLE_SIGNING_IDENTITY`
the build is ad-hoc signed. The first time, open it, then choose Open Anyway in System Settings → Privacy &
Security.

`--universal` builds one app for Apple silicon and Intel. It has no bundled agent (and no screen stream helper or
MLX backend), because the agent is built for one architecture. Run `scripts/start.sh` in a checkout before opening it.

## Windows setup .exe

```powershell
scripts\build-exe.ps1
```

This builds the agent (`scripts\bundle-runtime.ps1`) and a setup `.exe` in `src-tauri\target\release\bundle\nsis\`
that includes it. Add `-Install` to run it silently for the current user.

## Linux .deb

```bash
scripts/build-linux.sh
```

This builds the agent (`scripts/bundle-runtime.sh`) and a `.deb` package in
`src-tauri/target/release/bundle/deb/` that includes it. `scripts/repack_deb.py` then rewrites the package with
xz and turns the runtime's links, which Tauri copies as files, back into links. The same files go into an archive for
[other distributions](linux.md#other-distributions), in `src-tauri/target/release/bundle/archive/`. Add `--install` to install the `.deb` with apt. The script
then checks the agent inside the package. That check needs a desktop session. On a server, run the script
under `xvfb-run -a`.

The agent's AT-SPI driver runs on the system Python, because it uses the system's `python3-gi`. The build prepares
the driver for the system `python3` versions 3.11 to 3.15 (`scripts/linux_driver_pythons.py`; only Pillow's
compiled modules differ between them, about 5.6 MB each), whatever Python the build machine has. The `.deb`
depends on `python3 (>= 3.11)`, `python3 (<< 3.16)` and on `python3-gi`, `gir1.2-atspi-2.0`, `at-spi2-core`,
`libx11-6`, `libxext6`, `libxi6`, `libxss1` and `libxkbcommon0`. apt installs them with it. `libxss1` lets the agent see that
the mouse or keyboard was used on X11 and pause; without it, the agent does not pause for the user. `libxi6` tells
your keys, wheel and other buttons apart by kind for the area mode of `watch_and_click`, and, with `libxext6`, your
input from the agent's while it clicks or types; without them, a key of yours during a step pauses nothing.

To check a built `.deb` as a user gets it, run `scripts/check-linux-install.sh` on a machine where you have sudo and
an X display, and that you do not mind changing: it installs the package with apt, checks the installed app (the
screen stream helper, the runtime, a first frame from the stream, `openskydive --doctor`, the app starting), and
removes it again. It asks for your password twice. It passes when it ends with "Installed, checked and removed".

```bash
DISPLAY=:0 scripts/check-linux-install.sh src-tauri/target/release/bundle/deb/openSkydive_0.4.1_arm64.deb
```

The nightly build runs it on x86_64, on ubuntu-24.04 (the `linux-deb-install` job). No arm64 machine runs it in
CI. On arm64 it passed once by hand, on 2026-12-18: the `.deb` built with `xvfb-run -a scripts/build-linux.sh` from
main `7c8f066` in an Ubuntu 24.04.5 virtual machine (Apple silicon host; about 6 minutes, 198 MiB), and checked
there under `xvfb-run -a -s "-screen 0 1920x1080x24"`. Nothing was left in `/usr` after the removal.
The `linux-deb-pythons` job installs the same `.deb` in Debian 12 and 13 and Ubuntu 26.04 containers and loads the
driver on their python3 (`scripts/linux_driver_pythons.py check`), and checks that apt refuses it on Ubuntu 22.04.
The `linux-archive-install` job unpacks the archive in Fedora, Arch and openSUSE containers, with only the packages that
[docs/linux.md](linux.md#other-distributions) lists, and makes the same checks (`scripts/check-linux-archive.sh`).

`.github/workflows/build.yml` builds the installers for all three systems on GitHub
every night from `main`, and on demand with `gh workflow run build.yml --ref <branch>`. It attaches them to the
run as artifacts. Pushing a `v*` tag also creates a draft GitHub Release with them, named
`openSkydive-macOS.dmg`, `openSkydive-Windows-setup.exe`, `openSkydive-Linux.deb` and `openSkydive-Linux.tar.xz`, and a `SHA256SUMS`
file. The download buttons in the [README](../README.md#download) link to these names. A maintainer
publishes the draft from the Releases page after checking it. Until then the download buttons and the app's
update check still get the previous release, because both read the latest published release. A second run
of the release job for the same tag stops until the earlier draft is deleted. The released Linux package needs
a system python3 3.11 to 3.15; the build machine, Ubuntu 22.04, has python3 3.10, which it does not need.

Each of these builds is also installed over the last release (`qa/update/`), on all three systems. These jobs fail when:

- on a Mac, Accessibility or Screen Recording is off after the update, the new app is another app to macOS, or a stand-in
  program with the app's identity cannot read a key saved by the one before. Both versions are signed with a certificate
  made for the test;
- on Windows, a file differs from a clean install, a saved credential is gone, or the app does not start again. Files
  that only the old version had are counted and do not fail it;
- on Linux, a file is not the new package's, or the app does not start;
- on a Mac or on Windows, the installed app does not replace itself with the new build and open again, or does it while
  another agent uses it, accepts a tampered download or loses the Private mode setting (`qa/update/in_app.py`, with a key and a server made for the test).

They do not see the warnings of Gatekeeper, SmartScreen or Smart App Control, nor a permission dialog: check those by
hand.

## Before publishing a draft release

1. A `v*` tag starts Build installers. Check [release-check](https://github.com/ThinkFlowLab/openSkydive/actions/workflows/release-check.yml)
   for the tagged commit on all three systems. A successful build also starts
   [release-installed](https://github.com/ThinkFlowLab/openSkydive/actions/workflows/release-installed.yml).
   Both checks run from `main`. Keep the `release-check` environment limited to that branch.
2. Review the results before publishing. A missing run needs a manual check. Rerunning the build does not request
   a fresh comparison. A red result needs investigation or an explicit decision to accept it.
3. On a Mac follow [the spoken task instructions](../qa/live/README.md#spoken-tasks) once with `--runs 1`.
   On a Windows 11 PC ask the installed app to calculate 12 × 7 in modern Calculator. The hosted Windows runner
   uses classic Calculator.

## Compare a version with the last release

The workflow `release-check` runs six demo tasks (calculator, long calculation, form, export, whiteboard, inbox) on the
selected commit from `main`. Each machine first checks Background mode
with scripted steps of the selected commit. A failure stops that job before the first paid call. Select `-f system=macos` for macOS,
`-f system=windows` for Windows or `-f system=all` for all three systems. The default is Linux.
The last release and the selected commit run on the same machine in turn: the release, the commit, the release. Each task
gets five counted runs per version, and an uncounted cold run at each of the three starts. A full run is 78 attempts per
system, 234 across all three. The job repeats a run once, for either version, when a model call was not answered in full or
the app was not ready before the task. The summary and the top of the run's page name each repeat. It never repeats a run
that was wrong, slow, out of time or paused, because that is often the version's own fault. A repeated run can be its fault
too, so read the warnings of a green job. The job ends after the first start in
which a run is missing, paused, cut off by the time limit during a model call, or spoiled twice.

A task is worse when one of these is true and chance does not explain it:

- fewer right runs, such as one of five after five of five, or none after three or more
- a median time more than 30% higher
- more than two more model calls in the median

"Chance" is the share of all ways to deal the ten runs to two versions that look at least as bad. It has to be 1% or less
for time and calls, and 3% or less for right runs. Wrong runs have no time. When too few right runs are left to reach 1%,
every right run of the new version has to be worse than every right run of the release. Below three and three, or five and
two, right runs, time and calls are not judged. A slowdown that shows in only some of the runs can stay unnoticed: read
the times in the summary too.

A red job says at the top of the run's page which of two things it found:

- WORSE: a task is worse, as above
- NO RESULT: a version did not finish its runs, a run was paused, cut off or spoiled twice, the two versions use different
  models, or neither version got a task right. Check first whether the new version crashed or paused itself. If not, run the
  job again

The artifact `release-check-<system>` has `speed-profile.html`: where each version's seconds went, how long each kind of
action took, and every step of each run. The folder `background` has the files of the Background mode check.

Every release comparison also runs Instant commands in Chrome on Windows and macOS at the selected commit.
These jobs use a stand-in model and save the instant-windows and instant-macos artifacts even on test failure.
After each browser check, Instant Bench measures one cold command and 20 warm samples per action for five actions.
The artifacts include the reports under `bench/`. Benchmark failures produce warnings.
The `windows-keys` job checks shortcuts and pastes in Chrome, Edge and Firefox on Windows at the same commit, and shortcuts
in Notepad and test windows.
The system selector applies only to the six-task comparison. A failure in any of these three jobs fails the release check.
A candidate without `qa/live/instant_browser.py` (including v0.3.3) fails both Instant jobs.
A candidate without `bridge/tests/live_notepad_keys.py` or `bridge/tests/live_menu_command.py` (including v0.3.4) fails
`windows-keys`. The paid comparison can still run in both cases.

For a manual comparison run `gh workflow run release-check.yml --ref main`. Add `-f commit=<commit>` for an earlier
commit or `-f items=calc` for one task.

On macOS the hosted shell starts the candidate driver with its desktop permissions. This mode uses the debug
build. Installed apps use the packaged release driver.

It uses the real model and costs money. Set it up once: in **Settings → Environments**, make `release-check`, limit it to
the branch `main`, and add an OpenRouter key with a spending limit as the secret `OPENROUTER_API_KEY`. A run sends the
demo pages' made-up contents to OpenRouter.

## Test an installed release

Run `gh workflow run release-installed.yml --ref main -f build_run=RUN_ID` with the numeric ID of a successful
[Build installers](https://github.com/ThinkFlowLab/openSkydive/actions/workflows/build.yml) tag run while its
artifacts are available. The tag must still point to the built commit on `main`.

Each GitHub runner installs its package and asks the app through MCP to calculate 12 × 7. The check reads 84 from
Calculator. It then sends two Escape presses after the first input on a local form. The app must report a stop within
1.5 seconds. A key or click already on its way may reach the form up to 200 ms after the second Escape. The check then
watches the form for three more seconds, and any later input fails it. These tasks use the release-check key.

After those checks pass, each runner tests the pinned Nullius driver and SkyBench grader offline. If the tests pass,
the installed app attempts Job Application seeds 2, 4 and 5 in order. The three systems run in parallel. macOS uses
Safari, Linux uses Chrome or Chromium and Windows uses Edge. Each attempt starts with fresh app settings.
These nine attempts make additional paid calls through the Nullius relay. The six-task comparison runs separately.

Read each job summary or download its `skybench-*` artifact within 14 days. Each completed row gives the outcome,
correct field count, time, model calls and reported cost. A pass requires all 15 fields. An ungraded row indicates
an execution error or a question from the app. An absent row means the runner did not report that attempt. SkyBench results are advisory.
The folder `skybench-runs` in the artifact has the app's run log of each attempt that started a task. It shows when the model and the steps ran
and what paused the task.
A form ends with the outcome `AskedUser` as soon as the app asks the user something, because nobody is there to answer.
The job log then has the question. For `RuntimeError` it has the reason that the app or the test gave.

## Sign Mac releases as one app

macOS keeps a permission for the app it was given to. It recognises an app signed without a certificate by its exact
files, so each release counts as another app: people must turn on Accessibility and Screen Recording for **Jiuwen CUA**
again, and macOS no longer lets openSkydive read the API keys an earlier version saved. A certificate the maintainers
make themselves fixes both. It costs nothing and needs no Apple account. **Open Anyway** still appears on the first
install; only an Apple Developer ID removes that.

**Make it once, and use the same one for every release.** A new certificate makes everyone grant the permissions again.
One maintainer runs this on their own Mac, outside the repository. Each command asks for a password:

```bash
mkdir -p -m 700 ~/openskydive-keys && cd ~/openskydive-keys
/usr/bin/openssl req -x509 -newkey rsa:3072 -sha256 -days 7300 -subj "/CN=openSkydive Releases" -addext "basicConstraints=critical,CA:false" -addext "keyUsage=critical,digitalSignature" -addext "extendedKeyUsage=critical,codeSigning" -keyout mac-key.pem -out mac-cert.pem
/usr/bin/openssl pkcs12 -export -inkey mac-key.pem -in mac-cert.pem -out mac-cert.p12
```

`mac-cert.p12` and `mac-key.pem` are secret: whoever has them can sign a program that macOS treats as openSkydive. Two
maintainers keep `mac-cert.p12` and its password in a password manager. Neither goes into the repository, a chat or an
issue. Once both copies are safe and the steps below are done, delete the folder `~/openskydive-keys`.

Protect the repository first, then add the certificate. On GitHub:

1. **Settings → Rules → Rulesets**: a tag ruleset for `v*` that lets only maintainers create, change or delete a tag.
2. **Settings → Environments**: make `release`. Limit it to `v*` tags, require a reviewer, prevent self-review, and turn
   off *Allow administrators to bypass configured protection rules*.
3. In that environment, add the secret `MAC_CERT_P12` (`base64 -i mac-cert.p12 | pbcopy` copies it without showing it)
   and the secret `MAC_CERT_PASSWORD`.
4. **Settings → Secrets and variables → Actions → Variables**: set `MAC_CERT_SHA1` to what this prints. It is public,
   and a release signed with any other certificate stops.

   ```bash
   /usr/bin/openssl x509 -in mac-cert.pem -noout -fingerprint -sha1 | sed 's/.*=//; s/://g'
   ```

5. Make the update key and add it to the same environment, as described below.
6. Merge the updater public key with the workflow that requires signing on official release tags.
   A branch run of **Build installers** uses disposable keys for its tests and creates no release.
   On an official tag, a failed or skipped signing job blocks the draft. There is no unsigned fallback.

The reviewer checks that the tag's commit is on `main` before approving: the workflow that gets the keys is the one in
that commit.

From the next `v*` tag on, the jobs `sign-macos` and `sign-updates` wait for a reviewer and then sign the release. Say
in that release's notes that Mac users grant both permissions once more. `scripts/throwaway-mac-certificate.sh` makes a
certificate for tests.

### The update key

A second key signs the files that an installed app can update itself with: `openSkydive-macOS.app.tar.gz` and the
Windows installer. A release also gets `latest.json`, which has the version, the addresses and
the signatures. **Install and restart** in Settings reads them.

One maintainer makes the key once, in a checkout after `npm ci`. The command asks for a password:

```bash
npx tauri signer generate -w ~/openskydive-keys/update.key
```

Add what is in `update.key` to the `release` environment as the secret `UPDATE_KEY`
(`pbcopy < ~/openskydive-keys/update.key` copies it without showing it), and its password as `UPDATE_KEY_PASSWORD`. Two
maintainers keep both in a password manager. If the key is lost, installed apps accept no further update, and everyone
must install one version by hand.

`update.key.pub` is public. Put what is in it into `src-tauri/update-key.pub` with a pull request. While that file is
empty, the app shows only **Download**, and `sign-updates` stops a signed release. An app checks updates with the key it
was built with, so people install the first version that has the key by hand.

The tag must be `v` followed by the version in `src-tauri/tauri.conf.json`. Before uploading the manifest,
`scripts/verify-updates.sh` verifies both payloads against the signatures in the manifest and the embedded public key.

For the first signed release, confirm the draft contains `latest.json`, the Mac app archive and the Windows installer.
Record the exact version in the release notes. Users on 0.3.1 or earlier install that build or a newer signed build
manually. On the following release, test **Settings → Updates → Install and restart** from that installed version
on Apple silicon and Windows x64. Check the version after restart and the saved settings, then link both results to
#530. Branch tests use a local server and disposable keys, so they cannot confirm the production download URLs.
