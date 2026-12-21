# claude/acceptance-sync

This branch is a snapshot of the local build used for the voice and brain acceptance test on the maintainer's Mac.
Clone it to reproduce exactly the code under test.

**Not reviewed. Not for merge.** The pieces below go to `main` through their own pull requests and one combined
acceptance pull request. This branch is force-pushed whenever the snapshot moves to the next build.

## Current snapshot: v8.1

- Build commit: `5c3176fa` (merge of the pieces below, built 2026-12-21 16:21), plus this file on top.
- Base: `main` at `7a3bb1ba` (#277).

Included pieces:

| Piece | Commit |
| --- | --- |
| #272 | `d21d34ca` |
| #273 | `73efa3a4` |
| voice and ear line: Gemini Live ear `5bc34654`, the voice rule `bc724b2e`, GPT Realtime hand-over | `bbb327e8` |
| #258 | `5f1899ad` |
| A4 (Jiuwen path, element numbers) | `62ec0cde` |
| acceptance fixes: completion notice in colour | `bd27823f` |

Defaults in this build: the Gemini Live ear, and the "Your model" brain (for example
`openrouter/anthropic/claude-haiku-5.5`). GPT Realtime and Qwen can be picked in Settings.

Earlier snapshot: v6.1 (`534e0dea`).

## How to run it

```bash
git clone -b claude/acceptance-sync https://github.com/ThinkFlowLab/openSkydive && cd openSkydive
scripts/start.sh
```

Requirements and the Windows and Linux steps are in the README under "Run from source". Use Node.js 22.12 or later
in the 22.x line, plus uv, Rust and (on macOS) the Command Line Tools.

Keys come from environment variables (or the keychain, through the setup window). Set only the ones for the ear
and brain you test:

| Ear or brain | Variables |
| --- | --- |
| Gemini Live ear (default), Google models | `GEMINI_API_KEY` |
| "Your model" brain through OpenRouter (default) | `OPENROUTER_API_KEY` |
| GPT Realtime ear, OpenAI models | `OPENAI_API_KEY` |
| Qwen (DashScope) ear or brain | `DASHSCOPE_API_KEY`, `DASHSCOPE_REGION`, `DASHSCOPE_WORKSPACE_ID` |
