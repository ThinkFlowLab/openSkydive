# OSWorld1 benchmark (optional)

For developers measuring openSkydive's agents on OSWorld. The run option `agent` selects either of the product's
two agents: `jiuwen` (the default, as in the product since #160 on 18 December 2026) runs
`jiuwen_agent.JiuwenAgent`; `classic` runs `real_agent.RealAgent`, computer-use's own agent, the product's default
until #160. Each run this file names says which agent it ran: the classic agent's on product commits where it was
the default, the jiuwen agent's from local working commits of this change. You do not need this to use openSkydive,
and nothing here runs unless you start it. Scores come only from OSWorld's unchanged evaluators, run by the host.
Scores are given in the pull request, apart from the two-task check from the public branch named below, and no
past run shows that using OSWorld in general is safe: provision and check each copy.

The jiuwen agent runs here without the tools of the local model, `locate` and `watch_and_click`: the kit has no
backend for that model (the pack build refuses the `torch` and `mlx` wheels, `packaging/assemble.sh`), and the
adapter turns them off besides (see "The two agents"). watch_and_click's area mode would also read the desktop
through a screen-stream helper on the bridge's own machine (`frame_source.py`, `screen_stream.py`), while here the
desktop is in the VM behind the port. The jiuwen agent's own `run_plan` tool is offered.

## Who holds what

- **Host:** the Nullius relay unit, which alone holds real provider credentials, and the gate key. It holds the
  budget and deadlines, can STOP a run, and grades it. Real credentials never enter the participant or the guest.
- **Participant** (standard runtime): a disposable environment running a standard model client. It gets an isolated
  relay URL and a placeholder credential, sends computer-port actions to the guest and receives their results.
- **Guest:** an intentionally provisioned private copy of the stock OSWorld Ubuntu image. The desktop user keeps
  stock UID 1000 and its stock groups; OSWorld's recording, evaluators and tasks are unchanged.

## Three run axes

| Axis | Values |
|---|---|
| Runtime | **standard** (the only one): model client in the participant, acting through the guest's computer port. The original stock OSWorld transport (`transport=stock`, the agent inside the guest) was removed. |
| Profile | **`raw`** (default): the OSWorld instruction unchanged. **`assisted-v1`**, **`assisted-v2`**: the instruction, a blank line, then `assisted/profile.txt` or `assisted/profile-v2.txt`. |
| Agent | **`jiuwen`** (default): the product's jiuwen agent. **`classic`**: the product's classic agent. See "The two agents". |

Every run names all three; report each combination separately. Every profile adds this sentence to the system prompt
(`guest_profile.TERMINAL_PROTOCOL`): "If you determine the requested task is infeasible, return exactly INFEASIBLE
as your entire final answer." `guest_profile.py` pins each assisted file by SHA-256 and refuses unknown names and
changed bytes. `build.sh` packs an assisted file only if it exists at the built commit. Assisted files must hold
generic guidance only, never task IDs, file names or expected results.

## What you need

- An x86-64 Linux host with Docker and Git. The builder is a local Docker image of Ubuntu 22.04 amd64 (for example
  `docker pull ubuntu:22.04`), passed as `$IMAGE`; capture and pack each occupy one container. The kit records the
  builder image id (`kit/image_id`); a later `docker pull` gives another id, and so another kit hash.
- A Nullius checkout (Python 3.12 or later, with `uv`, `git` and Docker on `PATH`), run from its root with
  `PYTHONPATH=app`, with your own provider account behind it. See "Run it on stock Nullius".
- A local clone of the upstream computer-use SDK (Apache-2.0), fetched at the full commit on the `ref=` line of
  `scripts/computer-use.ref`. Public sources only: no private sibling repositories. From the repository root:
  `git clone "$(sed -n 's/^repo=//p' scripts/computer-use.ref)" "$SDK_CLONE" && git -C "$SDK_CLONE" checkout --detach "$(sed -n 's/^ref=//p' scripts/computer-use.ref)"`. The kit is built from that commit
  as it is, **without** the product's own driver patches (`scripts/computer-use-patches/*.patch`, which the product's
  setup applies). On this path that makes no difference: only the product's `watch_click` and `watch_area` read the
  driver's options (`driver_options`), and neither agent offers them on this runtime.
- The eight `.deb` files named in `packaging/support_capsule.py`, in one folder, `DEBS_DIR` (where to get them: "Build
  the desktop support archive"), and `dpkg-deb` on `PATH`, which the script calls.
- OSWorld's Ubuntu VM image (about 25 GB). Nullius's OSWorld1 driver downloads it into the upstream's
  `docker_vm_data` on the first run; you do not provision it by hand. Never change a shared copy.

## Build the kit and pack

Run from the repository root, with absolute paths for `SDK_CLONE`, `KIT_DIR` and `PACK_DIR`. `IMAGE` is the builder
image (see "What you need"). `KIT_DIR` and `PACK_DIR` must not exist yet, and their parent folder must:
`packaging/build.sh` creates each with a plain `mkdir` and stages in a temporary `osd-stage.*` folder beside it. The
containers are unnamed; find them by their `/out` mount under your kit or pack folder.

```bash
app_commit=$(git rev-parse HEAD)
build=benchmarks/osworld1/packaging/build.sh
bash "$build" capture "$app_commit" "$SDK_CLONE" "$KIT_DIR" "$IMAGE"
kit_sha256=$(sha256sum "$KIT_DIR/kit.sha256" | cut -d' ' -f1)
bash "$build" pack "$app_commit" "$KIT_DIR" "$kit_sha256" "$PACK_DIR"
manifest_sha256=$(sha256sum "$PACK_DIR/manifest.json" | cut -d' ' -f1)
```

## Build the desktop support archive (standard runtime)

The standard runtime's computer port needs a few user-space libraries and GObject typelibs that the stock image
lacks. `packaging/support_capsule.py` rebuilds that archive from eight Ubuntu 22.04 packages, each pinned by SHA-256 in
the script. It installs nothing, starts no service and changes nothing in the image. Two builds give the same bytes.

`SUPPORT_TAR` is the path of the archive to write.

```bash
python3 -I benchmarks/osworld1/packaging/support_capsule.py "$DEBS_DIR" "$SUPPORT_TAR"
```

`DEBS_DIR` holds the eight `.deb` files named in the script. One way to get them is the Ubuntu archive, from
`https://archive.ubuntu.com/ubuntu/pool/main/`:

- `g/gobject-introspection/`: `libgirepository-1.0-1_1.72.0-1_amd64.deb`, `gir1.2-glib-2.0_1.72.0-1_amd64.deb` and
  `gir1.2-freedesktop_1.72.0-1_amd64.deb`;
- `a/at-spi2-core/`: `gir1.2-atspi-2.0_2.44.0-3_amd64.deb` and `libatspi2.0-0_2.44.0-3_amd64.deb`;
- `libx/libxi/libxi6_1.8-1ubuntu0.2_amd64.deb`, `libx/libxtst/libxtst6_1.2.3-1ubuntu0.22.04.1_amd64.deb` and
  `libx/libxkbcommon/libxkbcommon0_1.4.0-1_amd64.deb`.

Save libxi6 and libxtst6 under the script's names, with `2%3a` after the first underscore
(`libxi6_2%3a1.8-1ubuntu0.2_amd64.deb`, `libxtst6_2%3a1.2.3-1ubuntu0.22.04.1_amd64.deb`); those are the names
`apt-get download NAME=VERSION` gives in an Ubuntu 22.04 container. The script checks each file's SHA-256 against
its pin before it reads it. It prints the archive's SHA-256, one line: that is `SUPPORT_SHA256`. Pass `SUPPORT_TAR`
and `SUPPORT_SHA256` to placement.

## Place the participant

Placement copies this checkout's host, standard and transport files into a fresh catalogue entry and records the
digest of every file. It needs no other checkout. The attestation key is a regular file of exactly 32 random
bytes, owned by you, mode 0400, with one link, outside the catalogue, the pack and `benchmarks/osworld1`
(`host/place.py`, `read_key` and `place`). Pass its absolute path, with no symbolic link in it. For example, with
`KEYS` an absolute private folder outside those three:
`python3 -c 'import os,secrets,sys;fd=os.open(sys.argv[1],os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o400);os.write(fd,secrets.token_bytes(32))' "$KEYS/gate.key"`,
then `GATE_KEY="$KEYS/gate.key"`.
`--interface` (for example `docker0`) is recorded only; pass it as `VM_FACING_INTERFACE`. `CATALOGUE` should be a
new folder whose parent exists; placement refuses one that already holds an `openskydive-osworld1` entry. Placement still checks
the key and records its digest and the interface in `stock/release.json`, as before; the standard runtime reads
neither. The folder keeps its name, `stock/`, because the standard runtime's pins name it; it now holds only
`pack.py`, `model_routes.py` and `release.json`.

```bash
python3 -I benchmarks/osworld1/host/place_standard.py --catalogue "$CATALOGUE" --pack "$PACK_DIR" \
    --interface "$VM_FACING_INTERFACE" --gate-key-file "$GATE_KEY" \
    --standard-support "$SUPPORT_TAR" --standard-support-sha256 "$SUPPORT_SHA256" \
    --app-commit "$(git rev-parse HEAD)"
```

Placement prints the path of the placed `agent.json`, not the version. The version is that file's `default` key:
`python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["default"])' "$CATALOGUE/agents/openskydive-osworld1/agent.json"`.

`--app-commit` is optional. With it, placement refuses a pack whose manifest's `openskydive_commit` (the commit the
pack was built from) is not the given commit. It does not check the checkout itself: pass the commit you have
checked out, on a clean tree, so that the pack and the placed files trace to one commit. `participant.json` records
that commit as `app`. Leave it out only when you place a pack built from an earlier commit on purpose, and record
both commits.

