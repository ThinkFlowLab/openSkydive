# Reproducing OSWorld1 with openSkydive (operator guide)

**Scope.** Reading finished jobs: scores with Nullius's own `runs show` and `compare`, and the post-run review with `review.py`. The live commands, placement through to the raw and assisted-v2 runs, are in `../README.md`, "Run it on stock Nullius", and what has and has not been exercised is in that README's own section. The original stock transport this guide once described (`--option transport=stock`) was removed. Nothing here applies a policy automatically, and it adds no task IDs.

## What has been checked
- With the Nullius `927fbb5b` CLI, `provider=custom` delivered Messages requests to a loopback endpoint, an offline dummy server that answered HTTP 200. This route is separate from the native `anthropic` provider, which uses a fixed endpoint. Keep results from the two routes apart.
- With the Nullius `927fbb5b` CLI, `--exchanges off` stops only full exchange logging. Prompt and reply previews are still written.

## Pins and prerequisites
- Nullius: the measured runs used Nullius main `9bb0fb12` plus two commits that were not public when the runs were made; their run-path code is identical to what was merged as #1307 (`21064d19`) the same day. Public main `67dc0a8e` was checked offline (the run lines parse and this adapter's suites pass against it), and a two-task run of a stranger's build ran on it (`../README.md`, "What has and has not been exercised"). Nullius `927fbb5b` or later is needed for the checks above; `runs show` and `compare` as described below are those of Nullius `67dc0a8e`. OSWorld `044bc33901cb893808e3f91ebc9a17ed8e54b44c` (official `test_nogdrive`). openSkydive: the commit you check out, build the pack from and place (pass it as `--app-commit`; see `../README.md`).
- OSWorld's own VM image, which Nullius's OSWorld1 driver downloads on the first run (about 25 GB). Treat it as disposable.
- The official benchmark and evaluator, unchanged, from clean installs as shipped. Do not patch the CLI.
- A cumulative spend limit on the provider key that the Nullius relay uses, set with your provider, covering the whole run, including retries and calls of unknown cost. The participant holds only a placeholder; the relay adds the real key.
- Your own provider credits, used only when authorized. Never put a credential into the guest or into production logs.
- OSWorld's guest password note is passed through to the agent with the task text, as OSWorld gives it (`standard/acp_agent.guest_instruction`), so it reaches the model provider and the relay's records, previews included (`--exchanges off` does not stop previews). It is OSWorld's public guest password for a disposable VM, not a credential of yours.

## Units file
List unique task IDs from the pinned `test_nogdrive` catalogue, one per line. Convert to LF line endings before the run. Use the same file for both profiles.
```bash
sed -i 's/\r$//' units.txt    # preparation, before the run only
sort units.txt | uniq -d      # must print nothing
sha256sum units.txt           # hashes the exact bytes; record it
```
The recorded SHA256 covers the exact file bytes. Verify against that exact file, and never strip CR as part of hashing.

This folder ships one such file, `frozen-eight.units` (eight units, LF), SHA256 `44056971ccac172e52bd2533ff4839fed04949b9b923a3c557f939abf42f979b`.

## Scores: Nullius's own record
Nullius records each job's result and shows it; this folder adds no score reader. From the root of the Nullius checkout, with `PYTHONPATH=app` and the same `NULLIUS_HOME` as the run:

```bash
python3 -B -m nullius runs show ROOT JOB_ID [--json]          # one job: outcomes, mean score, cost, one line per trial
python3 -B -m nullius runs show ROOT JOB_ID TRIAL [--json]    # one trial: usage, time per phase, calls, end
python3 -B -m nullius compare ROOT JOB_ID JOB_ID [--matched] [--json]   # one column per job, one row per task
```
- **ROOT** is the folder that holds the jobs (the run's `--jobs`); `compare` takes jobs under one ROOT.
- **What they give:** per trial its `score`, `outcome` (scored, infra, agent_error, cancelled, spending_cap, …), `ended_by`, `cost_usd`, token counts, durations and its number of model calls (`latency.duration.n` in `--json`); per job `mean_score` over the trials scored and over the planned tasks, `counts`, and `budget` (`max_usd`, `spent_usd`, `stopped`, `cut_off`, `not_run`). A job started with `run --start-with` and continued by `rerun` is shown as "started on some of its plan: N of M planned tasks run". The job's own `result.json` holds the same totals (`standard.mean_score`, `scored`, `budget.spent_total_usd` across a run and its reruns).
- **Not given by them, read elsewhere:** the 40-call ceiling as an end cause (`ended_by` says `agent`; the session's `terminal.jsonl` records `cause: iteration_ceiling`, and `review.py` prints it as the end cause), and a table for part of a job (neither command takes a units file: filter `--json` by the units you need).
- A native 0 stays 0; a trial with no score is not a 0.

## Post-run review
`python3 -I benchmarks/osworld1/reproduce/review.py path/to/job [--json]` reads each trial's trajectory, the relay's exchanges, OSWorld's `traj.jsonl`, the port's call log and the session's `terminal.jsonl` and receipt records, read-only. For each task it lists first the flags, which a reviewer must look at: lookups of OSWorld or benchmark material (repository, the task's own UUID, answers), reads of task or evaluator files, privileged commands and a typed guest password, VM restart or shutdown attempts, and approved questions whose title has a risky word. Lookups and task files are matched only in what the agent did (tool-call code, typed text, and the results of calls that asked for content), never in the model's reasoning or prose. Then the counts, which never flag a task: the agent's own failed SDK actions, which it may have retried (counted from the SDK's own `sdk-results.jsonl`); calls the port refused or could not take, apart from those; calls the keeper cut at its limit or saw the desktop's computer-use session end under, answered with its fixed note (`transport/keeper.py` `RESET`, `CUT`, `ENDED`, `FINAL`, `LATE`; rules `reset`: the code's worker reset by the same server, `cut` and `ended`: the session restarted, `final`: no restart left, `late`: a call that came during a restart with no time left, not run) (`session_restarts`, matched on each note's opening words at the start of the call's tool result, or after `failed: ` in a `run_plan` report; the keeper's older `transport failure` stays a port fault); grants of the generic take-over question; and calls that run processes, touch files or use the network from Python inside the VM, each with its first example. Then the end cause, and one summary line per task. Each place names its record: a trajectory step, a model call (the relay's call number) or an SDK call. On the jiuwen agent a `run_plan` call is read as the code its steps run (its first read of the app, then each step's click, typed text, key or scroll, as `plan_steps` writes them), so typed text and lookups inside a plan are found in the trajectory and the exchanges as well as in OSWorld's record; its result, which shows the app's tree, is read as content, without the steps' titles. An SDK call is tied to the model call that made it, `model call n run_plan` for a plan's own calls, except, in a task with two or more plans, for the calls between the first and the last plan. The session-end `computer_use_reset`, which the stand-in answers itself without a port step (`sdk-results.jsonl`: `isError` false, nothing dispatched), is not counted as `port_unavailable`; the task's notes say so once. The jiuwen agent's run log in the state folder is read only for its number of `run_plan` calls, which a note gives when the exchanges are absent. It is a list to start from, not a verdict: a person still reviews every task. It cannot see effects inside a multi-action program beyond what the SDK reported, pictures, or anything outside the VM's port steps. A task run with `--exchanges off` has only its trajectory (results cut at 8000 characters) and OSWorld's record to read, and the output marks it.
