# MiniCPM-o 5.5 on your Mac (experimental)

[MiniCPM-o 5.5](https://huggingface.co/openbmb/MiniCPM-o-5_5) can choose the agent's actions, with no cloud model. **It does
not work well.** It is here for people who test models. For work, use one of the [other models](models.md).

## What to expect

Six typed tasks, three runs each after a warm-up, on 30 December 2026: an M5 Max with 36 GB that other programs kept busy.
Gemini 4 Live did the same tasks through the same agent. The time is the middle one of the three runs, failed ones included.

| Task | MiniCPM-o 5.5 | Gemini 4 Live |
| --- | --- | --- |
| Calculator: 12 times 7 | 3 of 3, 53 s | 3 of 3, 12 s |
| Fill in a web form | 2 of 3, 156 s | 3 of 3, 32 s |
| Wait for an export, then download it | 0 of 3, 62 s | 2 of 3, 29 s |
| Draw and drag on a whiteboard | 0 of 3, 226 s | 0 of 3, 30 s |
| Tick the unread rows of a list | 0 of 3, 360 s (the limit) | 0 of 3, 27 s |
| Click squares as they light up | 0 of 3, 42 s | 0 of 3, 37 s |
| All | 5 of 18 | 8 of 18 |

- **It misses small targets that only the picture shows.** Of ten, it hit one. The usual miss was 80 pixels. It does better in
  apps whose controls the agent can list by number.
- **It is slow.** One decision took 7.9 s on average, against 1.8 s for Gemini.
- **It can say that a task is done when it is not.** It did so in all three runs of the export. Check the result.
- **It may answer in Chinese** to an English request.
- **A long task loses its details.** The model server remembers 16,384 tokens. Past 12,000 the agent starts again from a short record.

## Run it (experimental, for developers)

The app has no switch for this model: Settings decides which model the app uses, and it does not offer this one. You start it from a
checkout with a test script.

You need an Apple Silicon Mac with 32 GB of memory or more, 50 GB of free disk space, the Xcode Command Line Tools
(`xcode-select --install`) and [uv](https://docs.astral.sh/uv/getting-started/installation/).

### 1. Start the model

1. Install [CPM-o Desktop](https://github.com/OpenBMB/CPM-o-Desktop) and open it.
2. In **Settings → Models and endpoints → Local MiniCPM-o 5.5 · Q4_K_M**, select **Deploy and use**. The first time, it downloads about
   23 GB and builds its engine. Later starts take seconds to a few minutes.
3. Wait for **Ready**. Leave the app open, and start no conversation in it: the model takes one session at a time.

This prints an answer once the model listens:

```bash
curl --noproxy '*' http://127.0.0.1:8066/v1/info
```

[OpenBMB's guide](https://github.com/OpenBMB/CPM-o-Desktop/blob/main/docs/local-o55.md) has the details, such as other download sites.

### 2. Set up openSkydive

1. [Set up a checkout](../CONTRIBUTING.md#set-up-a-checkout). `scripts/start.sh --demo` installs the bridge into `bridge/.venv`.
2. Give the agent's helper Accessibility and Screen Recording in macOS. [Check your setup](setup-check.md) names what is missing.
   The helper of an installed app has its own permissions. They do not count for a checkout.

### 3. Give it a task

Close Calculator, and keep your hands off the mouse and the keyboard while the test runs. It opens Calculator and works out 12 times 7.

```bash
OPENSKYDIVE_BRAIN=minicpm-live bridge/.venv/bin/python qa/live/bridge_task.py --task calc --agent jiuwen --runs 1 --out /tmp/minicpm
```

It runs twice, because the first run is a warm-up. `/tmp/minicpm/runs.jsonl` has one line for each run. `"ok": true` means that Calculator
showed 84. On our Mac the warm-up pressed wrong buttons until its three minutes were over. The second run was right after 90 s.

### If it does not work

- **"No model server answers at 127.0.0.1:8066"**: the model is not ready. See step 1.
- **"The local model server refused the request"**: another session is open. End the conversation in CPM-o Desktop.
- **The model listens on another port**: set `OPENSKYDIVE_MINICPM_URL`, for example `ws://127.0.0.1:9000/v1/realtime`. Only an address on
  this computer is accepted.

The agent asks before risky steps as with every other model. Private mode does not use this one. What is sent, and where:
[Privacy](privacy.md). When you are done, select **Stop** in CPM-o Desktop,
which frees the model's memory.