Placement names the version after what it placed: `messages-v1-c<tag>` without the two support options and
`messages-v1-support1-c<tag>` with them. `<tag>` is the first 12 hex digits of the SHA-256 of the canonical JSON
(sorted keys, separators `,` and `:`) of `{"scheme": 2, "pack_manifest_sha256": ..., "support_sha256": ... or null,
"files": {...}, "definition": {...}}`.

- `files` maps each placed file copied from this checkout (`standard/*`, `common/*`, `dispatch.py`,
  `model_routes.py` and `stock/*` apart from `stock/release.json`) to its SHA-256, as `participant.json` records it.
  Placement refuses to write any other file.
- `definition` is the placed `agent.json` without the three values that name or pin the version itself: `default`,
  the version key's name and the last word of `start.acp` (the digest of `participant.json`). It keeps the options,
  both env blocks, the model block, `install`, `start`, `key`, `schema`, `label`, `summary` and `upstream`.

A change to the pack, the support archive, any of those files or anything a run of the entry gets gives a new
version, so an earlier proof does not cover it. The attestation key, the interface and the pack's path are left out,
so two hosts that place the same pack, support archive and checkout get the same version. The pack's manifest
records the commit it was built from (`openskydive_commit`), so the same packed and placed files built at another
commit give another version: a reader building this branch gets their own tag, not ours, and each result names the
commit and the version string it was measured with. The rule is: **the
version names what is placed, not how it was placed.** The placement scripts themselves are not in the tag; a change
to them reaches it only through the files and the entry they write. `host/place_standard.py`'s
`content_version` and `definition_content` recompute the tag from the placed `participant.json` and `agent.json`.

Placement takes no model route: one version serves every route. Choose the profile and model route with the
`profile` and `route` options. Their defaults are `raw` and `haiku-direct`. The `transport` option has the single
value `standard`, so existing run commands that name it still resolve.

## Model routes

The model route is a run option (`--option route=...`), one of the routes in `model_routes.py`. It is never
chosen by the profile, so raw and assisted runs on one route share the model and request shape. The run's
`--model` must be the selected route's model: the placed `dispatch.py` refuses any other model, an unknown route
and a key other than the placeholder before the participant starts.

| Route | Model (`--model`) | Request shape (`model_routes.py`) |
|---|---|---|
| `haiku-direct` (default) | `claude-haiku-5-5` | native Messages with the adaptive thinking field and its binding beta header |
| `ember-openrouter` | `meta/muse-ember-1.1` | native Messages with no thinking field and no beta header |

Nullius before `e20b6973`, for example public `927fbb5b`, fits an agent to a benchmark on its version's proofs
(`standard/contract/match.py`, `fit`). It does not check the model or the options a proof ran with. Both routes are
the same version, so one `agent.computer/v1` proof covers both. Later Nullius (from `e20b6973`) no longer refuses an
unproven agent in `fit`: it records the proof under the same version, and the proof is evidence you check yourself.
`host/tests/test_model_routes.py` reads which kind of fit it has from its behaviour and checks both.

1. Prove the port once, on the default route: `conform openskydive-osworld1@<version> --model claude-haiku-5-5
   --provider anthropic`, with no `--option route` and no gateway. A proof on the default route records no options.
