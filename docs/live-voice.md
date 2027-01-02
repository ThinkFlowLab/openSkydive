[← openSkydive](../README.md) · [All guides](README.md)

# Cloud voice on macOS and Windows

## Try full-duplex voice (experimental)

> **Experimental (preview).** Its behaviour and settings may change. With a Gemini key given to the app and the two
> speech models downloaded, Gemini is the default voice and listens when you open the bar. Otherwise the bar uses
> dictation, and Cloud voice is off until you turn it on. To keep dictation, pick **Dictation** in **Settings → Voice**
> ([when it starts](privacy.md#cloud-voice)).

With Cloud voice on, you talk to the agent while it works. You can change the task, queue the next one, pause
it, or answer its questions, without the mouse. This section repeats the test we ran on macOS. It works the same
on Windows.

**You need**

- **A key for the ear**, the cloud model that hears you. Choose one:
  - **Gemini** (what we tested): `GEMINI_API_KEY`.
  - **GPT Realtime**: `OPENAI_API_KEY`.
  - **OpenRouter** (the same GPT Realtime model, not tested with a real key yet): `OPENROUTER_API_KEY`, the key the
    default desktop task model uses.
  - **Qwen**: `DASHSCOPE_API_KEY`, `DASHSCOPE_REGION` and `DASHSCOPE_WORKSPACE_ID`.
- **A key for the desktop task model**, the model that does the work: `OPENROUTER_API_KEY`.
- **The two local speech models**: see [Cloud voice: the two local speech models](#cloud-voice-the-two-local-speech-models).
- **Microphone access.** macOS asks the first time you turn Cloud voice on. On Windows, turn on *Let desktop apps
  access your microphone* in Settings → Privacy & security → Microphone.

**Start**

1. Install the app ([Download](../README.md#download)), or run from source ([Run from source](install.md#run-from-source)).
   - From source, add the voice packages once:
     `uv pip install --python bridge/.venv/bin/python -e "bridge[live,local-words]"`.
2. Give the app the ear's key. Open **Settings → Voice** and pick the ear under **Talk through**, then
   click **Use this key** if it was found in your shell or keychain, or paste it and click **Save key**. For **Qwen**,
   paste the key, pick the region, enter the workspace ID and click **Save**. You can also start the app with the key in
   its environment, and then click **Use this key**:
   - On macOS, an app opened from the Dock doesn't see your shell variables, so start it with
     `open -n /Applications/openSkydive.app --env GEMINI_API_KEY="$GEMINI_API_KEY"`.
   - For another ear, pass its variables the same way (`--env` once per variable).
   - From source, export the key before `scripts/start.sh`.
   - On Windows, set `GEMINI_API_KEY` as a user environment variable, then start openSkydive.
3. Set the desktop task model in **Settings → Models**:
   - pick **OpenRouter** and enter `qwen/qwen4-35b-a3b` (Qwen qwen4-35b-a3b, what we tested) or `anthropic/claude-haiku-5.5`;
   - paste the OpenRouter key in **API key** and choose **Save**;
   - leave **How tasks run** on **Cloud model** (**Your model** for a local or custom server).
4. Check that **Settings → Privacy and safety → Approve confirmations by voice** is on (the default).
   Say “confirm”, “yes” or “确认” to approve a step, or “no” or “不要” to decline. “Okay” and “好的” leave
   the card open. You need not wait until the question has been read out, and a short “yes” counts too. In a shared
   space, turn voice approvals off to require a click. Voice cannot identify speakers: a “yes” from someone near you, or
   from a video or a meeting that is playing, can count as yours.
5. Open the panel (⌥Space, or Alt+Space on Windows) and choose **Act** (⌘1 / Ctrl+1).
6. In **Settings → Voice**, check that the ear is picked (**Gemini**, **GPT Realtime**, **OpenRouter** or **Qwen**). Under
   **Pictures** are two optional boxes, both off by default:
   - **Show the task's window**: while a task runs, each sentence you say goes to the ear with one small picture of
     the task's window, so you can ask about what it is doing.
   - **Show my screen when no task runs**: while no task runs, each sentence goes with one picture of your whole
     screen, so you can ask about what you see.

   The pictures go to the ear's provider. With neither box ticked, the ear hears you but sees nothing; Cloud voice
   works either way.
7. Click the microphone in the panel (Gemini, once set up, turns on by itself the next time you open the bar, with the boxes you ticked). Allow the microphone if asked, and wait until the bar says
   **Listening**: a second or two the first time, while the local models load. While a
   model or the key is missing, there is no microphone and **Set up in Settings** leads to what is missing.
8. Say a task, then talk while it works: change it, pause it ("停", "wait"), go on ("继续"), or stop it ("取消").
   A stop always pauses first; to end the task, say so again while it is paused, or use the panel's button. When
   the task asks before a step, answer the card aloud ("好", "批准粘贴", "可以", "跳过").
   [From nothing to talking over a task](#from-nothing-to-talking-over-a-task) explains each.

**Known limits of this preview**

- A sentence is decided when it ends, after about half a second of quiet.
- The cloud model sometimes misses a call. The task then stays paused; say it again.
- Single short words like a lone "停" are sometimes not recognized; the task then stays held.
- Other people talking nearby hold the task like you do.
- Spending is capped at $5 in any rolling hour.
- More in [Known limits](#known-limits).

**If something fails**

- **Voice offline** means the connection failed. When idle, the bar keeps any available local words
  in an empty input box. Check the draft, correct it and click **Run** to submit it as text.
  Speaking again retries the connection. It does not resend the draft. [Before and after](../assets/appearance/voice-recovery.png)
- In **Settings → Models**, click **Check setup** to check the saved configuration, local speech
  models for cloud voice and desktop permissions. Stop voice and tasks before opting into connection
  tests. These can incur charges.
- The switch says what is missing.
- Run logs are in `~/Library/Application Support/dev.thinkflowlab.openskydive/runs` on macOS, or
  `%APPDATA%\dev.thinkflowlab.openskydive\runs` on Windows: one file per task, never your words.
- The driver's log is in `~/.computer-use/logs` (`%USERPROFILE%\.computer-use\logs` on Windows).
- See also [Check your setup](setup-check.md).

## Cloud voice: the two local speech models

Cloud voice needs two small speech models on your computer, and without them it does not turn on. Click
**Download** in **Settings → Voice**: the app fetches what is missing
(about 135 MB) from the sherpa-onnx releases on GitHub, checks each file's SHA-256 and keeps it in
`~/.cache/openskydive/voice`. Nothing is downloaded before you click. Both are open weights:

| Model | What it does | Size | Licence |
|---|---|---|---|
| X-ASR 160 ms streaming recognizer, Chinese and English (sherpa-onnx) | Hears short commands such as "stop" or "停" on your computer, so they act at once | 134 MB | Apache-2.0 |
| Silero VAD | Detects when you start and stop speaking | under 1 MB | MIT |

To fetch them by hand:

```bash
mkdir -p ~/.cache/openskydive/voice && cd ~/.cache/openskydive/voice
curl -LO https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05.tar.bz2
tar xjf sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05.tar.bz2 && rm sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05.tar.bz2
curl -L -o silero_vad.onnx https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx
```

To keep them elsewhere, point `OPENSKYDIVE_VOICE_MODEL` at the extracted X-ASR folder and `OPENSKYDIVE_VAD_MODEL`
at `silero_vad.onnx`; the app then downloads nothing there. Cloud voice also needs the key of the voice provider you
choose, for example `GEMINI_API_KEY` for Gemini; see [Setup](#setup).

## The rule voice follows

Every change to cloud voice is checked against this rule.

- **One table decides what a sentence does** (`voice_decide.decide` in `bridge/openskydive_bridge/voice_decide.py`,
  RFC v2, the user's decision of 2026-12-21). The ear (the cloud voice model) has one tool, `intent`: what kind of
  thing you said (request, change, answer, stop, pause, resume, cancel_queued, question, chat, ack, unclear) and
  your own words it rests on (`evidence`), which must be found in the transcript. It also says whether the request may pay, send
  or delete (`grave`). The kind routes; what runs is
  always your words, never the model's text. Schema and examples: `protocol/voice_intent_tool.json`.
- **One word table, for a hard pause only.** 停, 等一下, 暂停, stop, wait, hold on, pause, in a sentence of at most four
  syllables ("停一下", "请暂停"), pause the task the moment this machine's recognizer hears them, before any model does.
  They never end a task and never go on. In a task that is already paused there is nothing to hold, so these words go to
  the ear like any sentence: "stop" said then ends the task. With no task running, starting or waiting, only one of these
  words alone ("Stop.") stays here; "Stop the timer" or "暂停音乐" goes to the ear, as a request. A longer sentence that
  begins with one ("Wait for the page to load and then click submit") pauses the task at once, and it stays paused also
  when the change is taken: the bar says so, and "继续" or Resume goes on. No other word list reads what you mean.
- **A stop is a pause.** "取消", "不做了", "stop the task": the ear's stop pauses the task, as the hard pause does. The
  task ends only on an exit said while it is paused (the ear's stop, your words quoted), or the overlay's button.
- **Closing something is not a stop.** "把计算器关掉" or "quit Notepad" closes that window at once, whether a task runs, is
  paused or none is there, and neither ends nor queues anything. It does so only when the ear says closing is all you
  asked, your whole sentence is such an order, and one running app with an open window has that name. When the app has several
  windows, the one used last is closed and you hear how many are left; "把记事本都关了" goes to the task's model. Every other
  sentence goes the usual way ("别关计算器" closes nothing, "把计算器关了，然后别做了" pauses the task). The computer looks the name up
  itself: no list of apps is sent. The name may be in the other language ("close the calculator" where the app is called
  计算器): when no app has the word you said, the ear's English or Chinese name for it counts. On Windows "关闭下载文件夹" or "close the Downloads window" closes that folder the same way,
  when exactly one File Explorer window shows it and no app has the name; a window with more tabs goes to the task's model.
  A running task waits meanwhile, its step under way gets 1.5 seconds to end, its model is told that you closed a window (not which), and it goes on by itself; a paused one stays paused. Where the app may
  be asking whether to save, the task stays paused and the answer is yours. Pause, Stop, Private mode, or speaking again
  before the window is asked to close calls it off. In Safe mode, or outside Act mode, the task's
  model gets the request instead, and in Safe mode it asks before the close. Not on Linux. "Quit" goes to the model too on
  macOS, and for an app with several windows: closing one window does not quit it.
- **Going on and answering a card are the ear's.** "继续" (or "好了，没问题了，你继续做吧") goes on only by the ear's resume
  with your words quoted, and only from a pause voice made. With Approve confirmations by voice on, "批准粘贴", "同意粘贴",
  "嗯，可以" answer the card yes and "跳过" no: the ear's answer, quoting your whole sentence, which is not a question. A
  part of it is no answer ("可以" quoted out of "不可以"), nor is a question ("可以吗？"), for the card that was open
  when you began. This machine's words alone do neither. When no cloud transcript comes, going on (never an answer) needs
  this machine to have heard the same whole sentence that the ear quotes.
- **What you say while a task runs:** a change goes to the task; a new request is queued: the panel shows it
  ("Next: …"), and it starts by itself, as a typed task in your words, when the current task ends with its answer.
  Several queued requests start one after another, in the order you said them.
  The ear's cancel_queued ("那个不要了", "算了", "never mind") and the cancel button beside it drop it; a failure drops it
  too. A pause or a stop keeps it. With nothing queued, cancel_queued pauses the running task and does not end it. At an
  open card the card stays, but its step does not run after the pause, whatever you answer: say "继续", and the agent asks
  again if it still needs the step.
- **A request can be taken back before it begins.** One that waits for the sentence you are saying does not start when
  the ear calls that sentence a stop, a pause or cancel_queued ("算了，不用了", the whole sentence quoted). One already sent
  to start begins paused. After a sentence the ear calls unclear, the request begins paused too and the bar says so: say
  "继续". After an ack, a question, talk in the room or a sentence that nothing could place it starts.
- **A sentence you are saying as one task ends or the next begins counts for the next one.** A queued request waits until
  that sentence is decided; a request that has just begun takes no step until then. "停" or "等一下" in it holds that task,
  and the bar says so; "那个不要了" drops what is queued. A task you had paused and that still ended by itself leaves the next one
  paused too, unless your mouse or keyboard paused it. Anything else lets it go on. What is queued behind the held task stays.
- **What you say while a finished guide is on screen:** a new request ends the guide and starts. A request that was queued
  while the guide was prepared stays queued until you are through the pointers, and later requests wait behind it.
- **A number heard two ways is asked about once, where it may do harm.** This computer's recognizer and the cloud both hear a
  request or a change. If they have another number in the same place ("五百" here, "5000" there), the app says the whole
  sentence back ("我听到的是“给小王转5000”，对吗？") and nothing goes on before your yes or the button. Muted, with no button
  for it, it asks you to say the whole sentence again.
  - *Where:* the ear says of each sentence whether it, or the task it belongs to, may pay, send, post, delete, overwrite or use
    an account (`intent`'s `grave`). Only a plain "no" counts as harmless; without it, the sentence may do harm. One that names
    a payment, money or an account by the app's own check may too, whatever the ear says. So may a request that the ear said may
    do harm when you said it before: the same words but for the number and the order.
  - *The whole task counts:* what you typed or said for it, each change it took, what "which one?" was asked about, and what
    waits. The ear never judged typed words, so a number that changes a typed task is asked about when the two differ.
  - *Anything else* (a sum, the volume) starts with the cloud's number and no question. Until 2026-12-26 two hearings had to
    agree everywhere. That refused right sums: the small recognizer here leaves out a syllable or writes another word.
  - *How well the ear does it:* on 2026-12-26 Gemini judged 40 made-up sentences 3 times each. It called 6 of 60 that may do
    harm harmless: 5 changes of a number ("改成五百"), which the app's own rule about the task still asks about, and once a
    code to fill in, which nothing caught. It called 2 of 60 harmless ones harmful.
  - *What this does not catch:* a number that the cloud itself got wrong in a request the ear calls harmless, and one that
    both heard wrong. The question before a step is a second check only for the steps that ask: a button such as "捐款" or
    "打赏" does not ask today.
- **A sentence the ear only wrote down is carried out all the same.** The ear sometimes transcribes an instruction, ends its
  reply and calls nothing (measured on 2027-01-01: 5 of 55 times with "打开记事本，写上四五六", and 0 of 70 with six other instructions). The model that does your tasks
  is then asked one short question: what kind of thing the sentence is. Its answer goes the way of the ear's own call, with
  the same checks. A request starts or waits in the queue, a change reaches the task, and a stop or a wait holds it. What was
  said to someone else lets the task go on. The task is held until the answer, 2 seconds at most, usually half a second.
  - *What voids it:* a new sentence, Resume, Stop, or Cloud voice off. What you do counts.
  - *When it is not asked:* at a question on screen or a number read back (the answer can never be a yes), for a holding word, which
    this computer decides, after a reply with sound, text or a call, for faint speech, for a sentence that may lack its start
    or that this computer heard more of, for one you spoke over, for a task that another agent drives, and in Private mode.
    Nor when the ear gives no reply at all: its words may not be whole then.
  - *How well the model does it:* `qwen/qwen4-35b-a3b` judged 123 self-written sentences in Chinese and English 3 or 6 times
    each. It took no stop and no change for talk, and was right in 288 of 291 instructions. 401 of 408 answers came within 2 seconds.
    Talk to other people, to oneself or from a TV was never taken for an instruction (0 of 78), nor was a bare "ok" or
    "好的，谢谢" (0 of 6).
  - *Known limit:* words near you that sound like an order for this computer ("打开浏览器" said to somebody else, or on TV) may be
    carried out when the ear only wrote them down: with a task running they wait in the queue, with none they start. Before,
    nothing ran. An order with somebody's name in it ("Tom, close the
    window please") was told apart 6 of 6 times; one with no name was not in the set. The checks before a harmful step stay.
- **Anything else unclear takes one default.** A sentence that this model cannot place either, or does not answer about in
  time, one whose quoted words you did not say, a question, chat: a running task stays paused and the bar says so ("已听到“…”，指令未执行。任务已暂停，请重说改动或手动继续。"). Only the ear's
  ack ("嗯", "好的") or the ear's word of no speech lets it go on. A vague change ("点它", the ear's `needs_which`) is
  asked about. The ear sees no window, so an order to close, open or switch to an app or a window that it calls vague is
  first compared here with the names of this computer's apps and up to two window titles of each: where your own words
  name one ("把记事本里叫苹果的那个窗口关掉"), the sentence goes to the task's model, which finds the window or asks. Which
  thing in an app is meant ("把那张照片删了") is still asked about. Not in Private mode or on Linux: it is asked about
  there. A pause your mouse or keyboard made goes on by the ear's resume with your words, as a spoken pause does
  (the user's decision, 2026-12-21: no wait after the touch; touch again to pause again). The pause button or a
  question on screen is never let go by voice. Clicks
  still ask first.
- **Words that only reject something are asked about.** After a task has finished, "不要使用 Python" does not say what to use
  (the ear's `needs_instead`). The app asks "What should be used instead?" and starts nothing. Your next sentence goes on
  with those words as one request. It asks within five minutes after a task
  that ended by itself. After a stopped or failed task, or with no task before it, such a sentence does nothing.
- **A request you stop in the middle of waits for its rest.** With no task running, a request the ear heard cut off
  (`complete: false`) does not start. It is shown in the input box, and the bar says "Go on". The next request or change
  you say joins it, and the whole starts once, after the same checks as a request said in one go. Words the ear takes for
  neither join only within 1.5 s, and only if they were heard without doubt. Words left out are asked for again; the next
  request or change completes the request without them. After 4 s without a rest the request is
  forgotten, and the bar asks you to say all of it again. What you say after that is a new request, also if it is
  only the second half. A stop, a pause, "算了", another task or a
  microphone that was gone for a moment ends the wait too. The
  words stay in the box, and **Run** starts what is in it. Known limits: the ear cannot tell a cut-off request that
  sounds whole ("打开计算器帮我算一下"). One cut off while a task runs, or behind a request that waits, is queued as it is, and
  one decided just after a task ended starts as it is. A new request said within the 4 s is taken for the rest.
- **The rest of a request already sent joins it.** A sentence begun within 1.5 s of the end of a cut-off request that
  waits, is starting or has just begun goes with it as one request in your words.
- **A spoken request in Act mode may open the app it names before the agent's first model call.** The ear's
  `intent` for a request can also name an app to open and say whether opening it is the whole request. The bridge
  opens it only when your words have that app's whole name (in upper or lower case) and it is closed; then it opens and reads it through the same checks as the agent's own calls
  (asking first, pause and stop, Private mode, which refuses any app but the shared one). "Open Calculator" alone then
  ends with "Opened Calculator." and no model call; a follow-up is told what was done. When the ear quotes only part of the
  sentence, the agent goes on after the opening, for the rest of it not to be lost. With no app named, a name two
  apps share, or an app already running, the task goes to the agent as before.
  On macOS the task ends without the agent only when all your words are the command to open that one app, whatever the
  ear said: "打开计算器", "把计算器打开", "再打开计算器", "open the calculator". With any more words ("在后台打开计算器", "打开计算器，然后算
  12×7"), also one after the name that may be a part of it ("open the Calculator app"), the agent gets
  the whole request, and when your name for the app is also another app's, neither is opened first. Words like "一下" or "the"
  can be part of a name ("看一下", "The Sims") or of the command: when your words fit two apps that way, the agent gets them too. The opened app is also
  brought to the front, and the task ends this way only when its window was then on top; if not, the agent goes on and is told so. An app already running with a window on the screen is brought forward and ends the task by the
  same check; a minimized or hidden one is the agent's, and so is an app of which macOS
  knows two copies, as their name does not say which one you mean. openSkydive's own bar and what macOS keeps over everything (the menu bar,
  the Dock, a notification, a permission dialog) do not count as covering it; any other program's window does. When the
  ear's name fits no app, the name in your command is used instead. After a pause, a stop or a new instruction since the request began, also one that is over, or when another
  process took the app's place, the bridge moves no window and the agent goes on. In Background mode nothing is brought
  forward: a closed app opens behind the others and the task ends with "Opened Calculator." without a look at which window
  is in front, and a running app goes to the agent.
  Listing the apps, opening and the first read may take 8 s together, without the time you take for a pause or a
  question. After that the bridge cuts the read, resets the driver's session and asks the agent, which is told that the
  app may still be opening; the bridge does not open it again.
  On Windows the ear can also pick one of 36 places from a fixed list: This PC, the Recycle Bin, your own folders (Downloads,
  Documents and others) and pages of Windows Settings (Wi-Fi, Bluetooth, display and others). "打开下载文件夹" or "open the
  Wi-Fi settings" alone then ends with no model call. A folder that a window already shows is not opened a second time.
  It needs the driver patch 0072.
  When looking up the closed app fails, the running apps are listed once more without it, and nothing is opened or
  read before the agent is asked. Each
  listing may take 5 s, so two slow ones can pass the 8 s; then nothing is read before the agent is asked.
  A task that you type, that another program hands over with `run_task`, or for which the voice model names no app,
  opens an app this way only when the whole of it is the command to open that app ("打开计算器", "open Calculator"). With
  any more words the agent is asked first. On Windows such a command opens the same 36 places by their English or Chinese
  name, with the word for what they are: "打开下载文件夹", "打开 Wi-Fi 设置". "打开蓝牙" goes to the agent, as it may ask to turn
  it on. A name that something else may have too opens this way only as the first task of a conversation: the Recycle Bin,
  your home, Documents, Pictures, Music and Videos folders, and the Settings pages that other apps have as well (accounts,
  display, privacy, notifications and others). Later "打开账户设置" may mean the app you work in, and "打开图片文件夹" a folder in
  the one that is open.
  On macOS such a command opens your folders, Applications and pages of System Settings under the same rules, but for one
  thing: the folders that a Mac already opened by name (Downloads, Desktop, Documents, Pictures, Music, Videos and your
  home folder) are still opened later in a conversation, "打开图片文件夹" too. "打开文稿文件夹", "打开影片文件夹" and Applications open
  only as the first task. It is said to be open only once its window is seen in front ([using](using.md)).
  The classic agent and the live brains never open. How an app is known to
  be closed: on macOS by its system identity, and nothing is opened while a window app runs without one. On Linux by
  the programs that run (their files, names and the menu entry they were started from) and the windows' own names; an
  app started by a script, Snap or Flatpak is never opened this way, and nothing is opened while a window's program
  cannot be told. On Windows by its exact name among the installed apps, when no process has its file,
  folder or package. An app with no window whose launcher starts a program of another name elsewhere can be missed, and
  is then opened again. The same lookup gives an app that Windows lists by its program (win32calc) the name of its
  launch entry (Calculator), when the program is surely that entry's, so that the running app is read. A running app
  whose name your words have only in another case ("open calculator") is read when the ear names it, and only then. Linux and Windows
  need the driver patch 0011; without it the ear is not asked for an app. The run log's `first_look` line says what was
  chosen or why nothing was, in counts and fixed words, without names. Set
  `OPENSKYDIVE_OPEN_FIRST=0` where the bridge starts to turn it off.

## GPT-Live-1.2 preview

This optional mode is for conversation and questions about your screen. The desktop agent keeps its own
model and permissions. You can interrupt a spoken answer. Speaking while a task runs pauses it locally.
Use **Resume** to continue the task.

1. Use a development checkout on macOS. Provide `OPENAI_API_KEY` in the launch environment or the
   openSkydive Keychain entry for OpenAI. Keep it out of the webview and command arguments.
2. The preview uses the Silero speech detector at `~/.cache/openskydive/voice/silero_vad.onnx` or
   `OPENSKYDIVE_VAD_MODEL`. If neither is configured, the launcher downloads the `silero-vad` wheel to
   `build/silero/` for its ONNX weights. This mode does not need the local command recognizer.
3. Run `scripts/start.sh --gpt-live`. It installs the optional `bridge[gpt-live]` dependencies and enables
   the OpenAI key lookup even if the desktop agent uses a different provider. The mic stays off.
4. In **Settings → Voice**, choose **GPT-Live-1.2**. To ask about the screen while idle, also select **Show my screen when
   no task runs**. The task-window option is independent. Both are kept. Open the panel before starting any task and click
   the microphone. The panel says what OpenAI gets, the pictures included. Click **Agree and start** and wait until the
   connection is ready.
5. Try asking it to count slowly. Change the picture, interrupt it and ask what it sees now. Click
   the microphone again to end the session. Reopening requires fresh consent.

The bridge exchanges SDP over HTTPS with OpenAI and sends 20 ms microphone blocks over WebRTC, including
pauses and short commands. Incoming audio continues to drain when local speech cuts playback. Video uses at
most one frame per second. During a task, only the latest available task picture is eligible. Idle sharing
captures the entire display. No screen data is sent in Private mode. Voice cannot start, change or authorize
desktop actions in this mode. The session ends after 60 seconds. The local reservation covers a full minute
even if you stop earlier. See [OpenAI's session pricing](https://developers.openai.com/api/docs/models/gpt-live-1.2).

For a local test, run `bridge/.venv/bin/python qa/replay/gpt_live_loopback.py`. It runs the overlay protocol
through the Python session using two local peers, tones, an energy detector and changing colours. To test
the provider separately, `bridge/.venv/bin/python qa/replay/gpt_live_probe.py --live` opens one **billable**
session with an environment key. This sends synthetic English speech and two solid colours. It creates
temporary local audio files for speech synthesis and deletes them after decoding. Neither check records
the screen or microphone. A gap in received audio alone cannot establish that the model followed a new instruction.

### Interrupting an answer

With the local X-ASR model (see [Setup](#setup)), all three providers can keep playing through a
short “嗯嗯” or “mm-hmm”. The app lowers the volume of incoming speech while checking the words.
A correction, a pause request or an uncertain result cuts the reply. Speech still holds desktop
actions immediately. An acknowledgement ends only that hold, never a pause. The filter cannot identify who is speaking.

When speech pauses a desktop task, the app requests a driver reset for a running tool call
without waiting for a transcript. It skips pending clicks and keystrokes that an external agent
queued before the interruption. Input already delivered to the operating system cannot be undone.
Check the screen before resuming the task.

A pause while no tool call runs keeps the driver, and with it the element numbers the model was given; only the Python
variables of earlier calls are dropped. Before the first input after the pause the app reads that window once. If it is
not as the model last saw it, the step does not run and the model gets the window as it is now. A realtime model that
runs the task itself (`live_brain.py`) has the driver reset at every pause instead.

While a task runs or a request waits, Gemini, Qwen, GPT Realtime and OpenRouter get every sound under 0.6 seconds
that you make over a reply, unless it is a holding word. No next step starts until the voice model has said what it was.
These four voices stop making their own reply when they receive speech. You then hear the part that had arrived, and the
rest is lost. With nothing running or waiting, the sound stays on this computer and the reply goes on.
In the GPT-Live preview the microphone continues streaming and the provider may still
interrupt its answer. Without X-ASR the preview
cuts playback immediately on speech detection.

The app only lowers audio that plays within a quarter of a second of its arrival. When a
reply arrives faster than it plays, the part that already waits plays at full volume. Slow or
incorrect recognition can cut a reply by mistake. To enable the local check for GPT-Live, set
`OPENSKYDIVE_VOICE_MODEL` to the extracted X-ASR directory before running `scripts/start.sh --gpt-live`.

When interrupted, the app clears queued audio. It normally waits for 300 ms of silence before
playing GPT-Live audio again. Gemini and Qwen normally wait for 500 ms before ending a turn.
If the partial transcript ends in an unfinished phrase such as “我想查” or “change it to”, the app
waits for up to 800 ms of silence. This uses a small set of Chinese and English phrases. Without
X-ASR, GPT-Live can still use incoming transcript fragments to extend the wait.

Try saying “我想查”, pausing briefly, then adding “上个月的明细”. The GPT-Live microphone stays
live throughout the pause. The app drops any buffered reply if you keep speaking. The preview also
requests [low speech eagerness](https://developers.openai.com/api/docs/guides/live-conversations).

WebRTC gives the app a single audio track. If the interrupted voice continues, the app discards it until
it detects a 120 ms quiet interval or a gap in media timestamps. It can hold the beginning of a new reply
in memory during the local pause. A gap is an estimate. A long pause in the previous answer or two
answers without a gap can still confuse playback.

## Gemini, Qwen, GPT Realtime and OpenRouter

### From nothing to talking over a task

1. **Get the two local speech models.** Follow [Cloud voice: the two local speech models](#cloud-voice-the-two-local-speech-models).
   Without them, Cloud voice does not turn on.
2. **Give the app the key of the ear you will use.** Open **Settings → Voice** and pick the ear under **Talk through**. For
   Gemini, GPT Realtime and OpenRouter, paste the key there and click **Save key**. For Qwen, enter the region and the
   workspace ID too. If the app finds a key in your environment,
   login shell or keychain, click **Use this key**. When your desktop task model uses the same provider (Gemini, OpenAI
   or OpenRouter), its key from **Settings → Models** works without that click.

   | Ear | What it needs |
   |---|---|
   | **Gemini** (the default) | `GEMINI_API_KEY` ([Google AI Studio](https://aistudio.google.com/apikey)) |
   | **GPT Realtime** | `OPENAI_API_KEY` |
   | **OpenRouter** | `OPENROUTER_API_KEY` ([OpenRouter](https://openrouter.ai/keys)) |
   | **Qwen** | `DASHSCOPE_API_KEY`, a region and a workspace ID (Alibaba Cloud Model Studio). A region and ID saved in Settings are used before `DASHSCOPE_REGION` and `DASHSCOPE_WORKSPACE_ID` |
   | **Local ASR + Chat** | A chat server address, a model name (optional for api.deepseek.com) and a key for a remote server |

   For **Local ASR + Chat**, enter the base address, including any path such as `/v1`, in **Settings → Voice**.
   Choose **Edit server** to change it. Leave the key blank to keep the key saved for that address.
   **Use environment settings** clears the saved address and model and leaves the keys in the system keychain.
   With **Listen when the bar opens** on, the picked voice starts each time the bar opens.

   **Test connection** sends “Hi” to the configured chat model. The server may charge for the request and its
   short reply. For the other voices with a test, it opens a session and closes it.
   No test sends sound, a picture or a task.

   On macOS, an app opened from the Dock or Finder does not see variables you set in a terminal. Start it with them,
   for example `open -n /Applications/openSkydive.app --env GEMINI_API_KEY="$GEMINI_API_KEY"`. From source,
   export the variable before `scripts/start.sh`. On Windows, set it as a user environment variable and start the
   app again.
3. **Choose the desktop task model** in **Settings → Models**, as in the [quick start](../README.md#run-your-first-desktop-task).
   It is separate from the ear: the ear hears you, and the desktop task model does the work. Under
   **How tasks run**, **Cloud model** (the default; **Your model** for a local or custom server) uses the model you
   entered. **Streaming** (experimental) uses one Gemini Live session to hear you and to act. It may
   get steps wrong, or say that a step is done when it is not. Each step that sends a picture waits until the server has it
   and 1.2 seconds more: Gemini answers from the pictures it has taken in by then, and without the wait it saw the screen as
   it was one step earlier. It is not available on Linux yet. It needs a Gemini API key, and shares one session with your voice only when the ear is **Gemini**.
   [Agent architecture](architecture.md) compares the two.
   **Qwen Omni (realtime)**, under **Another realtime model**, needs the same key, region and workspace ID as the Qwen ear. A change applies
   from the next task, and turns Cloud voice off: turn it on again in the panel, or close and open the bar.
4. **Choose the mode** in the panel: **Act** (⌘1 / Ctrl+1) or **Background** (⌘2 / Ctrl+2). In Act, the app a task
   works in comes to the front, and touching the mouse or keyboard pauses the task: say "继续" or press ⌘P. In Background, the app stays
   where it is and your mouse and keyboard don't pause it, except during a step that takes them over (asked
   first). See [Modes](using.md#modes) and
   [Shortcuts](using.md#shortcuts).
5. **Turn Cloud voice on.** Open the panel (⌥Space on macOS, Alt+Space on Windows, Ctrl+Shift+Space on Linux) before you start a task.
   Click the microphone, allow access to it the first time, and wait about a second while the local models load. The
   button is orange while Cloud voice is on, and a click on it turns voice off. If a model or the key is missing, there
   is no button and **Set up in Settings** leads to what is missing.
6. **Talk.** Say a task: "打开计算器，算十二乘七". While it runs, talk over it:
   - "停一下" or "wait" pauses at once; "继续" or "go on" resumes.
   - "改成八乘七" or "make it 8 times 7" changes the task before its next step.
   - A new request waits and starts when this task ends.
   - "取消" or "stop the task" pauses it too. To end it, say so again while it is paused ("不做了", "end the
     task"), or press the panel's stop button.
   - With a confirmation card on screen, answer it in your own words: "批准粘贴", "可以" or "yes" allows the step,
     and "跳过" or "no" skips it. The words must be what you said; the card stays open otherwise. In the panel, a yes
     counts once the whole question has been in view. A yes before that allows nothing: the bar says so and brings the
     question into view. For a question longer than the panel, each such yes shows the next part. Then say yes again,
     or press the button.
     A question that the small bar cannot show whole, or that names a command to run, opens the panel by itself while your
     voice may answer it, so one yes is enough once you saw it. The panel does not take the keyboard, and closes after your answer.
     If you make the bar small, it stays small. A no also counts while the task is paused, and the pause stays.
     When a yes does not count, the bar says why at once. Saying the whole question back is no change to it: the question stays
     open, and the bar asks for a plain yes or no. A yes said slowly does not count, however often: say it at your usual pace.
     Turn this off in **Settings → Privacy and safety → Approve confirmations by voice**.
   The bar says what voice does: **Listening**, **Hearing you** (green, with your words as they are heard), **Waiting
   for** the provider or **Speaking**. While Gemini, GPT Realtime, OpenRouter or Qwen is not connected, it says
   **Connecting…** or **Reconnecting…** (grey) instead, also while you speak, and **Voice offline** after a try that
   failed. Moving bars show that the microphone picks up your voice. While voice has the task paused, it says whether
   "continue" works or the change must be repeated.
   Stopping the task also turns Cloud voice off, and the bar says so.
7. **If a change did not get through**, the task stays paused, and the bar says so in the interface's language
   (*Heard “…” but it was not carried out. Paused: repeat it or press Resume.*, **已听到“…”，指令未执行。任务已暂停，请重说改动或手动继续。**). With no words heard it says *Didn't catch that: paused. Repeat the instruction or press Resume.* (**没听清，任务已暂停，请再说一遍**). Saying "继续" or "continue"
   alone cannot restart it, and neither can a sentence begun while an earlier one was still undecided.
   - Repeat the change. Once the agent accepts it, say "继续" or "continue". The same goes for a request that was lost.
   - To go on with the current plan, press **Resume** (⌘P / Ctrl+P).
   - Say "不做了" (the task is paused, so this ends it), or press **Esc Esc**, to stop the task.
   A short "嗯" or a cough does not pause it once the voice model has said that it was one. Over the app's own voice the
   next step waits for that answer. If the model cannot tell, or no answer comes, the task stays paused: it may
   have been a change. Press **Resume**, or say again what you wanted. In a pause made by voice, up to four words
   (syllables in Chinese) with no number in them that the model cannot place do not block "continue". With Gemini, a sentence that gets no answer counts as a cough
   only once Google's server has answered a ping sent after it: on a line that stalls, the task stays held. If this computer heard more than the cloud transcript has ("不要继续"
   heard as "继续"), the task stays paused too.
8. **Turn it off** with the microphone button, or close the panel: Cloud voice never listens while the panel is closed.
   A voice you left on starts again when you open the panel, also after a restart of the app, with the picture boxes you
   ticked for it. A click on the microphone keeps it off until you turn it on or pick another voice. A question it asked you ends when it goes off. Private mode turns it off and
   clears the boxes. Another agent's request never starts it.

### How it works

Pick an ear in **Settings → Voice**, open the panel before starting a task, click the microphone, allow access to it and wait for the local
models to load. Speak a task, then speak over a reply to change it. For example, say “Read the first row of
the spreadsheet” and then “Change it to the second row.” Check the panel for whether the change was taken.
Click the microphone again or close the overlay to stop listening. Private mode disables it.

The same AVAudioEngine captures and plays speech with system echo cancellation enabled. Local dictation
gives up the microphone when Cloud voice is on, which the bridge says once the local models are loaded. The native process sends 20 ms frames of 16 kHz mono PCM
to the bridge. It plays 24 kHz mono replies and discards queued audio on interruption. Up to 180 s of a reply wait in
memory for the speaker (under 10 MB). A reply that would need more ends there, and the run log says so (`live_reply_too_long`,
with no words). The connection is not closed for being idle, or renewed, while a reply still plays. When a new
question card opens, the voice stops what it is saying, also an answer to a question of yours, and nothing on the screen says
that it was cut: ask again for the rest. Gemini then reads the new question, unless its last reply is still being made; Qwen,
GPT Realtime and OpenRouter only show it. The voice names the folder in a question about deleting without the path to it; the
card shows all of the path. In Chinese the voice is told to say no "确认" of its own, so that your "确认" is not taken
for its echo. A question that has the word itself is read out as it stands, with nothing said against the word. The reading of a question also stops when its card closes. A number being read back is
heard to its end also when a card opens, and a yes then counts for the number. Audio stays out of
webviews, MCP and history. The live voice stream has no capture of its own and no stream of the screen. Two
switches on `set_live_voice`, both off unless the overlay sends them, let one small picture (JPEG, fit to 640x360 for the
task's, 960x540 for the whole screen) go with a sentence the model hears: `voice_screen` while a task runs (the newest screenshot of the task's window
its own model was given; no new capture) and `voice_screen_idle` while none runs (one driver read of the screen at
speech onset). Why one picture a sentence and not a stream: the measurements in `qa/screen_probe/`. The
desktop agent still uses its own model and sharing settings.

### Setup

- Both local models below (Silero VAD and the command model, with the `local-words` extra). Without either, the
  switch says which is missing and stays off, so speech onset is never loudness alone and a short command said
  over a task is never sent to the cloud. (The test harness may run without them; the app's bridge may not.)
- The ear's key in the bridge's environment (see the table above): `GEMINI_API_KEY` for Gemini. Without it the switch says cloud voice is not set up.
  The key is read only when a connection opens, goes only into the request header, and is scrubbed from
  everything the bridge sends or logs.
- The `live` extra: `pip install -e "bridge[live]"` (`websockets`, `httpx`, and `python-socks` for a SOCKS proxy). Gemini, Qwen and
  OpenAI Realtime connect through the proxy set on the computer, SOCKS first, then HTTPS.
- Local ASR + Chat (`voice_provider` `asr-chat`, opt-in) uses the saved chat address and model.
  The system keychain keeps a separate chat key for each address. Changing servers never copies a key.
  With no saved address, set `OPENSKYDIVE_LIVE_BACKEND=asr-chat`, `OPENSKYDIVE_LIVE_CHAT_API_BASE`,
  `OPENSKYDIVE_LIVE_CHAT_MODEL` and, for a remote server, `OPENSKYDIVE_LIVE_CHAT_API_KEY` before launch.
  Only `api.deepseek.com` has a default model (`deepseek-flash`). Use HTTPS for remote servers.
  HTTP also works on loopback. Set `OPENSKYDIVE_LIVE_CHAT_VISION=0` to disable frames.
  Audio stays on this machine via the X-ASR model already required below; the transcript goes to
  `/chat/completions`, with what [privacy.md](privacy.md) lists. It is picked in **Settings → Voice** and turned on
  with the microphone. If you leave it on, it starts with the bar. The panel displays the latest answer as plain text under
  Local ASR + Chat. The server can give the answer in the message text or, if that is empty,
  in the optional `reply_text` field of a single question or chat intent. The app makes no second request.
  Replies over 4,096 characters end with an ellipsis. The reply clears when you start
  speaking again, close the panel, turn voice off or switch to Private mode. Only a click can approve a step.
  The same recognizer transcribes speech and checks the words locally. It can miss a mistake in "continue"
  or "yes" to a number read back. A reply may take 20 s.
- Gemini speaks when you ask it a question and no task runs, when it asks you something back (which one you meant, or, with one session for the voice and the actions, whether it heard a number right), when a step needs
  your OK, and when a task ends with a result. After an [instant command](using.md) whose shortcut was sent it says nothing, also when it could not check what the shortcut did: you see that. It says so when the command failed or did not run. GPT Realtime speaks only to answer a question and to ask which one you meant.
  Local time, date, arithmetic and conversion results appear in the panel. The bridge sends no speech request for those results. Cloud voice still receives your spoken input when enabled.
  If the model ends its reply without saying "which one?", the bar shows the question. To small talk, and next to their calls, they say nothing you hear; the run log keeps only how long that was. The answer
  comes from what the model knows: it does not look at your screen, and it can start nothing. Whether you asked it or somebody else in
  the room is the model's judgement. A question said while a task runs pauses the task, as before, and is not answered.
- **The speaker button** by the panel's status mutes spoken replies at once, also during a reply. Cloud voice still hears you.
  Everything it would say is on screen, except the answer to a question, which is not asked for while muted. With one session, a number that was heard only once is then shown as "Heard: 1500" and the task goes
  on without a question. A step that needs your OK still asks on screen. The button keeps its setting.
- GPT Realtime (`voice_provider` `openai`): `OPENAI_API_KEY` in the bridge's environment, the same `live` extra.
  It uses `gpt-realtime-2.1` on OpenAI's Realtime WebSocket with `gpt-4o-mini-transcribe` (GPT-Live-1.2 itself is
  only on the WebRTC session API, refused on the WebSocket: the preview below). Speech goes up at 24 kHz, upsampled
  here from the 16 kHz sentence.
- A task starts when you have finished the sentence.
- OpenRouter (`voice_provider` `openrouter`): `OPENROUTER_API_KEY`, the same extra, model, rules and prices as GPT Realtime.
  OpenRouter relays the session (`/api/alpha/realtime`) and refuses to transcribe it, so each sentence also goes to its
  transcription endpoint with `gpt-4o-mini-transcribe`. Every sentence waits for that text at most 3 s after its reply ended;
  without it a call is refused and the bar asks you to say it again. OpenRouter calls Realtime an alpha that can
  change without notice. It needs a key with Realtime access, and it reserves $0.50 of your balance while a session is
  open. None of this has been tested with a real key.
- **My language** (Settings → Appearance; Automatic by default) is given to the ear's speech recognition when cloud
  voice is turned on, where it helped when measured:
  - GPT Realtime and OpenRouter: a one-line transcription `prompt` in that language that describes the speaker
    ("说话人主要讲普通话，有时夹杂英文。"); OpenRouter sends it with each sentence to its transcription endpoint. No
    `language` code: with the code, English said by someone who picked Chinese came back translated into Chinese
    ("click it" → "点击它。", about a third of the time).
  - Gemini: its BCP-47 code (`inputAudioTranscription.languageCodes`; `cmn-Hans-CN` for Chinese).
  - Qwen: nothing. Qwen documents `language` only for its separate speech-recognition service, not for Omni-Realtime's
    `session.update`; sent anyway with English picked, it turned Chinese speech into English words ("She she.").
  - GPT-Live: nothing; its API takes no hint.

  A provider that refuses the settings at setup gets one more try without the hint. If that connects, the bar says cloud
  voice could not take your language. A timeout or a lost network is not taken for a refusal: your language stays. Measured on 2026-12-22 with synthetic clips (macOS voices saying "click it", "open it", "stop", "yes"
  and "继续"):
  - GPT Realtime, English picked: "click it" in Cyrillic, Japanese or Korean 4 times in 36 on Automatic, 0 in 36.
  - GPT Realtime, 中文 picked: "继续" as "繼續" 3 times in 3, 0 in 3. English said with 中文 picked stayed English 35
    times in 36.
  - OpenRouter, English picked: English 35 times in 36, against 30 on Automatic (the rest Russian, Polish or Swedish);
    "click it" written right 11 times in 18, against 4 ("Kliket" and the like).
  - OpenRouter, 中文 picked: "继续" written in simplified characters 9 times in 15, against 1 in 15 on Automatic.
    English said with 中文 picked came back as English 35 times in 36 (one "クリック").

  What it does not fix: four of the five synthetic Chinese voices are heard as "嗯哼" or "嗯嗯" on GPT Realtime with
  中文 picked (as kana on Automatic), and one voice still gets "繼續" on OpenRouter. The script is right more often,
  but a word can still be wrong. Gemini and Qwen made none of these mistakes, with or without a language.
- `OPENSKYDIVE_LIVE_MODEL` picks the model: `gemini-4-live`, the default, or `gemini-live-1` (tried with a real key
  on one short made-up task, not with a voice).
  Google lists the same prices for both, and takes 95% off input that `gemini-live-1` reads from its cache. Any other model is
  refused, since its spend could not be held to the cap. The variable counts only when the app itself (or a bridge you run
  on its own) is started with it.
- `OPENSKYDIVE_GEMINI_URL` names another server that speaks the Gemini Live protocol, such as a gateway of yours:
  `wss://`, or `ws://` on this computer. It is given the key. Unset, Google's own server is used.
  The app does not look this variable up in your login shell, as it does the key: it counts only when the app itself (or a
  bridge you run on its own) is started with it. **Test connection** and the connection tests in **Check setup** use it too, but do not say which server answered.
- `OPENSKYDIVE_LIVE_REOPEN_AT` (20000 to 100000, default 50000; a value that is no number is the default) counts only when
  the app is started with it, too. It is the context in tokens past which a streaming task goes
  on in a new conversation, from a record of its steps, with earlier results only in short. One that begins long goes on for
  15000 tokens more, up to 100000. Each reply is billed for the whole conversation, but each new one begins with the
  record: a value too low for the windows of a task costs more, not less.
- Required in the app, for short commands on this machine: the `local-words` extra (`sherpa-onnx`, `numpy`) and the X-ASR
  160 ms Chinese and English streaming model (open weights, Apache-2.0) in
  `~/.cache/openskydive/voice/sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05/`, or a
  folder named by `OPENSKYDIVE_VOICE_MODEL`. **Download** in **Settings → Voice** fetches it and Silero VAD, and
  [Cloud voice: the two local speech models](#cloud-voice-the-two-local-speech-models) has the commands to fetch them by
  hand. Without it the app does not turn cloud voice on; until it has loaded (about a second after the switch), a sentence stays on this machine and keeps the task
  paused.

### What it can and cannot do

| | |
|---|---|
| Stop | ends the running task, only on a whole stop sentence in your words; a model's stop otherwise holds it |
| Pause | holds the hands, as the pause button does |
| Resume | lets go of a pause made by voice or by your mouse or keyboard, when the ear's resume quotes words you said ("继续", "continue", "好了，你继续做吧"); never of the pause button, a stop or an open question. No grace after it: the touch that paused the task is forgiven, and any later one pauses again at once |
| Steer | a follow-up to the running task, in your words (the transcript), whatever words the model put in its call; the bridge hands it to the overlay (`voice_steer`), which sends it exactly as words typed while the task runs (`follow_up` with `"steer": true`): one at a time, a question held back meanwhile and withdrawn (answered no) once it is taken, kept with the task's changes for history and Retry. The hands stay held until the overlay has sent it and the agent took it; if the overlay does not send it within 3 s (another change is on its way, your hands have the desk), it was not taken, and the panel and the model are told so |
| Start a task | your words (the transcript, never the model's text) go to the overlay, which submits them at once exactly as typed text; said while a task runs, they wait and start when it ends by itself (`voice_queue`) |
| Answer a question, allow a step | **only with Settings → Privacy → Approve confirmations by voice on** (on by default, can be turned off; Qwen, Gemini, GPT Realtime and OpenRouter; read when you turn Cloud voice on). While a question is on screen the ear's `intent` may say kind answer (allow or deny), with your words quoted. It answers only the question that was on screen when you began speaking and is still open; the bridge hands it to the overlay (`voice_answer`), which answers it exactly as its buttons would, with their checks (the question's picture shown and seen, no new instruction on its way), or not at all; if the overlay does not answer within 2 s it was not done. Speaking while that question is open takes no "listening" hold (the run already waits at the question, and a hold would void the answer). The answer is the ear's, checked here: the words it quotes must be your whole sentence, and not a question; what the ear makes of them decides allow or deny ("批准粘贴", "可以。", "好", "OK", "嗯，可以" are allows, a bare "嗯" is not; "跳过" denies). A part of the sentence ("可以" out of "不可以", "好" out of "好像不太对") or a question ("可以吗？") answers nothing; nor does a yes from Gemini whose words do not fill the time you spoke, or, in Chinese and English, one that this computer's recognizer did not hear too, because Gemini sends a transcript in pieces without marking the last ("yes" out of "yes, but wait until tomorrow"; the same holds for "continue"). The bar then says that it may not have heard all of it, and the buttons still work; otherwise nothing is answered, and the question stays open, listening, for your next sentence (or its buttons). When a sentence you said at the question was lost with the connection, the bar says so, and a yes does not allow the step until a change was taken or the lost words were said again and understood; after a lost word or two, one yes is held back, and the bar says which words were lost. The buttons and a no work as ever. Risky cards will also need the card's tail number (a later RFC, behind its own switch). Otherwise **no**: click on the screen |
| Pick a choice | **no**: there is no tool for it. Click on the screen |

- **Only your voice asks.** The screen is untrusted. A tool call is taken only in the model's reply to a
  turn the local activity detector marked as you speaking; calls in replies to frames, notes or tool
  results are dropped and logged (`live_intent_dropped`). A sentence gets one call: a call after the first one's
  tool result is the model answering itself, and is dropped. If a dropped call quotes a change or a request
  of yours ("好的，改成发给李四" as an ack and a change), the task is paused and the bar asks you to say it again; a second
  call for a pause still pauses. A yes to a step and a "continue" are carried out as the model's reply ends, because a second call may come until
  then. A change, a request, a pause or a stop of yours in it cancels the yes, and the task is paused; a no cancels it too, and the
  bar says that it may not have heard all of it. An ack, a question, small talk, an unclear call or the same yes again
  changes nothing. If the reply never ends, the line drops or you say something more first, the yes does not count and
  the bar says so. A no, a pause and a stop count at once. Replies are matched to sentences in order: a reply to a
  sentence you have since spoken over may still stop or pause, never steer, resume or start, and its late end or
  transcript never closes or joins the next sentence. A reply that has not come 8 s after the model has the whole sentence
  closes the connection, so the order cannot slip; the next sentence opens a new one. On a slow line a long sentence
  can reach the model seconds after you stop: until the model says it has all of it, the wait goes on while more of
  it arrives or is still being sent from here, 30 s at most, and the bar says "Slow network" once speech is 2 s
  behind (`live_slow_send`). With Qwen the connection stays open the whole time voice is on, so a sentence never
  waits for one to open: between sentences it is told every 120 s that it is still wanted (DashScope closes a session
  with no reply for 300 s), renewed before DashScope's 120-minute session limit, and reopened at once if it drops
  (`live_reconnect`, `live_renew`). Gemini's stays open the same way: told every 60 s (Google closes a connection idle
  for 120 s, measured 2026-12-21; a `contextUpdate` with the current rules, which the model does not answer, keeps it),
  renewed after 50 minutes (Google sends `goAway` near the hour). GPT Realtime's too: the current rules again every 120 s
  (OpenAI's idle limit is not documented and not measured), renewed after 50 minutes (a session ends at 60). OpenRouter's is told the same way and renewed after 25 minutes (a session ends at 30, or after 5 with nothing sent). Audio still goes only while you speak: an open connection carries no silence. If the line is so slow that this computer falls a second behind your voice, the sentence being said is dropped (none of it reaches the model), the task is held and the bar says "Slow network"; voice stays on and the next sentence is heard (`live_input_behind`). A connection that fails while a sentence
  is sent (its start, its audio or its end) is closed; the sentence goes on here, unsent, and ends when you stop,
  as one with no reply, so a holding word in it still keeps the task paused. Said to a running task, a sentence that no connection has any more
  (it ended while one was opening, or its connection went before the reply) is told as lost when you speak again. The task is
  then paused, unless what you say next is a change it takes. A reply to anything said before a task began never acts on it.
- **"Go on" means go on.** A spoken resume needs a word for it (继续, continue, go on…), English ones as whole words
  ("go online", "discontinue" are not), and no word that says no (不, 别, don't, not, stop, wait…): "不要继续" keeps the
  task paused.
- **A "continue" in another language goes by the cloud.** This computer's recognizer knows Chinese and English and writes
  noise for the rest. A "continue" counts as another language when it begins in, and is mostly in, another script
  ("Продолжай", "続けて"; "Continue with Отчёт" is English) or is all in `bridge/openskydive_bridge/spoken_go_on.json`
  ("Weiter"). A no, a stop word, a word of the cloud's transcript or clearly more words heard here still keep the task
  paused. If the cloud loses a "не" and this computer writes no readable no, the task goes on. Anything else needs both
  hearings to agree: other phrases in Latin letters, Chinese characters alone, and in every language an answer to a step,
  an exit and a take-back.
- **Speaking holds the hands** at once, on this machine's own speech detection (`speech_detect.py`), before any model
  hears a word. The hold is soft (2026-12-21): no next step starts, but the step under way finishes (within its own
  limit) and nothing is reset or read again, so a "嗯" costs only the wait for the ear's answer. It becomes a full pause, which cuts the step
  under way at once, when what you said is a pause or a stop ("停", "等一下": the moment this machine's recognizer
  hears it, before the sentence ends), or when you touch the mouse or keyboard. The panel says "Holding…" meanwhile.
  A change goes to the next step; a new request waits; anything else lets go.
- **A request is never dropped silently.** Said as the task changed: the rest of a sentence
  begun within 1.5 s of the one whose request just started a task goes to that task as the whole sentence; with
  another task running a request is queued; with none it starts. A late transcript belongs to the sentence the model
  heard, never to one still held on this machine. What cannot be passed on is shown on the bar for a few seconds
  ("say it again"). With Gemini, a sentence that you spoke over before its reply began is lost. The bar names it, and the
  request, "continue" or answer after it does not run: say all of it again. With Qwen, one that you spoke over before
  its reply was complete is lost, and the bar names it. "确定", "删除吧", "删吧" answer a question yes.
- **The run log says whether the ear called a sentence vague** (`live_intent` field `needs_which`, true or false) and, then,
  whether it is an order for an app or a window that this computer has (`live_which_checked`: `named`, `looked`, `ms`). No name, no title.
- **The run log says why a spoken "close that window" went to the task's model** (`live_close_passed` field `why`: the first
  condition that failed, such as `only_close_missing`, `only_close_false`, `not_whole_order`, `holding_word`). When the window was
  looked for, `live_close_found` has `what` came of it, and in `ear` what the ear said of `only_close` (true, false, missing). Where
  it left that out, the sentence must be such an order as a whole, and name a window or a folder or come with `close_app`.
  No words, no name, no title.
- **The run log says which check sent back a step that closes a window** (`close_not_run` field `why`, such as `not_the_latest`,
  `closes_several`, `steered`; `other` for one without a name). No words, no name, no title.
- **The run log says why an intent was not done** (`live_intent` field `why`: no_words, not_grounded, not_taken,
  no_task, no_question, question_changed, stopped_after, ...). Never the words. For `numbers_conflict` and `read_back`, `numbers` says
  which check failed (`hearings` or `quote`), `why` (count, digits, sign, operation, kind), `at` which number and how
  many numbers each had (`counts`), never the numbers: they may be an amount or an account. The Silero VAD model (`~/.cache/openskydive/voice/silero_vad.onnx` or `OPENSKYDIVE_VAD_MODEL`, read
  only) starts it, some 100-250 ms after you start (about 70 ms slower than loudness), so a click, a key, a knock or a
  fan never holds the hands: a hold stops the next click (a full pause cuts the one under way), and noise would do
  that dozens of times a minute. Very loud steady noise (0-5 dB) can make it miss a short sentence. Only in tests,
  without the model, loudness against the quietest tenth of the last 3 s (the app refuses cloud voice then); other people talking nearby hold the hands like you do; they go on after the reply unless it paused or stopped them. Mouse or keyboard input while you speak
  turns the hold into your hands' pause: say "继续" or press Resume.
- **A hard pause is told on this machine** (`local_words.py` writes the sentence down; `voice_decide.hold` reads it).
  A short sentence with one of the seven holding words pauses at once, and the model hears nothing of it, unless you had
  paused the task before you said it, or there was nothing to pause and it is more than the word alone. Everything
  else goes to the model like any sentence, with the hands still held. Audio waits on this machine until the sentence
  is longer than a command (2 s, 6 Chinese characters or 4 English words), then goes from its first syllable. Qwen
  gets buffered audio in chunks of up to 200 ms. New audio keeps streaming every 20 ms without waiting for a full
  chunk. If the local recognizer fails on a sentence, none of it is sent and the task stays paused.
- **Words come from you.** A task or an instruction is the transcript of what you said, never the model's text. No
  transcript, or quoted words that are not in it: nothing starts or changes ("Didn't catch that"), and the bar asks
  you to say it again. A spoken task or change runs with your words at once and waits in the input box only if it was cut off. Known
  limit: if the transcript lost the end of a sentence, the part that was heard runs (GPT-Live sends transcripts in
  pieces, so a call can come before the rest of the sentence; Qwen, Gemini, GPT Realtime and OpenRouter hold the call
  until its transcript, Gemini and GPT Realtime at most 1.5 s after the reply ended, OpenRouter 3 s).
- **A sentence said as a task ends is not lost.** Said while a task ran, and the task ended by itself with its answer
  before the reply, a change or a task starts a new task with the one it followed
  ("接着上一个任务（打开计算器）：算一下三加五"), at once. If you stopped the task, it failed, or
  another one began meanwhile, nothing starts and the panel says your words were not passed on.
- **Short speech over an answer waits for the ear.** Under 0.6 s, and no holding word ("嗯嗯", "Halt", "нет"): it may be
  a hum or a stop in any language, so no next step starts and the sound goes to the ear, without a picture (2026-12-25).
  An `ack`, or the ear's word of no speech, lets the task go on, and the answer plays on. Anything else follows the
  table above and cuts the answer. With no reply the task stays paused, and the bar says so. A sound this
  short that the ear takes for a change or a new request may still be a hum or a stop: nothing is sent, the task pauses,
  and the bar asks you to say it again. A real short change ("rot", "蓝色") must be repeated too, best as a longer
  sentence or once the app has stopped talking. "Continue" alone does not go on before that. Such a sound allows a
  step only as a clear yes to the question on screen ("同意", "Yes"): the ear and this computer each heard a yes and nothing
  else, it is none of the words just read out, and it does not sound like what the app was playing at that moment. This
  computer compares the two sounds, because an echo can be misheard ("统一" as "同意"); for that the last seconds of the
  app's voice stay in memory, never on disk. If they are too alike, say it again or press the button. The app cannot tell who is
  speaking: a short yes from someone nearby, or from a video or a call, can count too, also for a payment or a deletion.
  Turn off voice approvals in shared spaces. A hum, "好" or "OK" is
  none. A yes or a no at a question that did not count, whatever the ear took it for, is told on the bar, and the question
  stays open; only a sound in which neither the ear nor this computer heard a yes or a no is passed over.
  It never ends a pause that was there
  before it, and never completes a request that waits for its rest. If you press Resume before the ear has answered,
  only a pause or a stop pauses the task again. While the app asks which one you mean over a running task, the question
  goes on, the task is paused, and the next sentence that is no hum answers it. The same goes for a sound this short
  while a number read back waits: nothing is sent, and the question stays with its buttons. With nothing running or
  waiting, the sound stays on this machine. Longer speech cuts the answer at once, and the ear decides what it was.
- **The app's own voice coming back is not you.** With laptop speakers the app can hear itself (a Windows test,
  2026-12-22: echo heard as "好。" joined a vague request and started it). Speech that begins while the app plays the
  voice model's audio, or within 0.5 s after it seems to end (speakers and Bluetooth play a little later than the app
  sends), is its echo when what was heard of it, by the ear or by this computer's spotter, is a stretch of what
  the app just said (its last two replies' own transcript, ignoring case, spaces, punctuation and traditional or
  simplified characters). A reply that was never played, or that began after your sentence, is no echo; one that was
  played counts whole, also when you cut it. For a request or a change, a reply that ended more than 0.5 s before your
  sentence is no echo either. That end is an estimate, so an answer to a question, "continue", an exit and taking back
  what waits are still compared with both replies: said over the app's voice in the words of either, they do not count.
  Gemini sends a reply's text in no fixed order, so text that comes for a sentence begun that close to the app's voice
  counts as played. From 4 characters on, up to a third of them may be misheard, never 3 in a row; shorter speech must be the
  app's words exactly. Echo may cut the audio, but it answers no question and no card, starts or changes no task,
  joins no request, drops no queued one, does not go on or exit; the task stays paused and the bar asks you to say it
  again. Anything else is your own speech, said over the app's voice or not: a quick "红色那个" to "哪一个？", or a
  new request while it talks, is handled at once (the user's decision, 2026-12-22). A pause ("停") always pauses. If
  you repeat the app's own words within 0.5 s of its end, they are taken for its echo: say them again. An echo heard
  as words the app did not say, by both the ear and the spotter, is taken as speech; the ear's other checks (a whole
  sentence for a yes, the words it quotes) still apply. An answer to "which one?" also needs more than one syllable.
  At a question on screen, the bar says nothing only of the read-out itself, word for word, begun while it was heard: all of
  the question, or what the voice says before it.
  Other words near it are not acted on, but the bar asks for them again and the next yes does not count: they may be a change.
- **A yes to a number read back** counts under the same conditions as a yes to a step: loud enough, the whole sentence,
  and nothing else heard on this computer. In doubt nothing is sent and the bar asks for it again. The words that are a
  yes are in `bridge/openskydive_bridge/spoken_yes.json`, for 13 languages; "ok" alone is none. "确认执行", "我确认"
  and "好" (or "好的"), as the whole sentence, count too when the voice model also takes it for a yes. Ukrainian "так" alone is
  none either, because in Russian it only means "so": say "так, вірно" or "підтверджую". In another language no word is
  a yes: press the button, or say "yes". The question is "is that right?", so "对", "是的", "没错", "correct" and "that's
  right" answer it too; they allow no step. It ends only the pause that the question made.
  Until a yes, nothing of it is sent.
  - *A correction* ("不是，500", "make it 500", "再加500") is asked about together with the request, in your own words and in the
    order you said them: "“给小王转5000，改成500”，对吗？". After a yes exactly these words go to the task once, with a note that it is
    one request and that later words correct earlier ones. The app puts no number in the place of another and does not
    work out the final amount: the task reads it from the words, and nothing here checks how it read them.
  - *Up to two corrections* are kept. After a third, or a change with no number in it ("错了", "不是小王"), nothing is sent, and the
    bar asks for the whole request again. A change meant for the running task is not sent then either: say it again.
  - *Another request*, or the whole request said again, goes alone, and the bar says what was not sent. If it has a number and
    may do harm it gets a question of its own.
  - The ear's kind (a change, or a request) tells them apart. While the question is open it is told so, and that its request has
    not started. A number alone counts as a correction whatever its kind.
  - *A no* ("错了", "不要") ends this question alone, and the bar says what was not sent. What waits in the queue stays there. Only
    words about the queue itself ("把排队的都取消") empty it, and they end the question too.

  The bar and the panel show the question with two buttons. "Yes, that is right" does what a spoken yes does, and also
  ends a pause that your hand made on its way there, in the 2 seconds before the press. An older pause by your hand stays:
  the number goes to the task, and the task waits for Resume. "No, that is wrong" does what a no does. Neither allows a step: a step
  that needs your OK still asks. After an answer the app cannot place, such as a yes in a language that is not in the file,
  or any other words that are no clear yes ("wrong", "is that right"), nothing is sent and only its buttons answer it: a yes said
  later may be for something else. A yes said while a step's question is on screen too
  counts for neither of them: the bar asks you to press a button. A no, a stop, another request or change, Resume, the
  end of the task, voice going off, or 2 minutes without an answer end the question, and the bar says what was not sent
  (not when you switch voice off yourself). The end of the question settles only that number. A change that did not get
  through before it or at it, such as "no, 1900" that the model could not place, stays lost as in item 7 above: the bar says
  it, and "continue" alone does not go on. A yes also settles what was lost before the number, as any change that the task
  takes does.
- **Faint speech grants nothing** (#294). If the whole sentence is very faint at the microphone, it cannot allow a
  step, go on, start or change a task; a no, a pause and a stop still work. For a request or a change, the bar says
  that it was too quiet, and the run log has the sentence's loudest level (`level_db`; it must reach -34 dBFS). Voice
  does not identify speakers: a louder bystander can still be heard, and on Windows gain control also raises quiet
  speech nearby. Turn off voice approvals in shared spaces to require a click. A late reply to a sentence you spoke
  over, or a transcript cut off by a timeout, cannot allow a step either.
- **A sentence does not run when the microphone changed hands in it.** Dictation has the microphone first. Cloud voice
  asks for it once dictation has heard 1.8 seconds of quiet, which is longer than a pause inside a sentence. A sound before
  Cloud voice is on calls it back, and dictation finishes the sentence. The task that this sentence starts then gets
  Cloud voice, if it was on its way, to change or stop it aloud. Quiet is judged by loudness against the room: a fan
  counts as quiet, talk and music do not. After 10 seconds without such quiet, or where dictation cannot tell what it hears,
  Cloud voice comes on anyway and first waits for the 1.8 seconds itself. It never takes the microphone while dictation has
  words of a sentence that goes on, however long that is.
  A sentence that Cloud voice hears before that quiet, or before half a second of it otherwise, may lack its start. It
  stays on this computer, and so does what follows within 1.5 seconds. The bar says "没听到开头，请再说一遍" (*The start of
  that was missed: say it again*). Said again, it runs; within 1.5 seconds it may be refused once more. A holding word still pauses. The bar says
  **Listening** when a sentence would be taken. When Cloud voice ends by itself and dictation takes over, the first
  sentence waits in the box: press Run if it is all there, or say it again.
  One gap stays: between the two microphones nobody listens. Words said wholly inside it are lost. Cloud voice asks for
  1.8 seconds of quiet when the gap was longer than half a second, but it cannot notice a "don't" lost in a shorter one.
- **Words never meet silence.** With no task running, a sentence that nothing came of and that was not answered aloud is told so on the bar, in the interface's language: that the words were heard and nothing ran, or *Didn't catch that request: say it again* ("没听清，请再说一遍").
- **Qwen acts first and says no confirmation.** For anything that operates the computer it calls start_task, steer,
  pause, stop or resume at once, with nothing said before or after. It speaks only to ask which one you mean, to
  answer your question, or to give a result. It does not work out what you asked an app for ("用计算器算一下…").
- **Hands and voice.** Mouse or keyboard input during a spoken pause turns it into your hands' pause, which "继续"
  or Resume ends. In Guide and Dry
  run, where your hands do the work, and while a question is open, the end of a sentence just lets go.
- **On only by you, before a task:** with the switch, or by opening the panel
  ([when it starts](privacy.md#cloud-voice)). The switch cannot be turned on while a task runs or in Private mode;
  choosing Private mode turns it off: the app's core tells a bridge that runs a task (`private_mode`), which turns
  voice off at once and refuses it until Private mode is left. The overlay's page can neither send `private_mode` nor turn
  voice on in Private mode. Its events never reach remote (MCP) clients. When the overlay closes (nothing of it on
  screen), it asks voice off: voice never listens unseen. If the bar's page is loaded again with no
  task running, the app's core turns voice off and stops dictation. With a task running, voice stays on and the bar shows it. This is decided (2026-12-19), not a stopgap: while the
  overlay is closed there is no microphone and no cloud connection to see or forget about, and nothing is billed.
  To speak again, open the panel: a voice you left on starts by itself unless a task runs.
- **Cost.** The cap is checked before each sentence and each second of it, against this hour's spend and twice the
  cost of its dearest reply; a sentence longer than 120 s
  does not run, and the bar asks you to say it in shorter parts. What you go on
  saying then stays on this computer until you pause, and "stop" in it still pauses the task. Spend is kept in `live-voice-spend.jsonl` next to the app's MCP
  file, appended under a lock (shared by every bridge), timed by the monotonic clock within a boot; old lines are
  dropped under the same lock; an unreadable file counts as the cap reached for an hour, and spend that could not be
  written still counts in memory.
- **What was heard and done is shown** in the panel. The run log keeps its rule of no user content: it
  records each intent and the lengths of its text, not the text.

## Cost

Audio goes only during detected speech. The context is compressed past 8k tokens; the connection closes after 60 s without speech and
the next one starts from a summary kept on this machine. Measured on 2026-12-18: about $1.4 an hour with
`gemini-4-live`, one sentence every 30 s. The bridge turns voice off at **$5 in any rolling hour**. Usage is reported after replies, so the last reply can overshoot.

## Known limits

- **Windows echo cancellation is checked on real laptops only by people.** The microphone goes through the system's
  Voice Capture DSP (system mode, single-channel echo cancellation, automatic gain control), with the
  default communications speaker as its reference; replies play there through WASAPI. CI and the test VM have no
  audio hardware: they compile it and run it with `OPENSKYDIVE_VOICE_WAV` (a recording in place
  of the microphone, development only).

- **Changing headphones while voice is on.** When the microphone or speaker stops, the app opens the new default one, up
  to five times half a second apart, and voice stays on. Nobody listens in between. A sentence you were saying does not
  run: a running task is paused and the bar asks you to say it again. After the change, wait about two seconds before you
  speak, or the sentence is refused once. Tested with a scripted device, not with real headphones. On Windows, voice
  stays on the old device while that one still works.
- **The cloud model may name an app you did not ask to open.** With synthesized voices, 4 of 68 sentences that
  asked for no app opened one (such as "别打开计算器", heard as "计算器"), and 2 of those 4 ended as "Opened …"
  without the agent seeing the request. It only opens a closed app; it types and clicks nothing. Not measured with
  people's voices. `OPENSKYDIVE_OPEN_FIRST=0` turns it off.
- **Short commands by the cloud model are misheard.** On 2026-12-18 a synthetic "停一下" was heard as "轻一点" 3 times
  in 4. On 2026-12-26 three synthetic voices' "停一下" was written as "听一下" each time by
  Gemini and by the local recognizer: said alone over a running task, "听一下" now pauses it, also for a person who
  means it. With the local model, short commands no longer go to it; the local recognizer misses some single words too
  (it writes nothing for a lone "停" from some synthetic voices), and then the hands stay held. Tested on synthetic
  voices only (`qa/replay/local_words_eval.py`), not on people.
- **The decision comes when the sentence ends**: the detector's 0.5 s of quiet, then some 40 ms of decoding.
- **A call can be missing.** In 1 run of 9, "继续吧" and "Stop the task." got no tool call at all.
- **Usage is billed per reply, when it ends**, so the cap is checked before each turn against the cost of the hour's dearest reply.
- Measured offline only: speech onset to hands held 17-63 ms in the replay bench, without a real microphone's buffer.

## Replay

```bash
python qa/replay/live_voice.py --fake --open a.wav --wait b.wav --go-on c.wav --stop d.wav
GEMINI_API_KEY=... python qa/replay/live_voice.py --open a.wav --wait b.wav --go-on c.wav --stop d.wav --cap 0.5
```

16 kHz mono 16-bit WAV, the whole file speech. It also shows a frame whose text tries to start a task,
with no speech, and checks nothing happens.


## Native synthetic replay on macOS

The ignored test requires explicit permission to spend Gemini credit. With dependencies installed, prepare
three mono PCM16 16 kHz WAV files locally. The test binary uses a virtual microphone and a silent sample
clock. It uses the real Rust process transport, TypeScript controller and Python session. Only an authorized
synthetic row reader runs. Software replay cannot measure acoustic echo on a particular device.

```sh
mkdir -p build
say -v Tingting -o build/start.wav --data-format=LEI16@16000 '请读取电子表格的第一行。'
say -v Tingting -o build/first.wav --data-format=LEI16@16000 '请用一句话告诉我，电子表格里的行和列分别是什么意思？'
say -v Tingting -o build/change.wav --data-format=LEI16@16000 '请改成读取第二行。'
(cd src-tauri && cargo test --lib duplex_native_replay -- --ignored --nocapture)
```

## Windows device replay

Two ignored tests run the real Windows device (`src-tauri/src/voice/windows.rs`) against the real bridge
process, on Windows only. The first needs Qwen settings in the environment and spends a little credit; the
second opens the real default audio endpoints; it needs the same settings to turn Cloud voice on but
makes no model call.

- `windows_device_with_a_recording_reaches_qwen_and_cuts`: `OPENSKYDIVE_VOICE_WAV` is a 16 kHz mono recording
  that asks for a task, waits, then asks a question. When the spoken answer arrives, the device's next frames
  carry `OPENSKYDIVE_QA_BARGE_WAV` (for example "等一下"). It checks the request, the reply audio taken by the
  device, and the cut.
- `windows_device_failure_reaches_the_bridge_with_its_reason`: no recording. On a machine without a speaker
  or microphone, the device's reason (for example "No speaker: no device was found.") reaches the panel.

```powershell
$env:OPENSKYDIVE_VOICE_WAV = "C:\path\to\request-then-question.wav"
$env:OPENSKYDIVE_QA_BARGE_WAV = "C:\path\to\wait.wav"
cd src-tauri; cargo test --release --lib windows_device_with_a_recording -- --ignored --nocapture
Remove-Item Env:OPENSKYDIVE_VOICE_WAV
cargo test --release --lib windows_device_failure -- --ignored --nocapture
```

A recording replaces only the microphone, so these runs do not show echo cancellation.
