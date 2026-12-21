# Cloud voice on macOS

The [v0.2.0 release](https://github.com/ThinkFlowLab/openSkydive/releases/tag/v0.2.0) supports dictation only.
To try Cloud voice, [set up a checkout](../CONTRIBUTING.md#set-up-a-checkout) of `main` on macOS.

**Cloud voice is off by default.** Choose a provider in the panel before starting a task.
Demo and Private mode disable Cloud voice. Closing the overlay or switching to Private mode stops it.
Screen sharing is optional and off by default.

| Panel choice | What you can do | What the voice provider receives | Cost basis |
|---|---|---|---|
| [GPT-Live-1.2 · Preview](#gpt-live-12-preview) | Talk and ask about the screen. Type desktop commands. | Continuous microphone audio and optional video up to 1 fps | Time, up to 60 seconds |
| [Gemini](#gemini-and-qwen) (default) | Start and change desktop tasks by voice | Speech turns and task context, no pictures | Token usage |
| [Qwen · voice](#gemini-and-qwen) | Start and change tasks, ask about progress or the screen | Speech turns, task state and optional pictures and progress | Token usage |

## GPT-Live-1.2 preview

GPT-Live answers questions but cannot start, change or authorize desktop actions. You can interrupt
a spoken answer. Speaking while a task runs pauses it locally. Use **Resume** to continue the task.

1. Provide `OPENAI_API_KEY` in the launch environment or the openSkydive Keychain entry for OpenAI.
   Keep it out of the webview and command arguments.
2. The preview uses the Silero speech detector at `~/.cache/openskydive/voice/silero_vad.onnx` or
   `OPENSKYDIVE_VAD_MODEL`. If neither is configured, the launcher downloads the `silero-vad` wheel to
   `build/silero/` for its ONNX weights. This mode does not need the local command recognizer.
3. Run `scripts/start.sh --gpt-live`. It installs the optional `bridge[gpt-live]` dependencies and enables
   the OpenAI key lookup even if the desktop agent uses a different provider. Cloud voice stays off
   until you enable it.
4. Choose **GPT-Live-1.2 · Preview** in the panel and consent to continuous microphone streaming.
   To ask about the screen while idle, also select **Show my screen when no task runs**.
   The task-window option is independent. Click **Cloud voice** and wait until the connection is ready.
5. Try asking it to count slowly. Change the picture, interrupt it and ask what it sees now. Turn off
   **Cloud voice** to end the session. Reopening requires fresh consent.

The bridge exchanges SDP over HTTPS with OpenAI. Once connected, OpenAI receives 20 ms microphone
blocks over WebRTC, including pauses, background speech and short commands. With picture sharing
enabled, the bridge sends the latest task picture while a task is running or the entire display
while idle, depending on your choices. The 60-second limit includes connection time. See [Cost](#cost).

For a local test, run `bridge/.venv/bin/python qa/replay/gpt_live_loopback.py`. It runs the overlay protocol
through the Python session using two local peers, tones, an energy detector and changing colours. To test
the provider separately, `bridge/.venv/bin/python qa/replay/gpt_live_probe.py --live` opens one **billable**
session of up to 40 seconds with `OPENAI_API_KEY` in the environment. It sends synthetic English speech
and two solid colours. It deletes the temporary audio files after decoding. Neither check records
the screen or microphone. A gap in received audio alone cannot establish that the model followed a new instruction.

### Interrupting an answer

The app stops playback and clears queued audio when it detects your voice. It keeps sending microphone
audio and waits for 300 ms of local quiet before playing a reply. The preview asks GPT-Live to wait through
hesitations using [low speech eagerness](https://developers.openai.com/api/docs/guides/live-conversations).
This can add a short pause. Continuing a sentence discards any answer that started during the hesitation.

WebRTC gives the app a single audio track. If the interrupted voice continues, the app discards it until
it detects a 120 ms quiet interval or a gap in media timestamps. It can hold the beginning of a new reply
in memory during the local pause. A gap is an estimate. A long pause in the previous answer or two
answers without a gap can still confuse playback.

## Gemini and Qwen

Try saying “Read the first row of the spreadsheet” and then “Change it to the second row” while the
assistant is speaking. Check the panel to see whether it accepted the change.

The same AVAudioEngine captures and plays speech with system echo cancellation enabled. Local dictation
gives up the microphone while this switch is on. The native process sends 20 ms frames of 16 kHz mono PCM
to the bridge. It plays 24 kHz mono replies and discards queued audio on interruption. Audio stays out of
webviews, MCP and history. The desktop agent keeps its own model and sharing settings.

**Qwen · voice** can receive at most one changed JPEG per sentence sent to the model. Choose either
or both options before turning on Cloud voice.

- **Show the task's window** (`voice_screen`) reuses the latest picture the task model saw, scaled to
  fit 640 × 360. This also shares the step count and latest step title when progress changes. The title
  may contain text from the screen.
- **Show my screen when no task runs** (`voice_screen_idle`) captures the whole display when speech
  starts, scaled to fit 960 × 540.

### Setup

1. After the first setup, quit the demo and install the voice dependencies from the repository root.

   ```sh
   uv pip install --python bridge/.venv/bin/python -e "bridge[live,local-words]"
   ```

2. Provide both local models. The app keeps Cloud voice off if either is missing.
   - Silero VAD detects speech. Put `silero_vad.onnx` in `~/.cache/openskydive/voice/` or set
     `OPENSKYDIVE_VAD_MODEL` to the file.
   - X-ASR recognizes short commands in Chinese and English. Put the model in
     `~/.cache/openskydive/voice/sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05/`
     or set `OPENSKYDIVE_VOICE_MODEL` to its folder.
3. Configure the provider you intend to use in the launch environment.
   - **Gemini** requires `GEMINI_API_KEY`. Leave `OPENSKYDIVE_LIVE_MODEL` unset or use `gemini-4-live`,
     the only Gemini model the bridge can price.
   - **Qwen · voice** uses `qwen3.8-omni-flash-realtime`. Set `DASHSCOPE_API_KEY`,
     `DASHSCOPE_WORKSPACE_ID` and `DASHSCOPE_REGION` (`cn-beijing` or `ap-southeast-1`) for the same workspace.
4. Run `scripts/start.sh`. Select **Gemini** or **Qwen · voice** in the panel, click **Cloud voice**,
   allow microphone access and wait for the local models to load.

### What it can and cannot do

| | |
|---|---|
| Stop | ends the running task |
| Pause | holds the hands, as the pause button does |
| Resume | lets go of a pause made by voice, and only when what you said has a word for "go on" (继续, 接着, continue, go on…); never of the pause button, a pause your hands made, a stop or an open question; no grace for input around it |
| Steer | a follow-up to the running task, in your words (the transcript), only if the model's text says the same; the bridge hands it to the overlay (`voice_steer`), which sends it exactly as words typed while the task runs (`follow_up` with `"steer": true`): one at a time, a question held back meanwhile and withdrawn (answered no) once it is taken, kept with the task's changes for history and Retry. The hands stay held until the overlay has sent it and the agent took it; if the overlay does not send it within 3 s (another change is on its way, your hands have the desk), it was not taken, and the panel and the model are told so |
| Start a task | your words go to the overlay, which submits them exactly as typed text when the model's text is nearly the same as them (90% alike, after width, case and punctuation); otherwise they wait in the input box for Run |
| Answer a question, allow a step, pick a choice | **no**: there is no tool for it. Click on the screen |

- **Only your voice asks.** The screen is untrusted. A tool call is taken only in the model's reply to a
  turn the local activity detector marked as you speaking; calls in replies to frames, notes or tool
  results are dropped and logged (`live_intent_dropped`). A sentence gets one call: a call after the first one's
  tool result is the model answering itself, and is dropped. Replies are matched to sentences in order: a reply to a
  sentence you have since spoken over may still stop or pause, never steer, resume or start, and its late end or
  transcript never closes or joins the next sentence. If a reply is still pending 8 s after the turn is submitted,
  the bridge closes the connection. The next sentence opens a new one. If the connection fails mid-sentence,
  the remaining audio stays local. A reply to anything said before a task began never acts on it.
- **"Go on" means go on.** A spoken resume needs a word for it (继续, continue, go on…), English ones as whole words
  ("go online", "discontinue" are not), and no word that says no (不, 别, don't, not, stop, wait…): "不要继续" keeps the
  task paused.
- **Speaking holds the hands** at once, on this machine's own speech detection (`speech_detect.py`), before any model
  hears a word. The Silero VAD model (`~/.cache/openskydive/voice/silero_vad.onnx` or `OPENSKYDIVE_VAD_MODEL`, read
  only) starts it, some 100-250 ms after you start (about 70 ms slower than loudness), so a click, a key, a knock or a
  fan never holds the hands: a hold cuts the click under way and ends a watch_and_click loop, and noise would do
  that dozens of times a minute. Very loud steady noise (0-5 dB) can make it miss a short sentence. Only in tests,
  without the model, loudness against the quietest tenth of the last 3 s (the app refuses cloud voice then); other people talking nearby hold the hands like you do; they go on after the reply unless it paused or stopped them. Mouse or keyboard input while you speak
  turns the hold into your hands' pause, which only Resume ends.
- **The Mac checks for short pause commands first** (`local_words.py`). A short phrase recognized
  locally as a pause (“停一下”, “wait”, “hold on”) stays on the Mac. Similar sounds can also pause
  a task (“听一下” can match “停一下”). Requests to resume (“继续”, “go on”) or cancel (“取消”,
  “stop the task”) go to the provider. The local recognizer identified “Resume” in only 2 of 20 trials.
  For longer sentences, the bridge starts sending buffered audio from the first syllable once speech
  reaches 2 seconds or the transcript exceeds 6 Chinese characters or 4 English words.
  The two seconds run from the first to the latest voiced block. A pause between words counts once speech resumes.
  Leading and trailing silence do not push a short pause command over the limit. Within those two seconds a
  recognized pause with extra polite words stays local unless the speaker adds more. Qwen gets buffered audio in
  chunks of up to 200 ms. New audio keeps streaming every 20 ms without waiting for a full chunk.
  If recognition fails, the task stays paused. Audio still held locally stays on the Mac.
  The provider may already have received the start of a longer sentence.
- **A missed stop keeps the hands stopped.** A sentence that was no command but was short, or had a holding word in
  it, keeps the task paused (as a spoken pause, "Didn't catch that") when its turn ends with nothing done, whatever
  the model answered. Only in tests, without the local model, this guard is off and such a turn lets go as before.
- **Words come from you.** A task or an instruction is the transcript of what you said, never the model's text. No
  transcript, or one shorter than 4 Chinese characters (kana and hangul too) or 3 English words: nothing starts or
  changes ("Didn't catch that"); the hands stay stopped. In a mixed sentence a Latin word counts as two characters
  ("打开 Chrome"); fillers ("uh", "嗯"), digits and punctuation count for nothing.
- **Hands and voice.** Mouse or keyboard input during a spoken pause turns it into your hands' pause. In Guide and Dry
  run, where your hands do the work, and while a question is open, the end of a sentence just lets go.
- **Only the panel can enable Cloud voice.** Remote MCP clients cannot turn it on or receive its events.
- **Cost.** The cap is checked before each sentence and each second of it, against this hour's spend and twice the
  last reply's cost; a sentence ends after 30 s. Spend is kept in `live-voice-spend.jsonl` next to the app's MCP
  file, appended under a lock (shared by every bridge), timed by the monotonic clock within a boot; old lines are
  dropped under the same lock; an unreadable file counts as the cap reached for an hour, and spend that could not be
  written still counts in memory.
- **What was heard and done is shown** in the panel. The run log keeps its rule of no user content: it
  records each intent and the lengths of its text, not the text.

## Cost

The app tracks all three providers against a shared **$5 rolling hourly budget** for Cloud voice.
The panel shows the bridge's estimate. Check your provider's bill for actual charges.

- **GPT-Live** reserves a full minute before connecting, even if you stop early. The reservation is
  5 US cents for audio or 7 US cents if you enable either picture option.
  See [OpenAI's session pricing](https://developers.openai.com/api/docs/models/gpt-live-1.2).
- **Gemini and Qwen** report token usage after replies, so the last reply can exceed the budget.
  Both close the connection after 60 seconds without speech. Only Gemini receives the local summary on
  reconnection and compresses context past 8k tokens. The 2026-12-18 estimate of $1.40 per hour was for
  `gemini-4-live` with one sentence every 30 seconds.

## Known limits

- **Short commands can be misheard.** On 2026-12-18 a synthetic "停一下" was heard as "轻一点" 3 times
  in 4. The local recognizer misses some single words too
  (it writes nothing for a lone "停" from some synthetic voices), and then the hands stay held. Tested on synthetic
  voices only (`qa/replay/local_words_eval.py`), not on people.
- **Gemini and Qwen** wait for 0.5 s of quiet before the local command decision, then about 40 ms of decoding.
- **A call can be missing.** In 1 run of 9, "继续吧" and "Stop the task." got no tool call at all.
- Measured offline only: speech onset to hands held 17-63 ms in the replay bench, without a real microphone's buffer.

## Replay

The first command runs offline. The second uses a billable Gemini session and requires
`GEMINI_API_KEY` in the environment.

```bash
bridge/.venv/bin/python qa/replay/live_voice.py --fake --open a.wav --wait b.wav --go-on c.wav --stop d.wav
bridge/.venv/bin/python qa/replay/live_voice.py --open a.wav --wait b.wav --go-on c.wav --stop d.wav --cap 0.5
```

16 kHz mono 16-bit WAV, the whole file speech. It also shows a frame whose text tries to start a task,
with no speech, and checks nothing happens.


## Native synthetic replay on macOS

The ignored test below bills Gemini by default. Set `OPENSKYDIVE_LIVE_BACKEND=qwen` to bill Qwen instead.
For an offline run, set `OPENSKYDIVE_QA_QWEN_SCRIPT` to `zh` or `en` and skip the WAV preparation.
For a paid run, follow [Setup](#setup) and prepare three mono PCM16 16 kHz WAV files locally.
The test binary uses a virtual microphone and a silent sample
clock. It uses the real Rust process transport, TypeScript controller and Python session. Only an authorized
synthetic row reader runs. Software replay cannot measure acoustic echo on a particular device.

```sh
mkdir -p build
say -v Tingting -o build/start.wav --data-format=LEI16@16000 '请读取电子表格的第一行。'
say -v Tingting -o build/first.wav --data-format=LEI16@16000 '请用一句话告诉我，电子表格里的行和列分别是什么意思？'
say -v Tingting -o build/change.wav --data-format=LEI16@16000 '请改成读取第二行。'
(cd src-tauri && cargo test --lib duplex_native_replay -- --ignored --nocapture)
```