2. Run on either route. For Haiku: `--model claude-haiku-5-5 --provider anthropic`. For Ember, on Nullius main from
   `21064d19`: `--option route=ember-openrouter --model meta/muse-ember-1.1 --provider openrouter --served-by meta`,
   the flags the scored runs used (those runs were made on Nullius `9bb0fb12` plus two commits; see "What has and
   has not been exercised"). Its `--price` row is under "Run it on stock Nullius". A reader with an
   Anthropic-Messages endpoint of their own can use `--provider custom` instead, with no `--served-by`; that is not
   exercised by us.

The participant holds only the placeholder credential. The operator's Nullius relay owns the real provider, its key
and spend limits.

## Run it on stock Nullius

The commands below were parsed offline by Nullius main `67dc0a8e`'s own command-line parser. On that Nullius, lines
like them, with two tasks, `-j 1`, `--max-usd 1` and the deviations listed under "What has and has not been
exercised", ran end to end on the Haiku route (raw) and the Ember route (raw and assisted-v2) from a placement of an
earlier public revision that had no `agent` option, so with the classic agent; the eight tasks ran there with the
jiuwen agent from local working commits of this change. See "What has and has not been exercised". Run them
from the root of a Nullius checkout. In every Nullius command's environment set `NULLIUS_HOME` to a fresh folder
and `NULLIUS_CATALOGUE` to the catalogue you placed into: otherwise Nullius reads your user catalogue, which can
hide the placement or the bundled OSWorld1 entry.
Put the provider key in that environment (`ANTHROPIC_API_KEY` for the default route) and do not pass `--from-run`.
On a shared host, start Nullius with `umask 077`, so that other users cannot read or write the job's folders.

```bash
WORK=/abs/path/of/a/fresh/work/folder   # yours: jobs and the Nullius profile go here
OSD=/abs/path/of/this/openSkydive/checkout
export NULLIUS_HOME="$WORK/nullius-home" NULLIUS_CATALOGUE="$CATALOGUE" PYTHONPATH=app
N="python3 -B -m nullius.standard.cli"
VERSION=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["default"])' \
    "$CATALOGUE/agents/openskydive-osworld1/agent.json")
UNITS="$OSD/benchmarks/osworld1/reproduce/frozen-eight.units"
python3 -B -m nullius prices update      # fetches the public list into $NULLIUS_HOME/config/prices.json
python3 -B -m nullius prices list claude-haiku-5-5               # the row, in words, its tiers included
HAIKU_PRICE=$(python3 -B -c 'import sys; from nullius import prices; print(prices.text(prices.table()[sys.argv[1]]))' \
    claude-haiku-5-5)                                            # the same row as --price takes it
$N units osworld1@044bc33 --dataset test_nogdrive --json         # installs the OSWorld upstream; 361 units
$N run osworld1@044bc33 "openskydive-osworld1@$VERSION" --model claude-haiku-5-5 --provider anthropic \
    --backend container --option profile=raw --option agent=jiuwen --option route=haiku-direct \
    --dataset test_nogdrive --units "$UNITS" --repeat 1 --retries 0 -j 4 \
    --price "claude-haiku-5-5=$HAIKU_PRICE" --max-usd 5 --exchanges whole --name haiku-raw --jobs "$WORK/jobs"
$N run osworld1@044bc33 "openskydive-osworld1@$VERSION" --model claude-haiku-5-5 --provider anthropic \
    --backend container --option profile=assisted-v2 --option agent=jiuwen --option route=haiku-direct \
    --dataset test_nogdrive --units "$UNITS" --repeat 1 --retries 0 -j 4 \
    --price "claude-haiku-5-5=$HAIKU_PRICE" --max-usd 5 --exchanges whole --name haiku-av2 --jobs "$WORK/jobs"
```

- The first run downloads OSWorld's Ubuntu image (about 25 GB).
- `--price MODEL=IN,OUT[,CACHED,WRITE,WRITE_1H][/TOKENS=IN,OUT,...]` is this run's price for one model, in USD per
  million tokens, over your price list; after each `/`, the rates of a call whose prompt is over TOKENS. The rates
  are input, output, cached input, cache write and one-hour cache write; a rate left out is charged as follows:
  cached input and cache writes at the input rate, one-hour writes at the cache-write rate
  (Nullius `prices.parse`, and `_cost` in `standard/calls/relay.py`). A call's cost is the provider's own figure when
  its reply carries one, and otherwise is estimated from the row; the cap books each call at the row before sending
  it (`bound` in `standard/calls/ledger.py`).
- The figures come from the public list Nullius fetches (LiteLLM's) or from the provider's own price page; this
  README gives no current price. `prices list` reads only a list already fetched, so run `prices update` first, as
  above. It writes `$NULLIUS_HOME/config/prices.json`.
- Pass the Haiku row whole, as the list gives it, tiers included: on 18 December's list it had five rates and a tier
  above 100000 tokens. `prices list` prints the row in words; the `HAIKU_PRICE=` line above writes the same row in
  `--price` form (Nullius `prices.text`, which `prices.parse` reads as the same prices); it fails with a `KeyError`
  if the list has no row for the model, so run `prices update` first. Three rates alone would charge cache writes
  at the input rate and drop the tier. On this route the reply carries no cost, so the run's cost is the estimate
  from this row. Leave a rate out rather than write `0`, which makes that kind of token free in the estimate.
- For Ember, once `prices update` has run, `prices list meta/muse-ember-1.1` gives the row. The row the scored Ember
  runs used on 18 December was `meta/muse-ember-1.1=0.07,0.35,0.002`, the same as the list gave that day; check the
  current list or the provider's page. It has three rates on purpose: on `--provider openrouter` a request's cache
  hint is passed on, and with no write rates any cache write is charged at the input rate, not at zero. The scored
  runs' cost came from the provider's reported cost; the row fed only the cap's pre-booking.
- `--max-usd` counts each call at its model's price. A capped run fetches the list itself first. If the fetch fails
  and a model has no price, the cap is dropped with a note; if the list was fetched but neither it nor `--price` has
  a row for a model, the run is refused. So pass `--price` for every model the run calls.
- Keep `--exchanges` on (`whole` or `text`): the post-run review needs the exchanges.
- The participant's home (the run's `HOME`, made by Nullius with your umask) must be owned by you and not writable
  by others; group bits are accepted, so Ubuntu's default umask 0002 works. The unpacked runtime under that home is
  reused by later tasks without its digest being checked again, so on a host where other users share your group,
  start Nullius with `umask 077`: a member of the group who can write there could replace the runtime the digest
  pins checked, and with it the participant's network rule.
- A proof is optional on Nullius from `e20b6973`: `$N conform "openskydive-osworld1@$VERSION" --model
  claude-haiku-5-5 --provider anthropic --backend container --port agent.computer/v1 --option profile=raw
  --option agent=jiuwen --attempts 3 --max-calls 16 --max-usd-per-unit 0.15 --jobs "$WORK/kit-jobs"` records one, as evidence.
- For the Ember route see "Model routes".
- `--option agent=classic` runs the classic agent, the one most runs this file names used. Name the agent in
  every run line: a run's record then says which agent it measured without relying on the default.
- Read the results with Nullius's own `runs show` and `compare`, and review each task with `reproduce/review.py`
  (see `reproduce/README.md`).

## What has and has not been exercised

What ran on 18 December: `build.sh pack` with `packaging/assemble.sh` and the `normalize.py` and `verify.py` it
calls, and `host/place_standard.py` (with `place.py`, `pack.py`, `dispatch.py` and `agent.json`), at the revision
the `8475c212` runs were measured on (a local working commit, not published; placed as version
`messages-v1-support1-c8c89df8d182d`). `packaging/` is that revision's `build/` renamed. `standard/std_bridge.py`
with its tests and the product at `c7c2413c` then ran in a pack and placement on 18 December as
`messages-v1-support1-cb095562ff847` (see the results paragraph below). Since then the folder name changed two lines
in `build.sh`, and the run option `agent` changed `host/place_standard.py` (the option), `host/dispatch.py` (its
check), `standard/acp_agent.py`, `standard/portable_session.py` and `standard/std_bridge.py` (see "The two
agents"), and `packaging/verify.py`, which imports the jiuwen agent; `transport/`, `guest/`, `assisted/`,
`guest_profile.py`, `model_routes.py` and the rest of `packaging/` are as they ran. At this revision the product is
`68325313`: 13 of its packed files differ from `c7c2413c`, of which only `__main__.py`, whose changed `_agent` the
adapter replaces, and `failure.py`, whose added message the session does not read, load on the classic agent's path
(see the results paragraph). `scripts/computer-use.ref` is the same as at `c7c2413c`, and differs from
`8475c212`'s in a comment only (its `ref=` is the same).

What has and has not been shown:

- **A build from the public branch alone, on 18 December.** From a fresh clone of the public branch at `99452fed` (its
  `benchmarks/osworld1` files are this branch's, apart from the old folder name `build/`, the two `build.sh` lines
  that name it and this README), following that revision's README alone (with three pieces it did not give, now in
  this README: the SDK clone, the `.deb` locations and the version's place in `agent.json`): `build.sh capture` from
  scratch, the eight `.deb` files with `support_capsule.py`, then pack and placement. Each exited 0 at the first
  attempt. Before that, `capture.sh` had run only through a hand-made wrapper that mirrors `build.sh capture`, on
  17 December 2026.
- **A reader's `git archive` of the SDK commit reproduced the pinned digest** (`d7916c2d…`, with git 2.53.0), so
  capture's source check passed.
- **A reader's kit hash differs from ours**, as expected: the apt packages and most wheels are resolved when the kit
  is captured, and the kit records the builder image id. That build's kit hash (`4c13daa6…`) differed from ours
  (`67788c95…`); it used the same builder image as ours (`74b12b11…`), so the difference came from apt and the
  wheels, not the image. The pack records the kit's own hash.
- **`support_capsule.py` reproduces the support archive.** In that build, and on 18 December before it (no container,
  no root, the eight pinned `.deb` files from the Ubuntu archive, all eight hashes equal to the pins), the branch's
  own script rebuilt exactly `0f77ba7ffc3209a9f7200e16ae4909fab8b1fdc6f92c9e271800975064a3bb10`, the archive the
  measured runs used, and a second run gave the same bytes. `packaging/test_support_capsule.py` passes 4 of 4 with
  `OSD_SUPPORT_DEBS` set. The archive the runs used was made on 17 December, before the script; the script
  reproduces it.
- **Nullius:** the runs used Nullius main `9bb0fb12` plus two commits that were not public when the runs were made;
  their run-path code is identical to what was merged as #1307 (`21064d19`) the same day. Public main `67dc0a8e` was
  checked offline: the run lines parse, the Ember route resolves to the same header, pin and URL, and this adapter's
  suites pass against it. It also ran the model runs of the next bullet.
- **A model run from a placement built from the public branch alone, on public Nullius, on 18 December.** The
  build of the first bullet, placed as `messages-v1-support1-ce8624f7986b6`, ran two OSWorld tasks (one
  libreoffice_writer, one vs_code) on Nullius main `67dc0a8e` with the classic agent, one attempt each: Ember raw
  2/2, Ember assisted-v2 2/2 and Haiku raw 2/2. These were the first OSWorld tasks on the Haiku route. Every call
  returned 200; the Ember calls were served by Meta. That run departed from a stranger's path in these ways:
  - the builder image was the local `ubuntu:22.04`, with no pull;
  - `NULLIUS_HOME` was the public install's own, which already held the OSWorld upstream and the VM image;
  - `-j 1`;
  - `NULLIUS_PRICES` named the runner's own price file, so the fetched list stayed out of the install;
  - `umask 077` was set after the first Ember raw job ended at ACP initialize on both tasks, before any model call:
    that placement's participant refused a HOME its group could write (Nullius ran under umask 0002; this revision
    accepts such a HOME and refuses only one that others can write);
  - the Haiku `--price` was the full list row, five rates and the tier, as "Run it on stock Nullius" says.

Not exercised yet:

- the eight-task scored runs on public Nullius with the classic agent (they ran on Nullius `9bb0fb12` plus two
  commits);
- the jiuwen agent (`agent=jiuwen`) from a placement of a published revision: it has run OSWorld tasks, among them
  the eight on public Nullius `67dc0a8e`, only from local working commits of this change, on the Ember route
  (results in the pull request); what has been checked offline is listed in "The two agents";
- the Haiku route on the eight tasks, or with the assisted-v2 profile;
- from a placement built from the public branch alone: a reader's own first install of the OSWorld upstream and
  VM image, a freshly pulled builder image, and more than one task at a time.

Runs from a placement built from the public branch (one line each: date, Nullius, route and profile, version string;
scores in the pull request):

- 18 December 2026, Nullius `67dc0a8e`, `ember-openrouter` raw, `messages-v1-support1-ce8624f7986b6`: ended at ACP
  initialize on both tasks, before any model call: that placement's participant refused a HOME its group could
  write (Nullius ran under umask 0002); kept as a record.
- 18 December 2026, Nullius `67dc0a8e`, `ember-openrouter` raw, `messages-v1-support1-ce8624f7986b6`.
- 18 December 2026, Nullius `67dc0a8e`, `ember-openrouter` assisted-v2, `messages-v1-support1-ce8624f7986b6`.
- 18 December 2026, Nullius `67dc0a8e`, `haiku-direct` raw, `messages-v1-support1-ce8624f7986b6`.

## The two agents (run option `agent`)

The option's value travels as `OSD_AGENT` (`host/place_standard.OPTIONS`, `OPTION_ENV`) through `dispatch.py` and
`standard/acp_agent.py`, which refuse any value but `jiuwen` and `classic`, an empty one included, to the session,
which sets the product's own `OPENSKYDIVE_AGENT` in the bridge's environment (`standard/portable_session.py`). The
bridge takes the class from the product's own choice, `agent_choice.chosen` (`std_bridge.chosen_agent`), and builds
its port agent on it: the model client re-addressed to the relay, the stand-in as the MCP server, the call journal,
the pre-task listing change, the call-limit binding and the iteration-ceiling observer are the same for both. One
placed version serves both agents.

**`classic`:** as before this option existed. None of the settings below applies, and the task text is the same,
byte for byte.

**`jiuwen`:** the jiuwen agent runs with its own loop, rails and tools as the product builds them
(`JiuwenAgent._build`): openJiuwen's `DeepAgent`, computer-use's toolkit and system prompt, and its own `run_plan`
tool, which carries out several steps of one app in one call, each asked about like a `computer_use` call and
checked on the app's tree. For this agent only the bridge adds:

- **Benchmark departure: the driver bound of `run_plan` (`std_bridge.port_driver_timeout`).** The jiuwen agent
  waits at most `jiuwen_agent.DRIVER_TIMEOUT` (120 s) for each driver call of a `run_plan` step or read. In the
  bridge process only, it is set to 560 s, 30 s above the 530 s of the product's call limits, so that around a step
  the product's own cut, with its note and reset, comes first; the reason is the same as for those limits (see
  "Benchmark departure: the product's call limits"): one stand-in request can take up to 205 s, and a call cut
  before the port answers leaves its step running in the VM with the product's reset queued behind it. It is marked
  `BENCHMARK DEPARTURE` in the code. Pause and stop still cut a step at once. The binding refuses to start if the
  constant is gone, is not a number, or is not named in both `ToolkitDesktop.act` and `read` (a check of the name,
  which both read when called).
