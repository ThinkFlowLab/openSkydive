[← openSkydive](../README.md) · [All guides](README.md)

# Agent architecture

openSkydive has two ways to turn what you say into clicks and keys. In one, the model that picks the actions gets
text. In the other, it hears your speech.

| Name | How it works | Settings → Models → How tasks run |
|---|---|---|
| **Cascaded streaming** | Your speech becomes text first. A separate brain model reads the text and picks each action. | **Cloud model** or **Your model** (the default) |
| **End-to-end streaming** | One live model hears your speech and picks each action. | **Streaming** (experimental) |

The names follow a [survey of spoken dialogue models](https://arxiv.org/abs/2411.13577). It calls a system end-to-end
when the main model itself understands and generates speech, and cascaded when speech passes through text on the way.
"Streaming" means that your voice goes out while you speak.

The overlay, the Rust core and the bridge around the agent are drawn in the
[README](../README.md#how-it-works). They are the same for both.

## What both share

- With cloud voice on, a speech detector on your computer pauses the task when you start to speak.
- A spoken task starts only when there is a transcript of your words, and that transcript is its text.
- Every action runs through the [agent's](jiuwen-agent.md) `computer_use` tool, with the same checks: asking first,
  pause and stop. In Act mode, touching the mouse or keyboard pauses the task, unless you turn that off.
- Neither sends a video stream while it works. The models get single screenshots. The separate
  [GPT-Live-1.2 preview](live-voice.md#gpt-live-12-preview) can send up to one picture a second. It has no
  control of your desktop.

## Cascaded streaming

```mermaid
sequenceDiagram
    actor You
    participant V as Voice model
    participant B as Bridge
    participant M as Brain model
    participant A as Your app
    You->>V: speech
    V->>B: transcript, and "this is a request"
    B->>M: the request as text
    loop until the task is done
        M->>B: next action
        B->>A: check, then click or type
        A-->>B: window text
        B-->>M: window text, and a screenshot when it asks
    end
```

The voice model is the "ear" in the [Cloud voice guide](live-voice.md). A typed task skips it, and **Dictation**
replaces it with speech recognition. The brain is the model you set in [Models](models.md), in the cloud or on your
computer.

**Pros**

- It works with any provider in [Models](models.md), or with a model on your computer.
- It works in Private mode, with dictation or typing. On Linux it runs typed tasks, and dictated ones where the system
  webview [recognizes speech](linux.md).
- It was faster on a sum in Calculator: 7.0, 7.1 and 14.6 s. End-to-end took 10.0 and 13.7 s and got one run wrong.

**Cons**

- It was slower on five of seven tasks, in runs before End-to-end began to wait after each picture (see below). A typical
  model call took 0.85 s, against 0.53 s.
- A spoken number that you correct can be refused. For "1231, no, 1232" the voice model quoted only a part of the sentence,
  and the bridge's number check refused all three runs.
  [#341](https://github.com/ThinkFlowLab/openSkydive/pull/341) accepts more of these quotes. An early version of it got two
  of three runs right, and the merged version has not been run in this test.
- One experimental brain on the same Mac took 34.8 s on the mail task, in a single run. A cloud brain took 13.0 s in that
  earlier round.

## End-to-end streaming

```mermaid
sequenceDiagram
    actor You
    participant L as Live model
    participant B as Bridge
    participant A as Your app
    You->>L: speech
    L->>B: transcript, and "this is a request"
    B->>L: the request as text, in the same session
    loop until the task is done
        L->>B: next action
        B->>A: check, then click or type
        A-->>B: window text and a screenshot
        B-->>L: window text and a screenshot
    end
```

The live model is Gemini Live. It has heard your voice, and the bridge also gives it the request as text, because a
task may start only from your transcribed words. A strict definition of end-to-end has no text step.

This design needs **Gemini** as the voice too. With another voice or **Dictation** the set-up is cascaded,
because only text reaches the live model. **Qwen Omni (realtime)** is cascaded too: it gets the request as text on its
own connection.

**Pros**

- It was faster on five of seven tasks. The mail task took 3.1 s against 4.8 s, and the form 3.1 s against 9.8 s
  (medians of the correct runs). These runs had neither of the app's waits: 0.5 s after each action, and 1.2 s after
  each picture (see Cons). We have not measured the two against each other with both waits, so this lead may be gone.
- One key and one provider cover the voice and the actions.
- The model sees a new screenshot after every action, or after a group of actions that it sends together.

**Cons**

- It can say that a task is done when it is not. It did so in three of its four wrong runs. Cascaded did so in one of
  its four.
- Each step that sends a picture waits until the server has it and 1.2 s more. Gemini Live answers from the pictures it has
  taken in by then: without the wait it chose each action from the screen as it was one step earlier.
- If the first read shows no response to a click, the app waits 1 second before reading again. If the window still
  shows no response, it waits another 1.5 seconds before the last read. Each read takes additional time.
  The model can still repeat a click if the page responds later or an unlisted control changes appearance on hover.
- It runs only on Gemini Live. It is not available on Linux and is off in Private mode.
- A reply is billed for the whole conversation so far: about $0.018 at 24,000 text tokens and $0.075 at 100,000. The
  bridge goes on in a new conversation past about 50,000 tokens, shortens one past 110,000, and actions stop at $3 until the
  agent restarts.

## What we measured

On 22 December 2026 both ran seven spoken tasks, three times each, on one Mac. Each got 17 of 21 runs right.
Each also heard "Don't open Calculator" six times and words meant for somebody else six times. No run did anything wrong.

| Median over the correct runs | Cascaded | End-to-end |
|---|---|---|
| Model calls per task | 6 | 6 |
| Time per model call | 0.85 s | 0.53 s |
| All model calls together | 5.7 s | 4.7 s |
| All reading, clicking and typing together | 3.6 s | 4.3 s |

End-to-end saves its time in the model calls. The likely reason for its longer reading time is the screenshot that
comes with its results.

These runs started a task before the sentence was over (early start), which the app no longer does. The end-to-end runs also left out the 0.5 s
that the app waits after each action, and the wait of 1.2 s after each picture, which came later. We expect the app to be
slower than these runs, with a smaller lead for end-to-end or none. Every run, the models and the other limits are in
[Benchmarks](benchmarks.md#spoken-round-22-december-2026).

## Option F: everything on the Mac (research)

F is not in the app. Its code and records are in a [draft pull request](https://github.com/Yunaik/openSkydive/pull/4).
It is a cascaded design with both models on the Mac: Parakeet turns speech into text, and Qwen4 35B-A3B (4-bit) looks at
a new picture of the window for each step and picks the action.

**Why we tried it:** nothing leaves the computer, and it was fast on web pages. The mail task took 4.0 s and the form
3.3 s, one run each.

**Where its time goes:** in a click test on targets that stay in place, each click took about
167 ms for the picture, 438 ms for the model and 388 ms to deliver the click. It made 59 clicks a minute with no wrong
click. With a model that took no time, the same steps would reach about 107.

**Why it stays research**

- It got 5 of 9 spoken tasks right on 22 December, one run each. Both sums failed.
- It opened Calculator after "Don't open Calculator", and again after words meant for somebody else.
- It sees one app at a time, and its model used 26.7 GB of GPU memory.
