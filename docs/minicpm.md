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

## Try it

There is no switch for it in the app: Settings alone decides which model the app uses, and it does not offer this one. You need
a [checkout](../CONTRIBUTING.md#set-up-a-checkout) and a bridge that a test script starts.

1. Start a MiniCPM-o 5.5 server that speaks the realtime protocol of
   [CPM-o Desktop](https://github.com/OpenBMB/CPM-o-Desktop/blob/main/docs/local-o55.md) at `ws://127.0.0.1:8066/v1/realtime`.
   The model file has 21 GB. We ran CPM-o Desktop's engine and gateway from a script, and did not try its app. The server takes
   one session at a time.
2. Run a test task. Keep your hands off meanwhile: it opens Calculator and uses the mouse.

   ```bash
   OPENSKYDIVE_BRAIN=minicpm-live bridge/.venv/bin/python qa/live/bridge_task.py --task calc --agent jiuwen --runs 1 --out /tmp/minicpm
   ```

For another port, set `OPENSKYDIVE_MINICPM_URL`. Only an address on this computer is accepted. The agent asks before risky steps
as with every other model, and Private mode does not use this one. What is sent, and where: [Privacy](privacy.md).