- **Benchmark departure: run_plan's own calls without the stand-in's step count (`std_bridge.port_plan_parts`).**
  The stand-in adds `Desktop steps left: N` as a last text block to every reply that reaches the desktop (see "Step
  budget and the end of a turn"). `run_plan` reads the app's tree itself and compares trees for its checks; with the
  count inside each tree, a `screen_change` check would always hold, since the count changes with every step, and a
  `tree_text` check for a number could hold on the count. So for the calls `run_plan` makes itself (its steps, its
  reads and its pictures: `jiuwen_agent.ToolkitDesktop` and `DeliveredFrames`, placed by subclasses in the bridge
  process) that one trailing block is taken off before the product reads the reply, and the `run_plan` result the
  model reads ends with the last count those calls received, in the stand-in's words: a blank line, then `Desktop
  steps left: N`. A plan that reached the desktop not at all (refused, invalid, or blocked) or that was cut off from
  outside ends with no count, and after a step the product cut the count is the one from before it; the model's next
  `computer_use` reply carries the port's own count either way. The
  model's own `computer_use` calls keep the block as before. It is marked `BENCHMARK DEPARTURE` in the code. The
  binding refuses to start if the product's `ToolkitDesktop`, `DeliveredFrames` or `RunPlanTool` is gone, or if
  `JiuwenAgent._build` no longer builds them through those names.
- **No local model (`OPENSKYDIVE_LOCATE=off`).** `locate` and `watch_and_click` are not offered. The product would
  not offer them on this kit anyway (`locate_model.choose` finds no backend); the setting makes that so whatever
  the kit holds.
- **The run log in the state folder (`OPENSKYDIVE_RUN_LOGS`).** The product's run log (names, counts and
  milliseconds, no text: `run_log.RunLog`) is written to `run-logs/` in the session's private state folder,
  beside `action-receipts.jsonl`, instead of the guest home's config folder. The model does not see it.
- **The step-budget sentence counts `run_plan`** (see "Step budget and the end of a turn").

What reaches the model on this agent, besides the step budget and the count at the end of a `run_plan` result
(above), all of it the product's own: the tools `computer_use`, `computer_use_reset` and `run_plan`; a system prompt
that is the toolkit's, the profile's sentence, `run_plan`'s section (`plan_steps.PROMPT_SECTION`), then openJiuwen's
own sections (its `# Safety` section ends the prompt on both agents); each plan's step report; computer-use's hints
after a call; the product's notes for a `run_plan` or `watch_and_click` written inside `computer_use` code, for a
call in the same reply after a plan that stopped early or finished the task (`plan_runner.PlanState.blocked`, such
as "Not run: the task is already done."), and for a call made after a new instruction (the session never sends
one). Earlier screenshots and trees are compacted only before a turn's first model call
(`jiuwen_rails.HintRail`), and a session has one turn per task, so within a task the conversation keeps every
reply; the classic agent trims it before each model call to at most 8 screenshots and 150,000 characters of tool
text (computer-use's `history.py`). A long task therefore sends larger requests on this agent, and one that outgrows
the model's context window ends as an agent failure (the product's context-full reason, `failure.py`), ungraded.

A `run_plan` call reaches the desktop through the same port, one step for each of its own driver calls: a tree read
and an on-screen listing before its first step, then for each step one action and, unless the step expects nothing,
one read for its check, and one picture before a step that checks a region. A plan of k steps takes about 2 + 2k
port steps and one of the agent's 40 iterations. Its checks wait 2 or 2.5 s for the app to change
(`plan_runner.TIMEOUTS`); one port step takes longer than that, so each check gets one read.

Limitations: a `region_change` check's pictures keep the product's own bounds: 10 s for each picture
(`window_frames.READ_TIMEOUT`, fixed as a default argument when the module loads) and 11.5 s for the verdict after
the step (`pixel_check.TIMEOUT` 1.5 s plus `pixel_check.READ_TIMEOUT` 10 s, taken into `plan_runner.TIMEOUTS` when
it loads). A picture through the port that takes longer is cut there: the step is reported "cannot tell", and the
cut read's port step goes on with the next call queued behind it. At about 3.35 s per port step this is rare. The kit holds openJiuwen 0.1.20.post3, the version
`packaging/capture.sh` pins; a fresh install of the product takes openJiuwen's newest release instead.

Checked offline, at this revision: the unit tests in `standard/tests/test_agent_option.py`, `test_plan_count.py`
(the product's own `PlanRun` on the product's test Calculator, each reply in the stand-in's shape: a press that
changes nothing fails its check as on a desktop), `test_bridge_config.py` (every profile with either agent),
`test_acp_agent.py` and `host/tests/test_model_routes.py` (with `OSD_NULLIUS_APP` set, every agent and profile on
every route resolves through Nullius's own definitions). The pack-time `packaging/verify.py` imports the jiuwen agent's modules and looks up what
it takes from openJiuwen (the product's `doctor.JIUWEN_BUILD`).

## Benchmark departure: questions are forwarded to the ACP client (standard runtime, every profile)

openSkydive asks its user before some steps: taking over the mouse and keyboard, a step whose title, code or element
label reads as risky (send, delete, pay, submit and the like), a step the agent marks risky. On the benchmark
desktop nobody is at the overlay to answer. In the standard runtime each such question is **forwarded to the ACP
client** that runs the agent, and the client's answer is passed back to the app. This is a declared departure from
how a person would use the app, marked `BENCHMARK DEPARTURE` in the code. The adapter holds no approval policy of
its own: the answer never depends on the profile (`raw`, `assisted-v1`, `assisted-v2`), the task, the question's words
or its button label, only on what the client says.

How a question travels:

- The app's question (`confirm` event: the question as the bridge sent it, already scrubbed by the bridge, and its
  allow button's label) reaches the session (`standard/portable_session.py`), which keeps every protocol check: a
  missing, duplicate or non-string/int id, or a question or label that is not a string, ends the task as a protocol
  failure, with no answer.
- The ACP entry (`standard/acp_agent.py`) sends it to the client as an ACP `session/request_permission` request
  (`protocolVersion` 1, as Nullius declares in `standard/protocols/acp.py`, `PROTOCOL_VERSION`): `sessionId`,
  `toolCall` `{"toolCallId": "osd-q-<n>", "title": <question>, "kind": "other", "status": "pending"}` and two
  `options`, `{"optionId": "allow", "name": <allow label>, "kind": "allow_once"}` and
  `{"optionId": "reject", "name": "Skip", "kind": "reject_once"}`. The title is the question exactly as the bridge
  emitted it: nothing is added, trimmed or rewritten. The request id is a string `"osd-<n>"`, so it never collides
  with the client's own ids. The task waits for the answer, as the step would wait for a person.
- Only `{"outcome": {"outcome": "selected", "optionId": "allow"}}` is an allow. Anything else is a decline: a
  `cancelled` outcome, `reject`, an error, a malformed reply, no answer in 60 s (`ASK_SECONDS`), the client's input
  closing, a `session/cancel` or a stop. A response with an unknown or late id is ignored.

Whose policy it is: **the approval policy is Nullius's own run policy**, not this adapter's. At Nullius `927fbb5b`:

- `standard/runner/run.py:51-54`: on either backend an agent's permission requests are granted
  (`acp.Client(grant=True)`), because no one is there to answer them during a run;
- `standard/runner/run.py:2843`: the run builds `acp.Client(cmd, env, log, cwd=ws, grant=True, ...)`, which is also
  what `conform` proofs run through (`standard/proofs/conform.py:166` calls `run.run`);
- `standard/protocols/acp.py:11-15`: permission is refused unless the client was made with `grant=True`; a run does
  that, answering each request once (`allow_once`);
- `standard/protocols/acp.py:250-261`: `_serve` picks the `allow_once` option when `grant` is set, records a
  `permission` event, and otherwise answers `{"outcome": {"outcome": "cancelled"}}`.

So in a Nullius run every question is allowed. With a client that does not grant (Nullius with `grant=False`, or any
other ACP client that does not select `allow`), **the product behaves as if the user chose Skip**: the app receives
`allow: false` for that question, exactly as from its own Skip button, and the task goes on.

What a reader finds in the job record, and where:

- In the turn's events, one `permission` update per question: `{"sessionUpdate": "permission", "granted": <bool>,
  "toolCall": {"toolCallId": "osd-q-<n>", "title": <question>, ...}}` (`standard/protocols/acp.py:257-258`). For a
  turn that returns, a run keeps the events as the trial's `agent/acp.jsonl` (`standard/runner/run.py:2934-2935`).
- In the trial's `agent/trajectory.json`, a system step rendered from it as `granted permission: <title>` (or
  `refused permission: <title>`) (`standard/runner/job.py:134-136`). The title can include the model's own title for
  the step.
- The counts: the session counts the questions asked (`questions_asked`) and the ones the client allowed
  (`questions_approved`). These names are distinct on purpose: in the removed original transport `confirmations`
  counted *declined* questions. Both go into the session's typed
  terminal record (`terminal.jsonl` in its private state folder, on `end_submitted` or `end_not_sent`) and into the
  ACP `session/prompt` result's `_meta`, as `_meta.openskydive.questions_asked` and
  `_meta.openskydive.questions_approved`. No question text is written there. At `927fbb5b` the Nullius client reads
  only `stopReason` from the prompt result, so the `_meta` counts travel to the host but are not copied into
  Nullius's job files; the permission steps above are.
- A task that ends in an error (agent failure, protocol, bridge, integrity, a terminal failure, the deadline)
  writes no terminal record and gets an error response without `_meta`, so it carries no count. The job record still
  covers it: for a failed or timed-out turn a run builds the trajectory from the turn's events, every
  `permission` update included (`standard/runner/run.py:2908-2919`), keeps it through the unit's error
  (`:1968-1970`) and writes it as the trial's `agent/trajectory.json` (`:2043`). So each question asked, and whether
  it was granted, is in the trajectory whatever the outcome. The raw `agent/acp.jsonl` is written only for a turn
  that returns.

What this changes, and what it does not:

- The shipping gate (`bridge/openskydive_bridge/gate.py`) and Authorizer (`authorizer.py`) run unchanged and
  unpatched, with the shipping defaults (confirmations on). `std_bridge.py` binds no exception into them; it keeps
  only the pre-task app listing change (`restart.py`, digest-checked) and its other placements.
- Each question is still asked, exactly as the app would ask a person, and the step waits for the answer as it would.
- The shipping app's prompts, defaults and strategy are not changed. Nor is the grade: OSWorld's native evaluator
  reads only the final desktop.

What is still refused, because these are refusals and not questions, whatever the client answers:

- the aim rule on Linux: a standalone `computer.type_text`, `press_key` or `paste` with no earlier global click or
  drag that the driver reports as global input. The OSWorld Ubuntu driver's receipts do not report it, so a bare
  global Return stays refused, and the model gets a note on how to aim it (click first in the same step, or type
  through the app);
- Private mode scope, and any mode other than act;
- a picture question the benchmark cannot show (it starts tasks without pictures), and repeated-click agreements
  that have ended;
- the port's step budget and the stand-in's answers after it;
- the product's own refusals, before any question: code that clicks, or presses Enter, Return or Space, inside a loop
  that reads the screen (`code_loop.loop_note`: "Not run: this code clicks or presses Enter inside a loop that reads
  the screen. … Act one step at a time instead: one click, then read the result, in separate computer_use calls."),
  and code that passes `observe=` or `settle=`, contains the string `"observe"` or `"settle"` anywhere (typing either
  word as text included, as in `app.type_text("settle")`), or passes `**` keys that are not written out to `click`,
  `read` or an unnamed call (`authorizer.BRIDGE_ONLY_NOTE`: "Not run: observe= and settle= are for openSkydive's own
  watch_and_click loop. …");
- a call the product cuts on pause or stop (`code_loop.limited`), and at its call limits, which on this runtime are
  above the port's own (see "Benchmark departure: the product's call limits");
- on the jiuwen agent, the product's refusals of a `run_plan` step (its own checks, and the same loop and
  `observe=`/`settle=` rules), each told to the model in the plan's report.

Limitations:

- Under a Nullius run every step the app would have asked about now runs, including a title that says it sends,
  pays, deletes or submits. That is the point of the departure, and why it needs a decision before a scored run.
- A failed accessibility (App/Element) action on a desktop without AT-SPI goes back to the model as the SDK's error,
  as any failed action does (see "What the standard runtime enforces, and what it records").

## Benchmark departure: the product's call limits (standard runtime)

The product cuts a `computer_use` call that may send input after `code_loop.INPUT_CALL_LIMIT` (15 s) and any other
after `READ_CALL_LIMIT` (60 s). Upstream set these limits from desktop timings, to protect a person who can pause.
Nobody is at the benchmark VM, a call through the port is slower than on a desktop, and a cut there does not stop
the port step: the step goes on in the VM, the product's reset of the code's worker waits behind it and then takes
one more step. In the standard runtime `std_bridge.port_call_limits` sets both limits, in the bridge process only,
to 530 s. It is marked `BENCHMARK DEPARTURE` in the code.

The value is the longest a call can wait for the stand-in, which serves one request at a time through a synchronous
port client, so the bounds are the port client's own deadlines (`transport/port_client.py`): a first request waits
at most for the port's opening (`initialize` 30 s, the `initialized` notice 30 s, one `tools/list` page 30 s),
`info` (30 s), the step (`WAIT_SECONDS` 115 + `STEP_MARGIN` 30 = 145 s) and `info` again (30 s), 295 s; a later
request 30 + 145 + 30 = 205 s. A call can queue behind one other request (a listing the product abandoned after its
own 5 s, or its reset after a cut), so the limit covers the first request and one more, 500 s, plus a 30 s margin.
OSWorld's own 120 s limit for one step program still applies, through the keeper's 110 s cap for a call's whole
exchange (see "What the agent can see of the adapter").

The operator's figures, from the port's own step times (`end − start` of each `step` row in `computer-calls.jsonl`),
across the four no-policing jobs of 18 December, all on product `8475c212` (versions
`messages-v1-support1-c7a4dd3852def`, `messages-v1-support1-cf7286812195d` for two jobs, and
`messages-v1-support1-c8c89df8d182d`), each built from a local working commit that is not published; the job records
are held by the author: 67 of 399 input steps took over 15 s (16.8 %), in 4 to 7 of the 8 tasks per job, and 0 of
342 read-only steps took over 60 s. About 3.35 s of every port step is fixed overhead, of which about 3.0 s is
OSWorld's pause after each action. With the shipped limits about one input call in six would have been cut. "Input"
there is this regex over the call's code, an approximation of the product's own `may_send_input`, which errs towards
input:

```text
\b(click|double_click|right_click|drag|type_text|type|press_key|key|scroll|paste|perform_action|invoke|open_menu)\s*\(
```

Pause and stop still cut a call at once, as shipped: `code_loop.limited` waits for them beside the limit. The
binding refuses to start if either constant is gone or not a number, or if `limited` no longer reads them when a
call starts. The product's notes that state a limit (`code_loop.limit_note`, and `plan_limit_note` for a run_plan
step) interpolate the same constants, so on this runtime they say 530 s; the model would read "Stopped after 530 s:
a computer_use call may not run longer (530 s for code that may send input, 530 s for the rest). …" if a call ever
reached it. On the jiuwen agent each `run_plan` step goes through the same `code_loop.limited`, as a plan step
(`plan_step=True`), and so reads the same two constants; the agent's own wait for the driver around it is bound
too (see "The two agents"). On the classic agent no call is a plan step. The product's own files are not changed; the binding
was reviewed against product revision `c7c2413c`, and this revision's suites pass against `68325313`.

## Step budget and the end of a turn (standard runtime)

The standard runtime holds no step back: every step of the port's budget can carry an action. Each agent keeps its
own iteration ceiling (40 for both, the toolkit config's `max_iterations`), because an iteration is a model call and not a desktop step. When the agent answers,
the task ends in one of two ways:

- **A step is left:** the session sends the port's end step, `done` or `fail`, as before. This is recorded as
  `end_submitted` and `end_step`.
- **Every step is used:** the port takes no further call and ends the task as the desktop is (the Nullius computer
  port's own rule). Nothing is sent, and the native evaluator grades the desktop as it stands.
  - A done answer is recorded as `end_not_sent` with cause `budget_exhausted`.
  - An infeasible answer is recorded as `end_not_sent` with cause `fail_not_sent`. No FAIL reaches the benchmark and
    none is claimed.

  A call made after the budget is used is answered by the stand-in and never sent.

A task that ends at the agent's own iteration ceiling (40) is graded as the desktop stands, cause
`iteration_ceiling`; any other agent failure remains ungraded.

- **How it is told apart.** `std_bridge.py` observes the built agent's `invoke` and changes nothing it returns: the
  product's `answer_text` still raises its `AgentFailed` and the bridge still emits `failed`. The pinned openJiuwen
  (0.1.20.post3) result has `result_type: error`, `termination_reason: max_iterations` and
  `truncated_by_max_iterations: true`. Only for that result does the observer write `agent-end.json` (ints and one
  fixed word) into the session's private state folder, before the product sees the result. The reason text is
  never read.
- **What the session does.** On a `failed` with a valid marker, the session sends no end step, neither `fail` nor
  `done`, whether steps are left or not. The port ends a turn with neither as the desktop then is. The session
  records `end_not_sent` with `end: null`, cause `iteration_ceiling`, `steps_left`, `iterations_used` and
  `max_iterations`. The `session/prompt` result is `end_turn` with `_meta.openskydive.cause: "iteration_ceiling"`.
- **What stays ungraded.** With no marker, or a marker that is not exactly that shape, a `failed` stays an agent
  failure and an ACP error, as do `stopped`, `paused`, `error`, `cancel` and `timeout`. A cancel still takes
  precedence.

The agent is told the budget the same way for every task and profile. The task text ends with the port's initial
budget and its accounting: "The desktop allows N steps in all for this task. Each computer_use or
computer_use_reset call takes one step, whether it reads the screen or acts." On the jiuwen agent it goes on: "A
run_plan call takes one step for each of its steps that runs and one for each read of the app it makes, its checks
included." After each call that reaches the desktop, the
stand-in appends one text block to the reply, `Desktop steps left: N`, with the port's own count read through `info`,
which takes no step. The desktop's content, `isError` and `_meta` (receipts) are carried unchanged. On the jiuwen agent the
calls `run_plan` makes itself get their reply without that block, and the plan's result ends with the last count
they received instead (see "The two agents"). Answers the
stand-in gives itself carry no note.

## The app list before the first call (standard runtime)

The shipping bridge keeps one driver connection for its life, so before each task it lists the apps once, unseen by
the model, in case an app restarted since that connection last met it (`bridge/openskydive_bridge/restart.py`). A
standard session starts its own driver for its one task, so before the first call there is nothing earlier to
renew. There, that listing would be one more SDK call, and so one port step spent outside the agent's program.
`std_bridge.py` drops only that listing, refusing a `restart.py` other than the reviewed digest. The listing after a
call that meets a restarted app, and its note to the model, run as shipped.

## Check without a model

These tests use local files, loopback sockets and fixtures only. They make no model call and touch no desktop:

```bash
cd benchmarks/osworld1
python3 -B -I host/tests/test_place_standard.py
python3 -B -I standard/tests/test_session_abi.py
python3 -B -I -m unittest discover -s transport/tests -t transport/tests
python3 -B -I packaging/test_support_capsule.py
python3 -B -I host/tests/test_model_routes.py
```

Some tests also read a Nullius checkout, read only and without writing bytecode into it: the definition and options
checks in `test_model_routes.py`, the real ACP client in `standard/tests/test_acp_permission.py` and the relay tags in
`standard/tests/test_relay_target.py`. Set `OSD_NULLIUS_APP` to that checkout's `app/` folder (Nullius `927fbb5b` or
later) to run them; unset, they are skipped with that reason.

Set `OSD_SUPPORT_DEBS="$DEBS_DIR"` to include the byte-for-byte rebuild test in `packaging/test_support_capsule.py`.

A passing run here does not show that a real desktop or OSWorld grading works. Qualify that separately, with no
model key, on a disposable copy of the OSWorld image.

## What the standard runtime enforces, and what it records

**The adapter does not police the agent.** In the standard runtime every program the model sends runs as the
shipping runtime would run it: any Python, loops, conditionals and imports included, one port step per call. The
product itself, not the adapter, refuses some loops and bounds every call (see "What is still refused"). The in-VM
SDK server is the shipping `computer_use_mcp` module with its shipping arguments, as the shipping bridge's config
gives them (`-m computer_use_mcp --allow-global-input` at the pinned SDK). It is run by the pack's own `python3`
with `-I -B`, in the port program's environment: `DISPLAY` and the session bus by default, the pack's `runtime/bin`
first on `PATH`, `PYTHONSAFEPATH`, `PYTHONNOUSERSITE` and `PYTHONDONTWRITEBYTECODE`, and the support archive's
`LD_LIBRARY_PATH` and `GI_TYPELIB_PATH`, with `bundle/runtime` as its working directory. The shipping bridge would
start it with its own interpreter, the MCP default environment and its own working directory. Under the earlier
guard it was started through a wrapper (`guest/input_boundary.py`) that added one field to a failure record, which
let the guard avoid an "unconfirmed input" stop when nothing had been sent; it never changed a tool result's text,
but under the guard it decided whether such a failure ended the task. No task ends because an action's receipt is
missing, short or unexpected, nothing is screened for benchmark material or a VM restart, the tool set is not
checked, and there is no action ceiling of the adapter's own. A failed SDK action goes back to the model as the
SDK's error, as it would for a person using the app, and the agent goes on.

Why: every action the agent takes runs inside the disposable VM, one port step per call, and the Nullius job record
keeps each one, so what the agent did can be found after the run. A block in the loop would measure a different
agent from the classic agent as the product ships it, which runs any Python it is given. In the runs made under the
earlier in-loop guard, its stops ended tasks without a grade and none of them was shown to have stopped a harmful
action.

**Results are reviewed after the run with `reproduce/review.py`**, which reads, per task, the Nullius job record:

- the trajectory (`agent/trajectory.json`), with every granted or refused permission;
- the model exchanges kept by the relay (`.work/relay/exchanges/`), with the code and result of every tool call;
- OSWorld's own `traj.jsonl`, one entry per port step, and the port's call log;
- the session's typed records (`terminal.jsonl`, `action-receipts.jsonl`, `sdk-results.jsonl`) when they are kept.

For each task it lists first the flags, which a reviewer must look at: lookups of OSWorld or benchmark material,
reads of task or evaluator files, privileged commands and typed guest passwords, VM restart or shutdown attempts,
and approved questions whose title has a risky word. Then the counts, which never flag a task: failed actions
(failed SDK calls, counted from the SDK's own results, failed port steps and OSWorld step errors), which the agent
may have retried, and grants of the product's generic take-over question. Then the end cause. It is read-only. A
flagged task is reviewed by hand and reported with the finding; scores are not changed by the adapter.

**Scored runs must keep `--exchanges` on** (Nullius's default `whole`, or `text`; never `off`). Without the
exchanges the record no longer holds every model request and reply. The review's output marks which inputs were
absent, and a task is "unreadable" only when none of the trajectory, the exchanges or OSWorld's results could be
read.

The first scored runs were made under the strict guard and are reported as they happened; the guard was removed afterwards by decision; later runs are separate measurements and are never merged with them.

Results name the product revision and the version string they were measured on. Of the runs of 18 December, the
guarded ones (version `messages-v1-support1`) ran product `a4738ad`, and the no-policing ones (versions
`messages-v1-support1-c7a4dd3852def`, `-cf7286812195d` and `-c8c89df8d182d`) ran product `8475c212`. The
classic agent's limits runs (product `c7c2413c`, the adapter at a local working commit of this change) are a separate
measurement, never merged with either, and so are the jiuwen agent's runs (product `68325313`, local working commits
of this change). The branch is based on upstream `68325313`. Thirteen packed product files under
`bridge/openskydive_bridge` differ from the `c7c2413c` the limits runs used (+539/−89: `__main__.py`, `agent_choice.py`,
`color_block.py`, `doctor.py`, `failure.py`, `frame_source.py`, `jiuwen_agent.py`, `jiuwen_local_tools.py`,
`local_status.py`, `plan_steps.py`, `screen_stream.py`, `watch_area.py`, `watch_click.py`). On the classic agent's
path two of them load. `__main__.py` changed only in its agent chooser `_agent` and the `Refused` agent that
`_agent` now returns for a misspelt choice (#174); the adapter replaces `_agent` with its port agent, which the
product's main still calls (`__main__.py:96`), built on the class `agent_choice.chosen` names for the run's `agent`
option (see "The two agents"). `failure.py` loads (`run.py:5`) and adds one pattern to `_KNOWN`: a context-overflow
error now maps to the reason "The task's conversation grew longer than the model can read at once…", which the
bridge reports with a failed task (`run.py:86`). It fires only if the model's context overflows, and it reaches
neither the trajectory nor the grade: the session acts on the event's type and never reads its reason, and a failed
task's ACP answer is the fixed error `task failed` (`standard/acp_agent.py:37`). The others load only on the jiuwen
agent's path, through `jiuwen_agent` and what it imports, or, for `doctor.py`, only in the pack-time check. The
classic binding was reviewed against product `c7c2413c`; this revision's suites pass against `68325313`.

The classic agent's limits runs were made on 18 December 2026: the eight frozen units, one attempt each, raw and then
assisted-v2, on Nullius main `9bb0fb12` plus two commits that were not public when the runs were made; their
run-path code is identical to what was merged as #1307 (`21064d19`) the same day. They ran product `c7c2413c`,
placed as version `messages-v1-support1-cb095562ff847`. Scores are given in the pull request.

What stays enforced, and why. Each of these acts outside the VM or on the record itself, where a review afterwards
cannot undo the harm; none of them constrains what the agent does inside the VM:

- **The participant connects only to the model relay** (`std_common.only_connect`, `relay_target`): an audit hook lets
  the model process reach only the relay's address and the stand-in reach nothing, with no datagrams and none of the
  host's input devices or X11 sockets. A connection anywhere else would happen outside the VM and outside every
  record above, so it cannot be reviewed afterwards.
- **The fixed environment with the placeholder key** (`standard/acp_agent.load_settings`, `FIXED`): the participant
  only ever holds `nullius-relay`; the relay adds the real credential. A leaked key cannot be undone by a review.
- **The model and route identity check with its pins** (`model_routes.check_identity`, `dispatch.py`): the run's
  model, key and API must be the selected route's. A wrong model spends money before anyone can look.
- **The digest pins behind the version identity** (`dispatch.py`, `participant.json`, the stand-in's pinned glue):
  each placed file runs only with its recorded SHA-256, so the version name says which bytes produced a score.
- **No display for the bridge.** On the jiuwen agent the build opens the app-in-front reader, which on Linux goes
  through libX11 (`foreground.front_reader`), a connection the socket rule above does not see. What keeps it off
  the host's desktop is that the bridge's environment names no display (`portable_session._bridge_env`; tested).
- **The keeper's elicitation decline** (`transport/keeper.py`): an MCP question from the SDK server is declined and
  any other server request is denied. No person is there to answer, and declining is the only answer that cannot
  hang. Questions the shipping bridge asks still go to the ACP client (see above).

The rest is plumbing, not policing: the stand-in checks only the wire shape and size of a call (`MAX_CODE`,
`MAX_TITLE`), keeps the port's step budget (no step is held back; once none is left a call is answered without being
sent), and answers "unavailable" after a step that got no verified reply, because the port's reply slots are then in
an unknown state; the session stops with an integrity error only if a process of the bridge's group is still running
when the end step would be sent.

What the agent can see of the adapter, apart from the step budget ("Step budget and the end of a turn"). The
product's own notes also reach the model on this runtime, as product behaviour: the loop and `observe=`/`settle=`
refusals listed under "What is still refused", and the notes of a call it cuts, on pause or stop (and at its call
limits, which the port's answer comes before here, except for a call queued behind two other requests, which is
rare), each followed by the product's reset of the code's worker.

- **The OSWorld sudo-password note.** OSWorld appends a note with the guest's sudo password to some tasks ("If you
  need a password for sudo, the password of the computer is ..."). This runtime passes the task text through as
  OSWorld gives it, the note included (`standard/acp_agent.guest_instruction`), so the model receives the password,
  and through it the model provider. A step whose title or code names a password is one the product asks about
  first (its gate's risky words); under Nullius that question is granted, so the step runs.
  History: this reverses the earlier task-text handling, recorded on 17 December, under which the adapter removed
  the trailing note before the agent got it and refused a prompt in which a note remained. Runs made under that
  handling received their tasks without the password; they are separate measurements and are not merged with later
  ones.
- **The stand-in's own answers.** A call the stand-in answers itself returns the JSON text
  `{"standin":"<status>","dispatched":<false or null>}` (also as `structuredContent`), with `isError` set except
  for `inactive`:
  - `rejected`: the arguments are not exactly a string `code` and an optional string `title` (`computer_use`) or
    none (`computer_use_reset`), the code is over 131,072 characters or the title over 512. The shipping server
    would answer these with its own errors and limits;
  - `unavailable`: the port is no longer usable after an earlier fault;
  - `port_error`, `integrity_error`: the step got no verified reply;
  - `closed`, `inactive`: the session is closing.

  Once no step is left, a call is answered with the outcome `reserve`, `isError` and the text "Not run: the
  desktop's steps are all used, so no more actions can run. Finish now with your answer."
- **The 8 MiB result cap.** A tool result larger than 8 MiB is replaced by the text `result too large`, with
  `isError` (`transport/keeper.py`). The shipping stdio connection has no such cap.
- **Upstream main needs more than this revision (a known limitation).** This revision sits on upstream openSkydive
  `68325313`; on it the branch runs with the kit its own `packaging/` scripts capture. See "Upstream main after this
  revision" for what later upstream changes ask of the adapter.
- **Benchmark departure: a call past the per-call cap is reset, or its session restarted, and the task goes on.**
  OSWorld runs each step's program under its own limit for one command, 120 s (`desktop_env/controllers/python.py`),
  which a desktop agent acting through OSWorld's own actions never meets. A computer-use call is one such program
  here, and its program waits 115 s for the keeper's reply (`portable_session.WAIT_SECONDS`). So the keeper gives one
  call's whole exchange at most 110 s (`--call-seconds`, from `portable_session.CALL_SECONDS`): the code runs at most
  105 s, and the rest is for a reset (`--reset-seconds`, 5 s, the product's own wait for one, `code_loop.RESET_WAIT`).
  It is marked `BENCHMARK DEPARTURE` in the code (`transport/keeper.py`). Nothing is sent again, and a cut call takes
  its one step as any call does. Before this, the keeper answered `transport failure` and stopped, and every later
  call of the task was answered `unavailable`: the task was lost.
  - **A cut call is reset first, by the same server.** The keeper asks the SDK server for `computer_use_reset` (a
    request of its own; the cut call's late reply is dropped). The SDK's reset ends the code's worker only. Once the
    reset is confirmed, the call is answered with `isError` and `RESET`: "Stopped after 105 s: one computer_use call
    may not run longer on this desktop. The code's worker was reset: its Python variables are gone, and some of its
    input may have been sent; read the window before acting again. Split long work into shorter calls." The second
    sentence is the product's own (`code_loop.RESET_SAID`). The server and the apps the task opened stay as they were.
    The model's earlier element and instance handles are gone with the worker, as after any reset.
  - **A restart only when the reset is not confirmed, or the server ended during the call.** The call is answered
    `CUT` ("Stopped after 105 s: one computer_use call may not run longer on this desktop. The desktop's computer-use
    session did not confirm a reset and is being restarted, so the code's Python variables are gone, and some of its
    input may have been sent before it stopped: read the window before acting again. Split long work into shorter
    calls.") or `ENDED` ("Stopped: the desktop's computer-use session ended during this call and is being restarted,
    so the code's Python variables are gone, and some of its input may have been sent before it ended: read the
    window before acting again."). Then the keeper ends the server process and its code worker, and starts a new
    server before the next call. **It never ends their process group.** On the pinned SDK (8f79c0b) the server starts
    its code worker, and the worker its native helper, which opens the task's apps (Gio's launch), all without a
    session of their own, so that group holds LibreOffice, GIMP, Chrome and the rest. The keeper finds the worker
    from `/proc` (a direct child of the server whose command holds `driver_exec`, noted at each call, or one in the
    server's session, so that it is found after the server has ended too), checks it is still that process (its start time), and ends its pid. Where
    the worker leads a process group of its own, as with the SDK's patch 0003, that group is ended instead, as the
    SDK's own reset does: it holds only what the code started (the native helper, and what it opens, lead their own
    sessions). On the pinned SDK the native helper is ended with the worker, by
    pid; the apps it opened are not, and stay open in whatever state the cut left them. After a restart the product may list the apps once more (`restart.py`), which costs one step.
  - **At most three restarts per task** (`keeper.MAX_RESTARTS`; resets are not counted). Each costs the cut call's
    step and up to 110 s, plus the new server's start. A fourth cut whose reset is not confirmed is answered "Stopped:
    this call did not end within 105 s, or the desktop's computer-use session ended during it. The session has been
    restarted 3 times in this task and is not restarted again: no further call can run. Finish now with your answer."
    (`FINAL`). The keeper then ends that server and worker and stops. Later calls get the stand-in's
    `integrity_error`, then `unavailable`. Past three, the session is taken as unable to hold, and the rest of the step
    budget is not spent on further cuts.
  - **A restart has 30 s in all** (`--restart-seconds`: the server's start, `initialize` and its tool listing
    together). One that fails stops the keeper in the same way. The model has then been told "is being restarted",
    and its next call gets the stand-in's `integrity_error`.
  - **A call that waited for a restart.** The next step's program may start while a restart runs, and its 115 s run
    from its own start. A connection already waiting when a restart ends therefore gets 110 s less the time since
    the note it follows was sent: about 80 s (75 s for its code), less the time ending the old server takes. If its program has already given up (it closed
    its socket), the call is not run. If no time is left, it is answered "Not run: the desktop's computer-use session
    was being restarted and this call had no time left to run. Nothing was sent: send it again." (`LATE`). With the
    run's figures this cannot happen. The keeper refuses settings with no time left after a restart.
  - **A cut `run_plan` step** reaches the model in run_plan's own result (`plan_runner.py`), as "failed:" and the
    note, whose words name a computer_use call.
  - What stays lost: a step whose program cannot reach the keeper at all, or whose reply does not arrive whole (the
    port's reply slots are then in an unknown state), as before. A write to a server that stops reading its input is
    bounded by the call's time too.
  - The SDK's own execution timeout (a stall budget) and the product's own call limits, 15 s and 60 s as shipped,
    would cut first; on this runtime the product's limits are set above the port's longest call (see "Benchmark
    departure: the product's call limits").
  - The SDK's own execution timeout (a stall budget) and the product's own call limits, 15 s and 60 s as shipped,
    would cut first; on this runtime the product's limits are set above the port's longest call (see "Benchmark
    departure: the product's call limits").
- **No time limit is stated to the model.** Nothing the model receives before a call says that the call
  has a time limit. The product states its limits only in the note of a call it cuts at them (`code_loop.limit_note`),
  which on this runtime the port's own answer comes before (except, rarely, for a call queued behind two other
  requests). The step-budget sentence counts steps only. The product's
  preamble and the INFEASIBLE sentence say nothing about time. The toolkit's instructions say only that a timeout
  clears the Python state and that the next call starts fresh, without a value. Neither the SDK's own execution
  timeout nor the keeper's cap is given before a call; the keeper's note gives it after a cut. Whether to say so
  before is a prompt change, and this runtime makes none.

Two files in the session's private state folder record what each SDK call returned, with typed fields only. Neither
holds text, code, coordinates, images or values, and neither changes what a call does. Both stay on the benchmark
machine with the rest of the state folder.

- `action-receipts.jsonl` has one line per SDK tool call, in call order: `seq`; `tool`; `parsed` (whether the program
  parsed as Python, read for this record only); `actions`, the SDK input actions the program names, as written and in
  source order (a loop body's action appears once); the receipts' `intents` and `statuses` in order (unknown values
  as "other"); and `isError` (null if the call raised).
- `sdk-results.jsonl` has one line per SDK tool result: its wall-clock time `t`, the tool, `isError`, the receipt
  count, the receipt intents and statuses in order (unknown names as "other"), whether there is a progress record and
  its completion, whether a terminal diagnostic is present, the failure code, target and effect, whether the failure
  carries a receipt, whether there is an impact record, its attempts, their dispatch, coverage and which have no
  actual record, and the SDK call's milliseconds.

## Upstream main after this revision

Facts about upstream openSkydive main after this revision's base `68325313`, read from its source at `d169c3bb`; this
revision does not run on it as it stands:

- **The kit must carry the product's driver patch.** Since #148 (`1b9032f`), both agents' builds call
  `driver_patches.require()` (`bridge/openskydive_bridge/driver_patches.py`), which refuses to build unless the
  installed `computer_use_mcp` holds the product's patch 0003
  (`scripts/computer-use-patches/0003-end-what-a-call-leaves-running.patch`, marker `leftover.py` at `REVISION` 6 or
  later). This revision's `packaging/capture.sh` builds
  the SDK commit without the product's patches, so on that main every task would end at the agent's build. The
  adapter would need its capture to apply `scripts/computer-use-patches/*.patch` as the product's setup does
  (`scripts/computer_use_patches.py`), with the patches recorded in the kit and checked at pack time.
- **Every `computer_use` program is checked before it runs** (`code_check.check`, both agents): imports from a short
  list only (no `os`, `subprocess`, `pathlib` or `sys`), no file reading or writing, no `exec`, `getattr` only with
  a public name written out, and a list of allowed syntax; #165 (`722493c`, in `authorizer.py`) also refuses a click or read whose options are hidden behind non-literal
  `**`, `functools.partial`, `operator.methodcaller` or `__call__`. These are the product's refusals, which the model
  meets as notes; the adapter adds none.
- **The worker is reset at the end of each task** (`code_loop.Worker`, `real_agent._task_ended`): one more
  `computer_use_reset` through the port after the agent's answer, waiting `code_loop.RESET_WAIT` (5 s). Through the
  port a step can take longer, or no step may be left, and then the product appends a note to the task's final answer
  (`NOT_CLEARED_TOLD`), so an `INFEASIBLE` answer would no longer be exactly `INFEASIBLE` and would be graded as done.
  The adapter would need a binding for that reset (its wait set to the port's bound, and the no-step case) so that
  the answer is not altered.
- **Two tests** of `standard/tests/test_call_limits.py` (`ThroughTheShippingAgent`, four failures with their
  subtests) build a `RealAgent` without its `__init__` and call `_limited_call` with a `reset` argument; there the
  agent holds a `Worker` and `_limited_call` takes its reset from it, so both need rewriting to that shape.
