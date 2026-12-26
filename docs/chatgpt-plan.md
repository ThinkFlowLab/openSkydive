[← openSkydive](../README.md) · [All guides](README.md)

# Use your ChatGPT plan

With a ChatGPT plan, openSkydive runs tasks without an API key. You sign in once in your browser, and the tasks count toward the limits of your plan.

## What you need

- A ChatGPT account with a plan. OpenAI does not say which plans work in open-source apps. For commercial apps, its
  [help page](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) names Go, Plus, Pro and Business, and its
  [page for developers](https://developers.openai.com/siwc/quickstart) names only Plus and Pro. In a Business workspace, an administrator must
  allow plan use for the app.
- A browser on the same computer.

OpenAI's pages do not list the countries where a plan works in other apps. They say that OpenAI can refuse a request because of the region.

We tried the sign-in on 2026-12-26 with one account, from a Mac. OpenAI allowed the plan and listed nine models. Other accounts, plans and countries may get
other answers.

## Sign in

1. Open **Settings → Models**. In setup, choose a cloud model first.
2. Under **Provider**, pick **ChatGPT plan**, then choose **Continue with ChatGPT**.
3. Your browser opens OpenAI's page. Sign in, choose the account or workspace, and allow openSkydive to use your plan. You have 10 minutes, and **Cancel** in
   the app ends the wait.
4. Go back to openSkydive. It says that you are signed in, shows the models and suggests one that your plan offers. Click into **Model ID** under **Another model** to
   see the others.
5. **Choose Save.** Until then your tasks run on the model from before, with its key. In setup the button is **Connect**, and it also sends the model one short
   request. Then openSkydive says **Using ChatGPT plan**. With **Streaming** or **Qwen Omni** on, Save does not switch: choose **Use** beside the plan's model too.

| Setup, before the sign-in | Settings, after it |
| --- | --- |
| ![Setup with ChatGPT plan picked and the button Continue with ChatGPT](../assets/appearance/chatgpt-setup.png) | ![Settings with Using ChatGPT plan, Manage usage, Sign out and the suggested model](../assets/appearance/chatgpt-settings.png) |

openSkydive renews the sign-in by itself. OpenAI ends it after 30 days without use. When you quit during a renewal, the task
and the windows end first, and openSkydive ends when the new sign-in is saved. That takes a second or two, and two minutes at most when OpenAI is slow. On a Mac it can also wait for your answer
to a keychain question.

**On a Mac, after an update,** macOS can ask whether openSkydive may use the sign-in that an earlier version saved in your keychain. The question
names `dev.thinkflowlab.openskydive`. Enter your Mac password and choose **Always Allow**. With **Allow**, macOS asks again later. With **Deny**, the task
ends and says why, at the latest when the token it has runs out. You are asked again only when you start a task or choose **Try again**. A saved API key brings up a question of its own.

## Voice needs its own key

A plan pays for the model that does the tasks. OpenAI's sign-in for open-source apps takes no audio. [Cloud voice](live-voice.md) needs a key of its own, also when
your tasks run on a plan. Dictation on your computer works without one.

## Limits and costs

- All apps that use your plan share its limits. **Manage usage** in Settings opens [your usage](https://chatgpt.com/settings/usage).
- When the plan has nothing left, the task ends and says so. openSkydive does not switch to an API key, also when one is saved.
- To go on with a key, choose **Use** beside another model in **Settings → Models**.

## What is sent and stored

Tasks and screen content go to OpenAI under your ChatGPT account. openSkydive asks OpenAI not to store the requests. The sign-in is in the system keychain, and no key
or token is in a file or a log. [Privacy](privacy.md) has the details.

## Sign out

**Sign out** in **Settings → Models** ends the sign-in at OpenAI and deletes it from the keychain. **Use another account** then signs somebody else in.
A task that is running keeps the token it has, which ends after an hour at most. Stop the task to end that too.
Another copy of openSkydive that runs on this computer notices the sign-out when you start a task there or open its Settings.
Until then it can use the token it has, for an hour at most: a task that already runs there does, and so does one that you start by cloud voice.

An entry for openSkydive stays in ChatGPT. To remove it, open ChatGPT's **Settings → Security and login → Sign in with ChatGPT**, select openSkydive and choose
**Disconnect** (it can be under **Manage connection**).

## Common errors

| What openSkydive says | What to do |
| --- | --- |
| The browser says "127.0.0.1 refused to connect" after you signed in | The app had stopped waiting: 10 minutes passed, or you chose **Cancel**. Choose **Continue with ChatGPT** again. The old page no longer works. |
| "ChatGPT sign-in was cancelled in the browser." | Start again and allow the access. |
| "openSkydive could not reach OpenAI." | Check the network and the computer's proxy settings. |
| "OpenAI's answer could not be verified" | Let the computer set its clock by itself, then start again. The clock may be at most 5 seconds behind. |
| "You are signed in, but openSkydive may not use your plan." | Choose **Continue with ChatGPT** and allow plan use. If OpenAI does not ask, your account may not offer it. |
| "Usage limit reached." | Wait until your plan has something left, or use another model. |
| "This ChatGPT account cannot use its plan in other apps." | Use an API key: [Models](models.md). |
| "OpenAI does not allow plan use here." | It can be the country or your workspace. Ask the workspace's administrator, or use an API key. |
| "OpenAI did not accept your ChatGPT sign-in." | Try again. If it stays, sign out and sign in again. |
| "ChatGPT plan use is not available right now." | Try again in a few minutes. |

**Check setup** in Settings says whether the plan can be used. In a terminal, [`--doctor`](setup-check.md) says the same, and `--doctor --ping` also asks the model.
