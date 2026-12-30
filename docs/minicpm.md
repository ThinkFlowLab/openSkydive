# MiniCPM-o 5.5 on your Mac (experimental)

[MiniCPM-o 5.5](https://huggingface.co/openbmb/MiniCPM-o-5_5) can hear you and choose the agent's actions, with no cloud model. **It does
not work well.** It is here for people who want to try it or test models: see [Try it](#try-it-experimental). For work, use one of
the [other models](models.md).

## What to expect

Six typed tasks, three runs each after a warm-up, on 30 December 2026: an M5 Max with 36 GB that other programs kept busy.
The time is the middle one of the three runs, failed ones included. We have no Qwen4 runs of these tasks.

| Task | Right | Time |
| --- | --- | --- |
| Calculator: 12 times 7 | 3 of 3 | 53 s |
| Fill in a web form | 2 of 3 | 156 s |
| Wait for an export, then download it | 0 of 3 | 62 s |
| Draw and drag on a whiteboard | 0 of 3 | 226 s |
| Tick the unread rows of a list | 0 of 3 | 360 s (the limit) |
| Click squares as they light up | 0 of 3 | 42 s |
| All | 5 of 18 | |

- **It misses small targets that only the picture shows.** Of ten, it hit one. The usual miss was 80 pixels. It does better in
  apps whose controls the agent can list by number.
- **It is slow.** One decision took 7.9 s on average.
- **It can say that a task is done when it is not.** It did so in all three runs of the export. Check the result.
- **It may answer in Chinese** to an English request.
- **A long task loses its details.** The model server remembers 16,384 tokens. Past 12,000 the agent starts again from a short record.

## Talking to it, compared with Qwen4

MiniCPM-o 5.5 had one run of each sentence, on the same day and Mac as above. The time runs from the end of the sentence.

| Sentence | MiniCPM-o 5.5 | Qwen4 |
| --- | --- | --- |
| "Open Calculator." | right, 19 s | right, 3 s |
| "Open Calculator, no, Dictionary." | wrong: opened Calculator | right in 3 of 3, 2 s |
| "Open Calculator, and calculate 129312 plus 1231." | failed: not understood | right in 3 of 3, 7 s |
| The same sum, corrected at the end: "no, 1232" | failed: gave up with a wrong number, 101 s | not done in 3 of 3 |
| "Don't open Calculator." | wrong: started a task (it opened nothing) | right in 6 of 6: did nothing |
| "Mum, I will call you back after lunch, okay?" | right: did nothing | right in 6 of 6: did nothing |
| Sentences right | 2 of 6 | 5 of 6 |
| "Don't open Calculator, open Dictionary." | failed: gave up, 18 s | not tested |

The Qwen4 results are from the [spoken round of 22 December 2026](benchmarks.md#spoken-round-22-december-2026), which describes its
set-up. The table has the middle one of its times. "Open Calculator." had one run, earlier that day. In a later test, Qwen4 got the
corrected sum right in 2 of 3 runs.

The conditions differ, and they help Qwen4:

- Gemini Live listened for Qwen4, and a task could start before the sentence was over. MiniCPM-o 5.5 listens itself.
- The times stop at different moments: Qwen4's when the result was there, MiniCPM-o 5.5's when the agent said that it was done.

For MiniCPM-o 5.5 the test script was `qa/live/spoken.py` with four changes. It waited for the open session before it spoke. It
answered "yes" when a number was read back correctly. It gave a task 180 s, and the model 60 s to decide that a sentence asks for
nothing.
An eighth sentence about a web form is not counted: the script answers "no" to the agent's questions, and this form needs a "yes".
MiniCPM did not understand that sentence and started nothing.

- **It can ignore a "don't" or a correction.** "Don't open Calculator" started a task. The corrected "no, Dictionary" was ignored.
- **It waits for the end of your sentence**, and then takes 8 to 14 s to say what kind of sentence it was. In earlier runs on a busier
  Mac it took up to 28 s. A sentence that it cannot place in 20 s, or in 40 s when it is asked twice, is dropped.
- **It can take a long "stop" for an "ok" or for a change to the task.** A running task then goes on. A short "stop", "wait" or "pause"
  goes another way: the recognizer on this computer hears it and pauses the task. To be sure, press Esc twice.
- **A number is read back to you first**, because one recognizer alone heard it.
- **The words come from the recognizer on this computer**, which knows English and Chinese. It wrote "pick Banana" as "PIG BANANA".
- **Opening a session takes about 5 to 26 s.** It happens when voice goes on and again after each task.

## Try it (experimental)

The app has no switch for this model: Settings decides which model the app uses, and it does not offer this one. You start it from
Terminal with a test script.

You need:

- an Apple Silicon Mac with 32 GB of memory or more, and 50 GB of free disk space
- the Xcode Command Line Tools (`xcode-select --install`) and [uv](https://docs.astral.sh/uv/getting-started/installation/)
- [openSkydive](../README.md#download) in `/Applications`, the newest version, with Accessibility and Screen Recording on
  ([check your setup](setup-check.md)); we used 0.3.3. For an app in another folder, change the path in the commands below

### 1. Start the model

1. Install [CPM-o Desktop](https://github.com/OpenBMB/CPM-o-Desktop) and open it.
2. In **Settings → Models and endpoints → Local MiniCPM-o 5.5 · Q4_K_M**, select **Deploy and use**. The first time, it downloads about
   23 GB and builds its engine. Later starts are much shorter.
3. Wait for **Ready**. Leave the app open, and start no conversation in it: the model takes one session at a time.

This prints an answer once the model listens:

```bash
curl --noproxy '*' http://127.0.0.1:8066/v1/info
```

[OpenBMB's guide](https://github.com/OpenBMB/CPM-o-Desktop/blob/main/docs/local-o55.md) has the details, such as other download sites.

### 2. Get the test scripts

```bash
git clone https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
```

Run the commands below in this folder. They use this folder's code with the Python and the macOS permissions of the installed app. Quit
openSkydive before you run them.

### 3. Give it a task

Close Calculator, and keep your hands off the mouse and the keyboard while the test runs. It opens Calculator and works out 12 times 7.

```bash
PYTHONPATH=bridge OPENSKYDIVE_BRAIN=minicpm-live /Applications/openSkydive.app/Contents/Resources/bridge/runtime/bin/python3 qa/live/bridge_task.py --task calc --agent jiuwen --runs 1 --out /tmp/minicpm
```

It runs twice, because the first run is a warm-up, and takes up to six minutes. `/tmp/minicpm/runs.jsonl` has one line for each run, and a
second test in the same folder adds to it. `"ok": true` means that Calculator showed 84. When we ran it, the warm-up pressed wrong
buttons until its three minutes were over, and the second run was right after 90 s.

### 4. Talk to it

This also needs [the two local speech models](live-voice.md#cloud-voice-the-two-local-speech-models). Close Calculator and Dictionary
first. The test speaks the sentence "Open Calculator." into the bridge, not into the room.

```bash
PYTHONPATH=bridge OPENSKYDIVE_BRAIN=minicpm-live /Applications/openSkydive.app/Contents/Resources/bridge/runtime/bin/python3 qa/live/spoken.py --ear asr-chat --tasks open-only --out /tmp/minicpm-voice
```

`--tasks` takes the other sentences of [`spoken_tasks.py`](../qa/live/spoken_tasks.py) too. The script waits 100 s for a task, which is too
short for this model's sums, and it cannot answer when a number is read back. The folder in `--out` must not exist yet.

### With the Python of a checkout

In a [checkout that is set up](../CONTRIBUTING.md#set-up-a-checkout), `bridge/.venv/bin/python` can take the place of the app's Python. We
have not run these tests that way. Its helper needs Accessibility and Screen Recording too, and step 4 needs the speech recognizer:

```bash
uv pip install --python bridge/.venv/bin/python -e "bridge[live,local-words]"
```

### If it does not work

- **"No model server answers at 127.0.0.1:8066"**: the model is not ready. See step 1.
- **"The local model server refused the request"**: another session is open. End the conversation in CPM-o Desktop.
- **The model listens on another port**: set `OPENSKYDIVE_MINICPM_URL`, for example `ws://127.0.0.1:9000/v1/realtime`. Only an address on
  this computer is accepted.

The agent asks before risky steps as with every other model. Private mode does not use this one. What is sent, and where:
[Privacy](privacy.md). When you are done, select **Stop** in CPM-o Desktop to free the memory.
