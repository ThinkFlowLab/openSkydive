[← openSkydive](../README.md) · [All guides](README.md)

# Privacy: what leaves your computer

This page describes what openSkydive sends, to whom, and what it keeps on your computer. The
[README](../README.md#what-leaves-your-computer) has the short version.

## Model providers

- **To the model provider you pick:** your task, and the screenshots and accessibility text of the apps the
  agent works in. In [Private mode](private-mode.md), only steps that pass the check run. Those steps read
  screenshots and accessibility text from the one app you share. Code written to get past the check is not covered; see
  [what Private mode does not guarantee](private-mode.md#what-private-mode-does-not-guarantee). With Ollama or LM Studio, model calls stay on your computer, unless you enter another computer's address: they go there then.
  Outside Private mode, a task's first request also carries the names of the apps running then (each with its other
  names and its number of open windows, not their window titles), on Windows the name of your default browser (so that
  "the browser" opens that one; only the name, which openSkydive asks Windows for at each task's start and writes to no log itself)
  and the language Windows is shown in, such as "English" (so that an app is named as the Start menu names it; not your region or keyboard), and, when the request names one app, that app's
  accessibility text, read before the model asks for it. The display language goes only with that list of apps, so Private mode
  does not send it. Later requests in the same conversation send the earlier messages again, the language included. When a step names an app that is not found (on Windows also when not every installed app could be checked for that name), or gives an app number that the driver does not have now, the names of the
  running and installed apps go to the model with the error, so that it can use the right one. On Windows openSkydive reads
  the installed apps' names from the Start menu's list of apps for that error: names, not paths, at most about
  6000 characters, and it writes that list to no file (only `OPENSKYDIVE_BRAIN_TRACE`, a debugging switch described below, can put it in one). A name
  the model then uses in a step or an answer goes where every step and answer goes: the driver's log, the history, and
  the voice that reads the answer out. On Windows, after each action that can open something (a named action
  or a double click), the names of at most three other apps that newly show a window go to the model with the result, each
  with up to two of its window titles (which can be titles of windows it already had open), so that it does not open the same file again. That line is also in the driver's own log, described below. In Private mode none of these names are read or sent.
  On Windows openSkydive
  also lists the running apps when you open its bar, before you ask for anything, so that your task starts sooner. That list has the apps' names, app and process identifiers, and how many windows each has, but no window titles. It is not sent
  anywhere, and the driver's own log, described below, keeps it. Private mode, a pause and a running task turn it off. When a step is refused because its window was not read, or its element
  numbers are old, openSkydive reads that window again and its accessibility text goes to the model with the error. With Cloud voice, a closed app that a
  spoken request in Act mode names may be opened and read before the model is asked (`OPENSKYDIVE_OPEN_FIRST=0` turns this off).
  On Windows that can also be a folder of yours or a Settings page: the names it shows, such as those of your files, go to the
  model as they do when the agent opens it. The voice model gets the fixed list of places, the same on every Windows computer, and
  nothing about yours.
  A typed or handed-over task that only says to open one app, folder of yours or Settings page opens it the same way, with
  any voice setting.
  For this, on Windows openSkydive also looks the named app up in the Start menu's list when no open window is its own.
  The installed apps that have its name in theirs ("Calculator (Beta)" for "Calculator") are not sent to the model, but the driver's
  own log, described below, keeps their names.
  On Windows the driver keeps the installed apps' names, ids and program paths in memory for 60 seconds. They are not sent.
  To tell which apps are closed, openSkydive reads the names and program paths of the processes that run on your
  computer: on Windows when a spoken request names an app that has no open window, on Linux each time it lists the apps, in every task and also with
  `OPENSKYDIVE_OPEN_FIRST=0`. On Linux it also reads their environment, and keeps only the variable that names the menu
  entry a process was started from. The paths and that variable are not sent or logged.
  For a Store app that Windows keeps in memory, it also reads whether Windows has suspended the process and the
  application IDs of the windows on your virtual desktops, for this check only. They are not sent or logged.
  Only the provider you select gets these requests, at the address below, with the key from the variable named beside it.
  When the app is started with `OPENSKYDIVE_GATEWAY_URL` set (your shell profile alone does not count,
  [models](models.md)), a provider with a key is reached at that address instead:

  | Provider | Address | Key |
  | --- | --- | --- |
  | OpenRouter (the default) | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
  | Anthropic | `https://api.anthropic.com` | `ANTHROPIC_API_KEY` |
  | OpenAI | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
  | Google | `https://generativelanguage.googleapis.com/v1beta/openai/` | `GEMINI_API_KEY` |
  | DeepSeek | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` |
  | A ChatGPT plan ([guide](chatgpt-plan.md)) | `https://api.openai.com/v1`, never the gateway | the sign-in described below, and no key |
  | Ollama | `http://localhost:11434/v1` (your computer), or the address you enter | none |
  | LM Studio | `http://localhost:1234/v1` (your computer), or the address you enter | none |
  | Custom server | the address you enter | `OPENSKYDIVE_API_KEY`, optional |

  Where a proxy is set on the computer, HTTP or SOCKS, these requests and the model check go through it. The proxy sees the
  address, and the content only if the address starts with `http://` or the proxy is set up to open HTTPS. A model on this
  computer, and an address that the proxy settings leave out, are reached directly.

  OpenRouter passes a request on to a company that runs the model you chose. For the default, `qwen/qwen4-35b-a3b`, openSkydive names
  the companies to try first (PrimeIntellect at its standard tier, Inworld, DeepInfra). `OPENSKYDIVE_HOSTS` names others, or `default` none.
- **A custom server** receives the same model requests, and its key if you gave one, at the address you enter. A key
  you save is kept in the keychain for that address and goes to no other. `OPENSKYDIVE_API_KEY` in your environment
  goes only to the server in `OPENSKYDIVE_API_BASE`. Each address is kept with its model in `settings.json` on your
  computer. A key saved by an earlier version stays with the server that was in use when this version first started.
  If `settings.json` was deleted, the app cannot tell whose key it was: enter it again.
- **The Qwen brain** is off by default. Only **Settings → Models → How tasks run → Another realtime model → Qwen Omni (realtime)** turns
  it on in the app, never another agent, a shortcut or something said; it cannot be picked without the DashScope
  variables below, and it is never used in Private mode, where your configured model runs, or in Demo. A change applies from the
  next task, and the panel shows which model a task uses. The app then hands `DASHSCOPE_API_KEY`,
  `DASHSCOPE_REGION` and `DASHSCOPE_WORKSPACE_ID` from your environment or login shell to the bridge it starts; they
  are not written to any file. A bridge run on its own (QA) is turned on by `OPENSKYDIVE_BRAIN=qwen-omni` instead.
  It replaces the jiuwen agent's configured model for desktop tasks. Each action of a task then sends
  the request and what the action read back, the app's window tree as text and a screenshot of that app's window,
  to the selected Alibaba Cloud workspace at `{workspace}.{region}.maas.aliyuncs.com` over WebSocket
  (`qwen3.8-omni-flash-realtime`, `DASHSCOPE_API_KEY` in the Authorization header, `DASHSCOPE_WORKSPACE_ID` and
  `DASHSCOPE_REGION` as for Cloud voice). Each screenshot rides on 0.2 s of silence, because the realtime API takes
  pictures only with audio; no microphone audio is sent by the brain. Every action still runs through the jiuwen
  agent's computer-use tool and asks first as any model's would. Spending stops at `OPENSKYDIVE_BRAIN_CAP_USD`
  (3 dollars by default) per bridge run.
- **A spoken sentence that the voice model did nothing with** goes as text to the task model's provider when Cloud voice only
  wrote it down ([when](live-voice.md)). This may be something you said to another person, or a TV. Sent with it are your words
  for the running task and for the requests that wait, up to 1,000 characters of each, and nothing from the screen. A
  password that openSkydive recognizes in them is taken out first. The answer only says what kind of thing the sentence is.
  The run log gets that kind and the time it took, no words. Nothing is sent in Private mode, or while another agent drives the task.
- **The check for deleting and paying** asks the task model's provider beside the work, in both modes. It sends your
  words for the task and the last ones before it in the conversation, and for a step that clicks or types also its
  title, its code, the code of earlier steps that it uses, the text of the app it works in and what was typed just
  before. Where that app is not on record, it is read once more. Nothing of a step that may type into a password or
  code field is sent, nor of a later step that uses such a step's code, and what was typed there is taken out of later
  titles, code, screen text, questions and logs while the task runs; it is kept in memory only. A password that
  openSkydive recognizes in your words ("the password is ...") is taken out of them before they are sent for this
  check; one said in another way ("X is my password") may not be recognized. Before it types a password that you gave,
  openSkydive asks the same provider two questions, in two separate requests. One has your words for the task without
  that password, and nothing of the window. The other has nothing of your words: it has the names of the app, its
  window or website and the field, and what the buttons, texts and links of that one window say, with their
  descriptions; for a web page that openSkydive can tell from the browser around it, only those of the page. A
  name or text that has a whole web address in a common form is left out, but an address in a rare form may not be
  recognised and is then sent. A name or text of a link is also left out if it has the name of a website or is a path
  alone, but not for a path written inside a sentence of the link. What an image is
  described as and all that is in a list or a menu are left out too: such elements are only counted. What a text
  field holds is left out, and so is that password where the window shows it. A text that the window itself shows,
  such as a message or your account name, is among them. In Private mode none of this is sent, and you type the
  password. Before it deletes an item in File Explorer on Windows, it asks the same provider whether you asked to
  delete it and in which folder you say it is, with your words for the task, without the passwords it recognizes in them, and, only when
  your words have it, the item's name. In those words it marks each name of a folder that the item is in, and whether a drive
  letter is the item's own. When Windows asks whether to replace a file and your words speak of replacing something, it asks the same
  provider in the same way whether you mean that file, and where you say it is. The file's name is told only when your words have it. The task's own model is told the paths of the items when several fit, without the name of your
  user folder; up to five names
  close to one that no open folder has; and the name of the item it chose when your words call it by another.
  After you say no to a step, it also asks the same provider about each later step of the task that clicks or types,
  or deletes an item, whether it is the same thing in another way: with your words for the task, the title of the step
  you said no to and the names of the buttons or items it was for, and the title, code, app and such names of the later
  step, not what a text field holds. Here a path in a common form is cut to its last name, and an item to delete goes by
  the name that the task's own model gave it. When this is asked together with the check for deleting and paying, the
  later step is sent as described for that check, with whole paths. This ends when you say something new. A step that may
  type a password is left out, and in Private mode nothing of this is sent.
  The steps of a task that another agent drives through MCP are sent in the same way, without what that
  agent said of the task, and only in Act and Background: in Private mode none is, and turning it on during such a
  task ends the sending for the rest of that task and takes back a question that waits for its answer. Nothing is sent
  when no such model is set up.
- **A password that you give in a request** is part of your words. In Normal mode openSkydive may type it for you
  ([when](using.md#normal-and-safe-mode)). Said with Cloud voice on, it goes as sound to the voice provider. Said or
  typed, it goes to the task model's provider, with your request, with the code of the step that types it, and again
  with later requests in the same conversation. On your computer it stays in plain text in the history, unless that is
  off or the task ran in Private mode, and in the computer-use driver's own log, in Private mode too. Both are
  described below. In what the bridge prints while it runs (its standard error), a password that openSkydive
  recognises in your words is replaced by `[redacted]`, and for this it is kept in memory until the bridge ends. To
  keep it out of all of these, do not give it: type it yourself.
- **My language**, when you pick one in Settings → Appearance, goes only to providers you already use: its name with
  each request to the task model's provider (and to the Qwen brain), and a language hint to GPT Realtime, OpenRouter
  or Gemini when you turn Cloud voice on. On Automatic nothing is sent, but
  a Chinese request in an English interface asks for English step titles. Cloud voice is told the interface's language
  with each question it reads out. A task another agent starts through MCP goes
  without it. The choice is kept in `settings.json`.
- **Streaming: one Gemini Live session for the voice and the actions** (experimental) is off by default. Only
  **Settings → Models → How tasks run → Streaming** turns it on in the app, never another agent, a shortcut or something
  said. It cannot be picked without a Gemini API key or on Linux, and it is never used in Private mode or Demo. While it is picked,
  the app hands `GEMINI_API_KEY` from your environment, login shell or keychain to the bridge it starts, for typed tasks
  too and whichever voice you use. A key you paste there is kept in the system keychain. A bridge run on its own (QA) is
  turned on by `OPENSKYDIVE_BRAIN=gemini-live` instead. The session that Cloud voice opens with Google then also chooses
  the desktop actions. When a task starts, Google gets the list of running apps with their window titles and, on Windows, which window is in front. The window in front is then read and shown to the model at once, unless the request names another running app by its own name ("Edge", not "my browser"). For each action it gets the request, the window tree of the task's app as text and a screenshot of that window, beside your speech. The two
  picture switches of Cloud voice do not limit these screenshots. A long task goes on in a new session, which is given a record
  of this conversation again: your requests, the steps with the text they typed, the start of each result, the last window with its picture and
  the controls of other windows it has read. A typed task opens the session too, without microphone
  audio. Only your own speech can start, change, stop or approve a task: the bridge refuses these calls when they come
  from a turn about the screen. The actions stop at `OPENSKYDIVE_BRAIN_CAP_USD`, and the voice has the hourly limit
  described below. If Google returns no transcript of a sentence that asks for something, nothing starts and
  openSkydive asks you to say it again.
- **Local Qwen4 with a short prompt** (experimental) is off by default, and there is no switch for it in the app: a
  bridge is started with `OPENSKYDIVE_BRAIN=qwen4-local`. It sends the request, window text and screenshots to the
  model server at `OPENSKYDIVE_API_BASE`, and only an address on this computer is accepted. Cloud voice, when it is on,
  still sends what you say to its provider.
- **MiniCPM-o 5.5 on this computer** (experimental) is off by default, and there is no switch for it in the app: a bridge
  is started with `OPENSKYDIVE_BRAIN=minicpm-live`. It sends the request, window text and screenshots to the model server
  at `OPENSKYDIVE_MINICPM_URL` (`ws://127.0.0.1:8066/v1/realtime` when unset). Only an address on this computer is
  accepted, no key is sent and no proxy is used. With this model, the bridge's local voice
  (`voice_provider` `asr-chat`) sends what you say to the same server, sound and words, in place of the chat server.
  Every other cloud voice, when it is on, still sends what you say to its provider.
- **A long window with Streaming, the Qwen brain or local Qwen4**: an element list over 12,000 characters goes in parts.
  The model gets the first part, and any later part when it asks for it, each with a new screenshot of the window. So text
  far down a long window can reach the same provider too.
- **Signing in to ChatGPT** is done by a helper of the bridge (`chatgpt_account.py`), which the app starts when you choose **Continue with ChatGPT**. The app
  opens `auth.openai.com` in your browser, and the helper waits for the answer on `127.0.0.1`. OpenAI gets a random ID for
  this computer, the name openSkydive and, at a later sign-in, your email address. It gives back tokens and your account number, name
  and email address. The helper passes the access token, the refresh token, the account number, the email address and an ID that OpenAI makes
  for this sign-in to the app. It writes nothing to a file. It also contacts `auth.openai.com` to renew and to
  sign out, and asks `api.openai.com` which models your plan offers, each time a page shows them.
  An entry for openSkydive stays in ChatGPT's settings under **Security and login**, where you can disconnect it.
  The app keeps the sign-in in the system keychain, in the entry `OPENSKYDIVE_CHATGPT`: the account, the token that renews the
  sign-in for 30 days, and the token for the next hour. On Windows the last one has entries of its own, `OPENSKYDIVE_CHATGPT_0` and on.
  The app keeps what it has read of the keychain in memory until it ends, or until another copy of it signs in or out. The
  bridge gets only the token for the next hour, when a model call needs it. Signing out deletes the tokens, the email address and the account number.
  The random ID of this computer and OpenAI's ID for the sign-in stay for the next one.
- **Your keys** stay in the system keychain (or your environment) and go only to the provider they belong to, or to the
  gateway the app was started with (`OPENSKYDIVE_GATEWAY_URL`, [models](models.md)). When it was started with
  `OPENSKYDIVE_GEMINI_URL` ([live voice](live-voice.md)), the Gemini key and all that Cloud voice with Gemini, its
  **Test connection**, a connection test in **Check setup** and Streaming send go to that address instead. A Google model picked for tasks does not use it: its
  requests go to Google, or to `OPENSKYDIVE_GATEWAY_URL`. The
  keychain is Keychain on macOS, Credential Manager on Windows and Secret Service on Linux, and the entries are
  under `dev.thinkflowlab.openskydive`. openSkydive can replace a saved key but never deletes one: remove it in the
  keychain itself, then restart openSkydive.
- **Setup on Windows and Linux** looks for every listed provider's key and shows the variable's name and where the key was
  found, never the key. On a Mac it looks only for the key of the provider you pick. **Check again** reads those variables again, and the ones Qwen and a custom server need: from your
  user and system environment variables in the Windows registry, or from your login shell on Linux and macOS. Nothing is sent.
- **A Cloud voice key** goes to its provider while Cloud voice is on and when you click **Test connection** or opt into connection tests in **Check setup** (with Streaming, the Gemini key also goes to Google for each task). With `OPENSKYDIVE_GEMINI_URL` set, the Gemini key goes to that address instead of Google in all these cases, but only when the app was started with that variable: one set only in your login shell's profile is not seen, and everything goes to Google. The app looks a provider's variables up in your
  environment, login shell or keychain when **Settings → Voice** shows that provider, when it
  starts the bridge with that voice saved, and when the bar starts, opens or hears of changed settings with that voice picked. It looks up the Gemini key also when no voice is picked, at that start and as you open the bar. It hands them to the bridge after you click **Use this key** or **Save key**
  in **Settings → Voice** (**Save** for Qwen), and a Gemini key you gave the app also when no voice is picked, except in Private mode. Your task model's key also works for the same company's voice.
  The bridge sees every variable the app itself was started with, whatever you pick.
- **Connect** in setup saves the model and sends it “Reply with OK.” with its key when you click it. No audio, window text or
  screenshot goes with it.
- **Check setup** in **Settings → Models** looks up credentials locally. Only with **Include connection tests**
  checked can it send “Reply with OK.” to the configured task model or open and close a realtime session with
  the selected provider. It also checks the selected supported cloud voice with a session. Sessions include
  setup instructions. No microphone audio, screenshots or user requests are sent. Providers may charge for
  these checks. They use the addresses in `OPENSKYDIVE_GATEWAY_URL` and `OPENSKYDIVE_GEMINI_URL` where those are set.
  Connection tests are disabled in Private mode and Demo.
- **Test connection** in **Settings → Voice** connects to the provider of the voice in use, with its key, when you click it
  and closes the connection. For Local ASR + Chat it sends the configured model name and the fixed message
  “Hi” to the chat server. This may incur a charge. Other voices send the standing
  instructions Cloud voice begins with. The test sends no sound, picture or task and cannot run in Private mode.
- **The speech models for Cloud voice** are downloaded from `github.com` (which redirects to GitHub's file servers) when
  you click **Download**, and at no other time. The request has no key and nothing about you or your tasks. The files are
  kept in `~/.cache/openskydive/voice`, with an empty `download.lock` that keeps two downloads apart.
- **The setup check** (`--doctor`) sends nothing to a model unless you add `--ping`. It then sends the selected provider,
  or the gateway you set, one short fixed request with your key ([setup check](setup-check.md)).
- **Notes for one app** stay on your computer, in `app-notes.json`. An app's notes go to the model provider with a
  request that names the app or, on macOS and Windows, when that app was in front as you last opened the bar. In Private mode the shared app's notes go
  with every request, and no other notes are sent. **Settings → Notes for one app → Never send notes**
  stops all of them.

## Switching and hiding apps on macOS

In Act mode, the local command reads the list of running apps from Launch Services. It checks the name, bundle path,
bundle identifier and process ID before switching. macOS can reopen a window when it brings an app forward.
To hide an app, openSkydive passes the process ID, bundle identifier and path to its bundled Mac helper.
The helper checks the identifiers again and asks AppKit to hide the windows. It checks visibility without taking a screenshot. Other people
can see the identifiers in the helper's command line if they can inspect local processes.

## Screen lock

The local lock command asks Windows or Linux to lock the current session. It reads the session's lock status. The command sends no session information to a model.

## Wi-Fi and Bluetooth

The local commands for Wi-Fi and Bluetooth read whether the radio is on and send nothing. On Windows, openSkydive asks for access to the radios directly before it switches one, after your yes when it turns one off. Windows can show its own question the first time. An answer that takes longer than about a second switches nothing: answer it, then say the command again.

## Screenshots by request

On macOS, the screen helper uses existing Screen Recording permission to save the main display to your Desktop. If access or the helper is missing, the request goes to the model. On Windows and Linux with X11, a local screenshot includes all displays. Windows saves the PNG in your Screenshots folder. Linux uses Screenshots inside your Pictures folder. Your folder settings may sync the image to another device or service. The command reports the filename and the last folder name. It sends no image to a model.

## Desktop appearance

A local appearance command changes the current user’s theme. Windows saves the system and app preferences in the
Personalize registry key. GNOME saves the color scheme in its desktop settings. These settings persist after the app closes.

## Media players

Windows uses the current system media session through Windows PowerShell. Linux lists media players on the local
session bus and reads their playback status. The command can ask a player to start, pause or skip a track. The player
may contact its streaming service. The command does not send song names to a model.

## Opening folders

On macOS and Linux, a local folder command checks the location of a standard directory under your home folder.
In Act mode it sends the directory path to Finder or the Linux file manager. The file manager may record the folder in its history.
Opening a folder does not list the files inside it.

On macOS, in Act mode, the same goes for the Applications folder, and a Settings command asks macOS to open that page of
System Settings; no setting is changed. Opening a folder this way reads no window. After it asks for a page, the
computer-use driver lists the System Settings windows on your screen until one has the page's title, for up to about
three seconds. The driver keeps each of these lists in its own log, described below, with the title of each of those
windows. The titles they are compared with are in the same log as part of the code that ran. The bridge takes from the
answer only whether a window has the page's title, and the lists are not sent to a model. openSkydive checks just before
it hands each request for a list to the driver, also after it waited for the driver to start: once that time is over or
you stop, pause or start to speak, it hands over no further one. A request that was handed over before, or is being
handed over at that very moment, can still be carried out: the driver then lists and logs those window titles once more,
and nothing is clicked or opened. The titles are known in English and Chinese, and some, such as Wi-Fi and VPN, are the
same in other languages. When no window with a matching title is seen in time, also because the list could not be read,
or when macOS does not take the request for a folder or a page, the request goes to the task model's provider as any
other task does, with a line saying that macOS was or may have been asked to open the place. Before it opens the Mouse
page, openSkydive also reads this Mac's list of input devices once (`ioreg`), to see whether a mouse is connected, and
keeps nothing of it. Guide and Dry run read neither the windows nor the devices.

In Act mode, the local folder creation command writes one new directory under Downloads.
It displays the requested name and leaves existing files and folders untouched. Guide and Dry run skip the write.

On Windows, the ZIP command reads the selected file in Downloads. It checks the active Explorer window
and selection again before saving the ZIP beside the original. The archive contains the file name and contents.
Guide and Dry run leave the selection unread. A service that syncs Downloads can copy the ZIP elsewhere.

On Windows, an explicit request such as “Use Notepad to create Desktop/demo.txt containing hello world”
asks first to check that single file locally. Declining stops the task. In Act mode outside Private mode,
the check requires the standard Desktop under your home folder. It stops before the editor runs if the
file already exists or the location cannot be checked. Afterward it checks the new file, looking once more
if needed. Only a request specifying literal text asks to read and compare it (UTF-8, with or without BOM).
The check does not list the folder, log or upload the bytes it reads, or retry Save. The original request
and editor window are still subject to the usual model settings. Guide and Dry run skip this check.

On Windows, a request naming several Desktop files and a new Desktop folder can run locally. After confirmation,
openSkydive checks the named files, creates the folder, moves the files without overwriting and checks their identities.
It does not read their contents. If interrupted, files already moved stay in the new folder. Desktop sync can copy the changes.

On Windows, the rename command reads the active Explorer selection twice. It opens the selected
download to verify its identity and requests permission to rename it. Guide and Dry run skip these checks.
The selection can change after the last check. Sync services can copy the new name to other devices.

In Act mode, “show my latest download” reads names, file types and modification times directly inside Downloads.
It sends the selected path to Finder, Windows Explorer or the Linux file manager. The file manager may remember the selection.
The command leaves the file unopened. Guide and Dry run do not scan Downloads.

## Websites and searches

In Act mode, a local website command sends the address to your default browser. The browser contacts the requested site.
For a search, the browser sends your search words to the site you name, such as YouTube or GitHub. A request to search
the web goes to Google. The address and search words can appear in browser history and in your account on the site.
See the [site names and addresses](../bridge/openskydive_bridge/commands/websites.py). You can also name a domain directly.

## Optional weather forecasts

Weather requests to MET Norway are off by default. Launch openSkydive with `OPENSKYDIVE_WEATHER=met.no` to opt in.
Unset the variable and restart to turn them off. Unknown cities and requests outside the local command rules
follow your normal model settings, including when the weather service is off.

In Act mode, the bridge sends the selected city's approximate coordinates to
[MET Norway](https://api.met.no/weatherapi/locationforecast/2.0/documentation) at `https://api.met.no/weatherapi/locationforecast/2.0/compact`.
The bridge uses a built-in list of cities. It sends neither your device location nor the words you spoke to the weather service.
[MET Norway logs the IP address and coordinates](https://api.met.no/doc/TermsOfService). The bridge caches forecasts in
memory for the session and requests an update when you ask after expiry. Guide and Dry run preview the request locally.

Forecasts come from the Norwegian Meteorological Institute (MET Norway) under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The app extracts temperature and precipitation for the current UTC hour.

## Permissions

- **Accessibility and Screen Recording on macOS** go to **Jiuwen CUA** (`com.openjiuwen.cua`), the computer-use helper
  that the agent works through. Accessibility lets it read the text and controls of your apps, and click and type in
  them. Screen Recording lets it take pictures of windows and of the screen.
- **Automation on macOS** lets openSkydive change the appearance through System Events and control playback
  in Music or Spotify. Each app has a separate permission. If macOS denies access,
  the selected model receives the request. Declining openSkydive’s preliminary question cancels the request.
- **Screen Recording for the screen stream on macOS** is a second, separate permission. macOS lists it as
  `OpenSkydiveScreenStream`. It is asked for only when the area mode of `watch_and_click` first needs it
  ([the screen stream](local-model.md#the-screen-stream-macos)).
- **Microphone and Speech Recognition on macOS** go to openSkydive. Dictation needs both, and Cloud voice needs the
  microphone. macOS asks the first time you use them.
- **Windows and Linux** have no permission for openSkydive to request for reading the screen, clicking or typing. On
  Windows, voice depends on the microphone settings of the system.

To ask before a command runs (in Safe mode, and in Normal mode only for a step the agent marks as deleting for good or
paying), openSkydive reads on your computer which apps are installed and running, and which of
them have a command-line session: once when it starts, and before each step that sends input. That list is not kept or
sent. The question shows the app's name and the command, with known keys removed. With Cloud voice on, its provider can
get these words as it does any other question's: to read them out, and to let you answer by voice.

## Files openSkydive keeps on your computer

openSkydive's own files are in its application data, a folder named `dev.thinkflowlab.openskydive`:

| System | Folder |
| --- | --- |
| macOS | `~/Library/Application Support/dev.thinkflowlab.openskydive` |
| Windows | `%APPDATA%\dev.thinkflowlab.openskydive` |
| Linux | `~/.config/dev.thinkflowlab.openskydive` for `settings.json`, `settings-unreadable.json`, `bar-spot.json`, `mascot-spot.json`, `chatgpt.lock`, `chatgpt.mark`, `running.lock` and `running.json`, `~/.local/share/dev.thinkflowlab.openskydive` for the rest |

| File | What it has |
| --- | --- |
| `settings.json` | Your choices in Settings, the mode you last picked, where you left the Cloud voice switch and the picture boxes ticked for each provider, the models you connected, the addresses you entered for Ollama, LM Studio and a custom server, the address and model of your Local ASR + Chat server, the region and ID of your Qwen workspace and the name of the app Private mode shares, whether setup was shown and the version that last started. No keys. |
| `settings-unreadable.json` | Only after `settings.json` could not be read in full: a copy of that file, or of the one you put in its place by hand, with the same access rights. A later copy takes its place. openSkydive never reads or deletes it. |
| `bar-spot.json` | Where you dragged the bar to, and the display scaling of that screen. |
| `mascot-spot.json` | Where you dragged the mascot to, and the display scaling of that screen. |
| `app-notes.json` | The notes you wrote for each app. |
| `history.jsonl` | Your history, described below. |
| `timers.json` | Scheduled times, identifiers and local reminder text. The timer writer removes the file when the last entry is dismissed. |
| `timers.lock` | The desktop app and bridge use this empty file to take turns updating the schedule. |
| `.timers-*` | A temporary copy beside `timers.json` during a write. A crash can leave a copy with reminder text in this folder. |
| `mcp.json` | The port and token for other agents, described below. |
| `running.lock`, `running.json` | Windows and Linux only: an empty file that is locked while openSkydive runs, and the port and token with which a second start opens the bar of the running app, described below. |
| `live-voice-spend.jsonl` | What Cloud voice cost and when ([Cloud voice](#cloud-voice)). |
| `chatgpt.lock` | An empty file, locked while a ChatGPT sign-in is read or renewed, so that two programs do not renew it at once. It is made at the first such time. |
| `chatgpt.mark` | A random text that each ChatGPT sign-in and sign-out replaces, so that another running copy of openSkydive reads the keychain again. It is written as `chatgpt.mark.new` first. It has nothing of your account. |
| `runs` | The run logs, described below. |

- The alarm window uses Tauri's `core:event:allow-listen` permission to receive settings updates and a signal
  when reminders change. The signal has no reminder text. The desktop checks the window label before returning
  reminders or applying a button press.
- **History** stays on your computer and keeps no screenshots. It is on by default. For each finished task it keeps your
  request in full, the mode, how the task ended, the agent's summary, the number of steps, the time and the duration.
  The desktop skips reminder requests and timer lists in English and Chinese. It also skips retries and follow-ups
  to those requests. A phrase that looks like a reminder can stay out of history even if the command fails.
  The summary can name what was on your screen. The file is plain text and has no size limit; Settings shows
  the latest 200 tasks. Private mode writes nothing to it, and a task begun in Private mode is never written, whatever is
  switched later. Turning off **Settings → Privacy and safety → Keep history** stops new entries and keeps the old ones.
  **Settings → History → Clear history** deletes the file.
- **The connection file for other agents**, `mcp.json`, exists only after you turn on *Let other agents use openSkydive
  (MCP)*. It has the port of the local socket and a token. A program that can read the file can start tasks and drive
  apps through openSkydive. On macOS and Linux only your user account can read it (mode `0600`); on Windows it has the
  access rights of your user folder. The token is new each time the app starts or you turn the setting on. Turning the
  setting off deletes the file. Quitting leaves it, with a token that no longer works.
  `OPENSKYDIVE_MCP_FILE` names another place for it. `live-voice-spend.jsonl` and, unless `OPENSKYDIVE_RUN_LOGS` names a
  folder, `runs` then go to the same folder as that file.
- **Starting openSkydive again** on Windows or Linux opens the bar of the copy that runs, and the second start ends. For that
  the app listens on a port of `127.0.0.1`, which other computers cannot reach. The port and a new token for each run are
  in `running.json`, with the same access rights as `mcp.json`. A program that can read the file can open the bar with it,
  which starts the microphone if you have it on when the bar opens. It can do nothing else with it. Quitting leaves both files, and the token then no longer works.
- **Where your mouse pointer is:** in Act mode, or during a Background step that took over the mouse, openSkydive looks at the
  pointer's position about 20 times a second, to pause when you move the mouse yourself. It keeps the places of the last
  second in memory only. They are not logged and not sent. The setting *Pause when I use the mouse or keyboard* turns it off.
- On X11, openSkydive watches for changes to the active window. It keeps the last external window number and process ID in memory to return keyboard focus when you leave the bar. It discards these numbers on exit.
- **When your keyboard and mouse were used (Linux with X11):** at the same times, openSkydive asks the X server how long ago each
  keyboard was used, which mouse buttons are down and how far the wheel has turned, to tell your input from the agent's.
  It does not listen to your keys and cannot learn here which key it was. It keeps only the last answer, in memory; it is
  not logged and not sent. The same setting turns it off.
- **When your keyboard and mouse were used (macOS):** each time a task starts or goes on, also one started aloud or by
  another agent, openSkydive asks macOS how long ago the left mouse button and the keyboard were last used, to tell whether a
  click of yours did it. After such a click it asks the same of keys, mouse buttons and the wheel, for up to 8 seconds, so
  that only the movement of the mouse is left out of the pause. It cannot learn here which key it was. It keeps none of the
  answers, and logs and sends none. The same setting turns it off.
- **Run logs** of the agent stay on your computer: one JSONL file per task, kept 7 days (at most 2000), in the `runs` folder of
  openSkydive's application data (`~/Library/Application Support/dev.thinkflowlab.openskydive/runs` on macOS). They hold timings, step kinds, what paused or resumed the task (your mouse or keyboard, a button, your voice), the kind of a failed step's error (one of a few fixed words, not its text), how a step that would close a window and was not run is written and why its question could not name the one window (fixed words, no title and no app), the model's id, token counts, generation ids and how many installed apps were found, but not the names of those apps, your task, window titles, trees or code; typed
  text only by its length. `OPENSKYDIVE_RUN_LOGS=off` turns them off, and a folder name there moves them.
- **The driver's own log** is a second log, kept apart from the run logs, and it also stays on your computer. The
  computer-use driver writes one JSONL file per session to `.computer-use/logs` in your user folder
  (`~/.computer-use/logs`; on Windows `%USERPROFILE%\.computer-use\logs`). It holds the code of every step. It also holds what some
  fields said just before and just after the agent typed into them (the next entry says which). On Windows, with
  Cloud voice on, it also gets a "Get ready" entry with its time when you start to speak and no task runs, even if no task follows; that entry holds nothing you said.
  If you speak or open the bar while openSkydive is still starting, that entry follows as soon as the driver runs, unless you
  chose Private mode or paused by then. A task given in that time gets one too.
  On Windows it gets the same entry when you open the bar and no task runs, with voice on or off; that one also holds that list of the running apps, without window titles. Text
  the agent types is part of that code and is kept in plain text, a password or a private message included. It
  also holds the titles and text the agent read from your windows, up to two window titles of each running app when Cloud voice calls an order for an app or a window vague
  (they are compared with your words on your computer, and this look sends them nowhere; not in Private mode, and not on Linux), the names and window titles of other apps that newly showed a window on Windows, and the names of the apps it listed (on macOS and
  Linux the installed ones too; on Windows, of the installed ones, those found when it looked up an app that a spoken request names). It holds no pictures. Private mode does not
  turn it off, and openSkydive has no setting for it. On macOS and Linux other users of the computer cannot read
  the files: the driver creates the folder with mode `0700` and each file with mode `0600`. On Windows they have
  the access rights of your user folder. The driver never deletes these files and sets no limit on their number
  or size, which can reach many gigabytes, and uninstalling openSkydive leaves them. To remove them, quit openSkydive and delete the files in
  that folder.
- **What a text field said before the agent typed into it** is kept in memory, so that “undo that” can put it back. For
  this, openSkydive reads the field once more just before the typing and again after it.
  - It reads only a field that it was shown, each time it still remembers, as empty or with one short line (the field's line, with its name, has under 200
    characters). A larger text area or a document is read only while it is empty.
  - It does not read a field with several lines or a longer text, one whose text it was not shown whole, one marked as a password field,
    or one named like one.
  - The driver's own log above gets the text again with each of these reads (up to five for one typing step), up to 4,096 characters each time, and the driver never deletes that log. “Undo that”
    reads the fields with the same name in that app and types the old text, and the log gets these texts too. Neither the model nor the run logs get them.
  - In memory it keeps at most 50 fields of your last request, with the old and the new text, the field's name, the app and the window
    title, and the titles of the other steps. It forgets a text once it is put back, and all of it when you make the next request that may act (a command that needs no model, such as “next tab”, does not count), when you turn Private mode on
    or off, when you quit, and 10 minutes after the request ended (an undo that is still going on then finishes first).
- **What you copied before a paste, on Linux with X11:** to paste, openSkydive reads your copy into memory and then puts
  its own text on the clipboard. Once a program has taken that text, your copy is put back. If no program takes it, or you
  stop the task between the paste key and that moment, your copy is lost. With a clipboard manager, openSkydive hands your
  copy back to it, and some managers keep what you copy on disk. Without one, as on Ubuntu with GNOME, a small process keeps
  your copy in memory, up to 32 MB, also after you quit openSkydive. It ends when you copy something else, when the
  clipboard is emptied, or when you log out. Pasting does not end it, and after another paste by openSkydive a new process
  keeps the same copy. A copy that a password manager marked as a password is not read, and the paste is refused. A password
  without that mark is read like any other text. openSkydive itself does not write the copy to disk, log it or send it. If a
  slow program pastes your copy instead of openSkydive's text, the agent can read it in that window like any other text
  there. When a paste is refused, the model can be told the name of the copy's format, such as `image/png`.
- **What the driver keeps in memory:** on macOS and Windows the driver keeps running after a task that ended as usual, so
  that the next task starts at once. It holds the numbers it gave to apps, windows and elements, with what it read about
  them, and openSkydive keeps what these showed. What the task's code stored and the pictures it took are dropped. The rest
  goes when you stop or pause a task, when a task fails, when you turn Private mode on or off, when you quit openSkydive,
  and after a task once the driver has given 100,000 numbers. When you turn Private mode on or off while a task runs, the
  names of the elements it read go when that task ends. None of it is written to disk for this.
- **The driver's temporary files:** when the window text it has read outgrows its memory limit, the driver writes the
  older part, compressed, to a folder named `computer-use-delivered-…` in the system's temporary folder. It removes
  the folder when its worker exits normally; a worker that is killed can leave it. It also makes small lock files and
  working folders in temporary folders, with names that start with `computer-use-` or `jiuwen-cua-`.
- **The installed app's copy of the driver** is unpacked to `~/.computer-use/runtime` the first time it is needed. On macOS
  it includes **Jiuwen CUA**, the helper that has the Accessibility and Screen Recording permissions. On Windows the
  folder is used only when the driver cannot run from the app's own folder. It has programs and none of your data. It
  stays after you remove openSkydive: delete the folder, and on macOS remove Jiuwen CUA from both permission lists.
- **The screen stream's helper** on macOS is copied from the app to `~/Library/Application Support/openSkydive/` the first
  time it is needed. It is a program and has none of your data.
- **The local models** are files you download yourself. `~/.cache/openskydive/locate` has links (or verified copies when Windows cannot link across drives) to the files of the
  [local model](local-model.md) and the result of checking them, and `~/.cache/openskydive/voice` has the speech models
  for Cloud voice. Neither has any of your data.
- **The webview** that draws the windows keeps its own cache. On macOS it is in a folder named after the app in
  `~/Library/WebKit` and in `~/Library/Caches`. openSkydive stores nothing of yours in it.
- **Test logs of the Qwen brain** are written only if you set a variable that names a file. `OPENSKYDIVE_BRAIN_LOG`
  gets counts, timings and errors. `OPENSKYDIVE_BRAIN_TRACE` gets your request, the model's actions, the text they
  returned and, in a folder beside the file, every picture the model was given. Do not set it on a computer with private content.
- **Running from source** puts the computer-use driver in `~/.openskydive/computer-use`. The setup fetches it from GitHub and
  the packages from PyPI, npm and crates.io.
- **What uninstalling leaves** on Windows: openSkydive's own files, listed above, in
  `%APPDATA%\dev.thinkflowlab.openskydive` (ticking "Delete the application data" in the uninstaller removes them),
  the driver's log, `%USERPROFILE%\.computer-use\runtime` if it was used, your keys in Credential Manager,
  the files in `%USERPROFILE%\.cache\openskydive`, any PyTorch you added for the local model in
  `%LOCALAPPDATA%\openSkydive\bridge` ([how to remove it](local-model.md#with-the-installed-app)), and the
  local model's files in the Hugging Face cache, which other programs share. The webview's own data
  (`EBWebView`, about 30 MB in `%LOCALAPPDATA%\dev.thinkflowlab.openskydive`) goes with the app.
- **Demo recordings** are opt-in developer files. Running the Linux demo with `--record-cassettes`
  sends synthetic tasks to OpenRouter and writes model replies and request fingerprints under
  `qa/demo/cassettes/`. These replies may quote screen text. Review them before sharing.
  Replay uses a local server and does not call a model service.
- **The benchmark tasks from user reports** ([what they are](benchmarks.md#tasks-from-user-reports)) are for developers. The app never starts them.
  - They write a made-up document and workbook to a temporary folder and three made-up files to your Desktop. If OneDrive keeps your
    Desktop, it uploads those three to your account. The files are removed after the run, also after Ctrl+C or an error. They stay when the
    runner is killed, when Word or Excel does not close, or when the agent changed them or put them elsewhere.
  - They start Word, Excel or the LibreOffice that you name, which may add the file to its list of recent files. On Windows they also start
    PowerShell, `tasklist` and `reg`, to see whether Office is open, to close it and to close the Explorer windows opened during the run.
    The agent's copying replaces what is on your clipboard.
  - What the agent sees on the screen goes to the model provider, as in any task. With the `move-files` items that includes the names on
    your Desktop, unless openSkydive makes the move itself, which calls no model.
  - The records stay in `qa/demo/results` until you delete them. They hold the steps, the questions, the agent's words, times and, for the
    `move-files` items, the names of what appeared on or disappeared from your Desktop during the run. No picture of the screen is among
    them. Read them before you share them.
- **The manual Brave test** runs on GitHub's Linux machines. They download a package signing key and Brave
  from `brave-browser-apt-release.s3.brave.com`. The app never starts this test.
- **The release check** (`.github/workflows/release-check.yml`) is for maintainers and runs on GitHub's machines. It sends the
  demo pages' made-up contents to OpenRouter with the maintainers' key. The app never starts it.
  Its artifact has each run's task name, result, times, model call counts, step titles, kinds of action, questions, final
  answer and what the demo page recorded. It also has the files of the scripted Background mode check: the bridge's log
  and events, the driver's answers to each step, and the names of the running apps on GitHub's machine. Anyone who can
  read the repository's Actions can download it for 14 days.
- `release-installed` installs the tagged build on GitHub runners. It sends Calculator and a local test form to
  OpenRouter through the installed app. It uses a temporary settings folder with the microphone and task history off.
  The Mac runner grants the installed helper Accessibility and Screen Recording for the test. The app log and local
  MCP connection details stay on the runner. For SkyBench, the runner downloads pinned versions of Nullius and
  SkyBench from GitHub. The installed app sends observations of fictional job applications through a local Nullius
  relay to OpenRouter. The relay uses the release key. GitHub displays the outcome, field counts, timing, call count
  and cost for each form. The downloadable files have these scores and the app's run log of each form whose task started, which holds what
  "Run logs" above lists. They expire after 14 days. The relay logs stay on the runner. When the app asks a question or
  fails during a form, GitHub's job log has that question or reason, which can name the made-up form's fields and values.

### Optional benchmark runs

The developer tool [job_lines.py](../qa/live/job_lines.py) writes to the new folder passed as `--out`.
It saves goals, window titles, answers, confirmation questions, timings and usage in `jobs.jsonl`, events in
`*.events.jsonl`, profiles in `*.profile.svg`, bridge logs under `logs/` and live model usage in `brain.jsonl`.
Keep these files private. A live run can send screen content and task text to the configured provider and can interact
with other apps. Use a disposable VM. The comparison tool reads local files and prints its results.

## Reading the screen on your computer

- **Text recognition on Linux** (`watch_and_click`, `locate`'s check and the check of a click at a point, with the `local-ocr` extra) runs on your
  computer (RapidOCR); the window pictures it reads are not sent anywhere by it. The text it finds is used as the
  driver's own recognition is on macOS and Windows: in the answers the agent's model gets.
- **The screen stream** (the area mode of `watch_and_click`, where its helper is built: macOS, Linux under
  X11, and Windows) keeps the pixels of the one window it clicks in shared memory on your computer while it
  runs. The memory is removed when the stream stops. Nothing of it is sent anywhere. On macOS it needs its own Screen
  Recording [permission](#permissions). On Linux it asks the X
  server for that window's pixels and the app in front, and needs no permission; the .deb installs it beside the
  bridge, in `/usr/lib/openSkydive/bridge/screen-stream-linux`. On Windows it captures the
  screen at that window's place with Windows.Graphics.Capture, into a named mapping of your login session that
  other users cannot open, and needs no permission; Windows draws a yellow border around the captured screen
  while it runs.

## Other agents, the update check and start at login

- **Other agents through MCP** (off until you turn on *Let other agents use openSkydive (MCP)*) talk to the app
  through a socket on 127.0.0.1. Whatever they get also goes to their own model provider. Of a task any agent
  started, every connected agent gets the step titles, the question a step waits on, why the task paused, and the
  summary or failure. Step titles and reasons are written from what is on your screen, so they can name what is
  there. An agent that drives also gets the screenshots and text its own steps return, and the text that openSkydive
  read of the same app right before a step to check it. Those checks go to your own task model's provider, as said above.
  openSkydive's MCP server
  takes keys and paths out of those titles, questions, reasons, summaries and failures, but only the paths: a
  path in your user folder becomes `~` plus the rest (`~/Documents/Q3 report.pdf` still names the folder and
  file), and any other path keeps its last part (`…/plan.txt`). Your name anywhere else, such as in a window
  title or an email address on screen, goes out as it is. A program that reads the app's token and talks to the
  socket itself gets the full paths. Of a task you
  started yourself, an agent learns only that the task is working, waiting for you, paused or over. The question of a
  step that clicks at a point can quote the text on the screen at that point, such as a price. No agent gets
  the picture or the longer window text shown with a question, where a guide mark sits on your screen, what voice heard, or
  the keys you use.
- **Star on GitHub** opens the project page in your browser when you click it. The app never asks for a GitHub
  login or checks your stars. The overlay stores a local count of up to three successful Act or Background tasks
  that you started with a model. After it shows the link in an expanded result or you click it in Settings, it
  stores only `shown` in that preference. Clearing the app’s web storage resets the preference.
- **The update check** is one GET request to `api.github.com` for the latest release, at launch, once a day, when you
  turn the check on and when you click **Check now**. It has the user agent `openSkydive-update-check` and nothing else about you. GitHub sees your IP
  address, as any server you connect to does. Turn it off in Settings → Updates; **Check now** still asks when you click it.
- **Installing an update** happens only when you click **Install and restart**. The app then downloads `latest.json`
  and the new version from `github.com`, which redirects to `release-assets.githubusercontent.com`. The requests have
  the user agent `tauri-plugin-updater` with its version and nothing else about you. The file is checked with the key
  built into the app before it is used. It is unpacked in the system's temporary folder. On Windows the installer
  stays there until the system clears it. **Download** opens the installer's `github.com` address in your browser
  instead.
- **Start at login** is in Settings → Appearance and is off by default. Turning it on adds a login item for your
  account only, and turning it off removes it. On Windows the item is the value `openSkydive` under
  `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run`. Where Windows already has the key
  `HKEY_CURRENT_USER\...\Explorer\StartupApproved\Run`, which Task Manager's "Startup apps" reads, turning it on
  also writes a value `openSkydive` there that marks the item enabled; that value stays after you turn it off. On
  macOS it is the file `~/Library/LaunchAgents/openSkydive.plist`, on Linux the file
  `~/.config/autostart/openSkydive.desktop`. Nothing about it is stored in openSkydive's own files or sent
  anywhere.

## Voice

- **Voice** on macOS is turned into text by the system speech recogniser on your Mac only. If your language
  cannot be recognised on the Mac, voice is off and nothing is sent. On Windows it uses the webview's speech
  recognition, which may send your audio to Microsoft; type instead to keep it local. While that service is
  not connected, openSkydive also measures how loud the microphone is, on this computer, to know if you spoke too early.
  On Linux, voice works
  only where WebKitGTK has speech recognition.

## Cloud voice

- **Cloud voice** starts in two ways, both yours: the microphone in the panel, before a task, or opening the bar, with a voice you left on or with Gemini as your voice.
  Another agent's request never starts it. Closing the overlay or choosing Private mode stops it. The microphone and
  both picture permissions require separate choices. The microphone starts the voice picked in **Settings → Voice**: dictation,
  or a cloud voice that gets your speech. Its tooltip says who gets it. The GPT-Live-1.2 preview asks for your agreement each time.
  Turning the mic off in the panel calls off a voice that is still starting. No microphone opens until you turn the mic or
  a voice on again, also when the bar is closed, opened or loaded again.
  Turning **Microphone on when the bar opens** off in Settings stops dictation and Cloud voice at once, and the
  next opening starts neither. While it is off, a click on the mic in the panel starts the voice picked in **Settings → Voice**, which is
  dictation or a cloud voice. Dictation then listens until the bar closes or a task starts. A running task goes on. openSkydive keeps which voice you picked. Turned on again, the switch starts nothing in an open bar.
- **Gemini starts with the bar** when it is your voice, its key is there and both speech models are downloaded. It is your
  voice if you picked it in **Settings → Voice**. If you never picked a voice, it is also yours once you gave
  openSkydive a Gemini key: one saved in the app, or the one your Google task model or Streaming uses. A
  `GEMINI_API_KEY` that is only in your environment does not count until you click **Use this key**. From then on Google
  gets what you say while the bar is open, billed to your key, with the pictures you ticked for Gemini and none otherwise. Pick **Dictation** in **Settings → Voice** to stop this for good.
  A key given to the app changes nothing if a version from before this default saved your settings, or if setup saved
  **Dictation**: pick Gemini in **Settings → Voice** once. Setup connects a model for tasks only: if your voice is
  dictation when you connect Google there, setup saves **Dictation**.
- **A voice you left on** (Gemini, GPT Realtime, OpenRouter, Qwen or Local ASR + Chat) starts when you open the bar, also after a restart of the app, with
  the pictures you ticked for it. It is on while you have not stopped it with the microphone since you turned it on.
  Stopping it that way also ends dictation, and keeps the voice off, also after a restart, until you turn it on, tick **Listen when
  the bar opens** or pick another voice. Private mode forgets
  that a voice was left on and which pictures were ticked. No voice starts with the bar in Demo, in Private mode, on
  Linux, or with **Settings → Appearance → Microphone on when the bar opens** off (or the mic turned off in the panel); dictation is used where it can be.
  Dictation listens while the voice starts, and takes over when the voice has not connected within 10 seconds of
  opening, or 32 seconds while it is still connecting. It also
  takes over when the voice ends by itself, but never on its own after a finished task: open the panel or click the mic.
- **GPT-Live-1.2 preview** (macOS, `scripts/start.sh --gpt-live`). The bridge uses `OPENAI_API_KEY` to open a
  session at `https://api.openai.com/v1/live/sessions`. WebRTC negotiation includes local network candidates.
  Once connected, OpenAI receives continuous microphone audio, including silence, background speech and short
  commands. With picture sharing enabled, OpenAI also receives up to one frame per second from the task's
  latest window picture or a fresh whole-screen capture when idle. Each scope has its own switch, off by default.
  The local Silero detector cuts playback and pauses a running task when you speak. Resume it manually.
  The launch script fetches optional packages from PyPI, including Silero weights in `build/silero/` if missing.
  The model has no desktop tools. The bridge reserves $0.05 for audio or $0.07 with video in the same hourly
  ledger described below, even if you stop early. The preview ends after 60 seconds including connection time.
  See [setup and the optional synthetic test](live-voice.md#gpt-live-12-preview).
- **Gemini, Qwen, GPT Realtime and OpenRouter** require both local models described below, so when you start speaking is never
  told by loudness alone, and a short holding word (停, 等一下, wait, pause…) is acted on here and not sent, also on a
  slow connection or when the local recognizer fails. Said while the task is already paused by you, it is sent like any
  sentence, because it may mean the end of the task. With nothing running, starting or waiting for you, only the word
  alone ("Stop.") stays here: "停一下" or "Stop the timer" is sent like any sentence, because it may be a request, without
  a picture if that is all your computer has heard when it is sent. Other short commands (继续, 取消, continue, cancel) go to the
  model like any sentence, with the hands held. While it is on, the panel and the pill say so in orange with what it
  has cost. Closing the overlay turns it off. On macOS this uses microphone permission; on Windows it
  needs "Let desktop apps access your microphone" on in Settings → Privacy & security → Microphone. Local dictation
  stops during Cloud voice. On macOS an AVAudioEngine with voice processing enabled records and plays replies
  together; on Windows the system's Voice Capture DSP records with echo cancellation while WASAPI plays replies.
  Speech detected locally cuts off playback and holds the task. By default this voice stream sends no desktop
  pictures; the two picture switches below are off until you tick them.
  A desktop task still uses its own configured model and sharing rules.
  - *Where:* Qwen sends speech to the selected Alibaba Cloud workspace at
    `{workspace}.{region}.maas.aliyuncs.com` over WebSocket with `DASHSCOPE_API_KEY` in the Authorization header.
    Where a proxy is set on the computer, Cloud voice connects through it. The proxy sees that address, not the speech.
    Set `DASHSCOPE_WORKSPACE_ID` and `DASHSCOPE_REGION` (`cn-beijing` or `ap-southeast-1`) in the launch environment.
    The model is `qwen3.8-omni-flash-realtime`. DashScope transcribes speech and receives tool results.
    If you speak over a Qwen reply, the bridge asks DashScope to cancel that reply as soon as speech is
    detected. This signals the interruption even for a local pause. The pause words and audio stay on your Mac.
    Qwen receives the task state (idle or running) with each reply request. With `voice_screen` on (below), while a
    task runs, it also gets before a sentence a status line with the task's step count and the title of its last
    step (written by the task's model from what is on your screen, so it can name what is there). Prior session summaries stay local for Qwen. [Limits and pricing](qwen-omni-live.md).
    With **Settings → Privacy and safety → Approve confirmations by voice** on (on by default; turn it off to answer only by clicking), while a question is on screen
    Qwen is also told that one is open, and may answer it with its one tool, `intent` (kind answer, allow or deny,
    with your words quoted); with `voice_screen` on it also gets the question's words (written from what is on your
    screen) as a status line before a sentence. The answer counts only if the quoted words are the whole of what you
    said and not a question (a part, such as "可以" out of "不可以", or a question, such as "可以吗？", answers
    nothing), for the question open when you began; it then answers that question through the overlay, as its
    buttons do. Nothing is stored. A conflicting local transcript blocks approval. A mishearing that the transcript
    shares is not guarded against: a misheard "可以" allows the step.
  - *Where:* By default, Google's Gemini Live API, over one WebSocket to `generativelanguage.googleapis.com`, with your
    `GEMINI_API_KEY` in the request header only. It is billed to that key. The model is `gemini-4-live`, or `gemini-live-1`
    when `OPENSKYDIVE_LIVE_MODEL` names it. With both, Google keeps a part of a session in its cache. Gemini gets what Qwen gets: the task state (idle, running, paused, a question on screen)
    with the rules and tools for it (`contextUpdate`, sent again before a sentence when it changed), with
    `voice_screen` on the same progress line, with Approve confirmations by voice on the question's words and the
    answer kind of `intent`, and the pictures below. The connection stays open while Cloud voice is on: with nothing said, the
    bridge tells it every 60 s that it is still wanted (the rules again; no audio, nothing the model answers), since
    Google closes one idle for 120 s, and replaces it after 50 minutes.
  - *What Gemini says aloud:* while the panel's speaker button is on (its default), Google also gets the text of what
    Gemini is to say: a finished task's result, why an instant command failed, and the question of a step that needs your OK, also with Approve
    confirmations by voice off. Up to 600 characters each. They can name what is in your apps. Muted, neither is sent.
  - *Where:* GPT Realtime (`voice_provider` `openai`), OpenAI's Realtime API, over one WebSocket to `api.openai.com`
    (`/v1/realtime`), with your `OPENAI_API_KEY` in the Authorization header only, billed to that key. The model is
    `gpt-realtime-2.1` (GPT-Live-1.2 itself is offered only on the preview's WebRTC session API); OpenAI transcribes
    each sentence with `gpt-4o-mini-transcribe` and receives the answers to the model's own calls. Your voice goes as
    24 kHz audio (the 16 kHz sentence, upsampled on your Mac). GPT Realtime gets what Gemini gets: the task state with the
    rules and tools for it (`session.update`, before a sentence when it changed), with `voice_screen` on the progress
    line, with Approve confirmations by voice on the question's words and the answer kind of `intent`, the pictures below, and
    when a connection opens again the text of what you said earlier (the same as Gemini's). If you speak over a
    reply, the bridge asks OpenAI to cancel it. The connection stays open while Cloud voice is on: with nothing said,
    the bridge sends the current rules again every 120 s (no audio, nothing the model answers) and replaces the
    connection after 50 minutes (OpenAI ends one at 60).
  - *Where:* Local ASR + Chat (`voice_provider` `asr-chat`) sends requests to the saved chat server at
    `/chat/completions`. The system keychain holds a separate voice key for each address. With no saved address,
    `OPENSKYDIVE_LIVE_BACKEND=asr-chat` uses `OPENSKYDIVE_LIVE_CHAT_API_BASE` and its
    `OPENSKYDIVE_LIVE_CHAT_API_KEY` from the environment. The key goes in the Authorization header only.
    Remote servers require HTTPS. A loopback server can use HTTP and is never reached through a proxy. The sound of your voice stays on your computer, where the local speech
    model writes it down. Each request has the text of what you said, the task state with the rules and tools for it,
    up to 16 earlier messages of the same connection (your sentences, the model's replies and calls, the answers to
    those calls, status lines), and, when the connection opens, the task's state and what you said earlier. With
    `voice_screen` on it also has the task's progress line, which can name what is on your screen. The pictures below
    go too, unless `OPENSKYDIVE_LIVE_CHAT_VISION=0`; each goes once, if its switch still allows it when the request
    is sent. It gets no approval questions: approving by voice is off with it. The agent's own `OPENSKYDIVE_API_BASE`
    and `OPENSKYDIVE_API_KEY` are not used. A server on this computer counts as $0.00; `deepseek-flash` (the default)
    and `deepseek-v4-pro` at DeepSeek's peak token rates
    ([its price list](https://api-docs.deepseek.com/quick_start/pricing), read 2026-12-22); any other remote model,
    and a remote request that brought no usable answer, as $0.05.
  - *Where:* OpenRouter (`voice_provider` `openrouter`), over one WebSocket to `openrouter.ai` (`/api/alpha/realtime`)
    with your `OPENROUTER_API_KEY` in the Authorization header only, billed to that key. OpenRouter passes everything on
    to OpenAI, the only provider the bridge lets it use, and gets what GPT Realtime gets. Each sentence goes there twice:
    in the session, and as a 16 kHz WAV file to `https://openrouter.ai/api/v1/audio/transcriptions`, because OpenRouter
    does not transcribe inside a session. OpenRouter's Realtime guide does not say how long it keeps a session's audio.
    The connection stays open as GPT Realtime's does and is replaced after 25 minutes (OpenRouter ends one at 30).
  - *What:* your voice as 16 kHz mono audio for each sentence that is not a holding word kept on your computer: from 300 ms before your
    Mac hears you start (so the first syllable is whole) to about 500 ms after you stop (the quiet that ends the
    sentence), and nothing between sentences. A sound under 0.6 s that you make over the app's voice, such as a hum, a
    cough or "no", also goes while a task runs or a request waits, without a picture. It stays on your computer when
    nothing runs or waits. A yes this short to a question is compared with what the app was playing,
    to tell your voice from its echo. That is done on your computer; the last seconds of the app's voice are kept in memory for it and never saved or
    sent. Voice cannot tell who speaks: a short "yes" from someone near you, or from a video or a meeting that is
    playing, can allow the step, also a payment or a deletion. Short status lines (a task is
    running, paused) and the answers to the model's own calls.
    When a connection opens again, the task's state and the text of what you said earlier while it was on (made on
    your Mac; the server keeps no session; forgotten when the task ends or Cloud voice goes off). Holding words
    ("停一下", "暂停", "wait") are recognised on your Mac and are not sent, unless you had already paused the task, or nothing runs, starts or waits and you
    said more than the word alone; "继续" and "cancel" are sent. When you start
    speaking is told on your Mac by the Silero VAD model (`silero_vad.onnx`), and short commands by a local speech
    model, both read from `~/.cache/openskydive/voice/` (or `OPENSKYDIVE_VAD_MODEL`, `OPENSKYDIVE_VOICE_MODEL`); the
    app downloads them only when you click **Download** (see [Model providers](#model-providers)).
  - *Pictures with a sentence while a task runs* (`voice_screen` on `set_live_voice`, Qwen, Gemini, GPT Realtime, OpenRouter and Local ASR + Chat, off unless the
    overlay sends it): with each sentence that goes to the model, at most one picture: the newest picture the task's
    own model was given (a window the task may see, or a part of one), scaled down to fit 640x360 and sent as a JPEG
    (about 8-40 KB). No new capture is made; with a local task model, this is the first time that picture leaves
    your computer. Not while the task is paused, never in Private mode or while one app is shared, never for a
    holding word kept on your computer, and nothing between sentences.
  - *Pictures with a sentence while no task runs* (`voice_screen_idle`, a switch of its own, Qwen, Gemini, GPT Realtime, OpenRouter and Local ASR + Chat, off unless
    the overlay sends it): when you speak with no task running, one read of the whole screen through the computer-use driver,
    made when your Mac hears you start, scaled down to fit 960x540 and sent as a JPEG (about 15-40 KB) with that
    sentence only. It
    shows whatever is on your screen, other apps included. Never in Private mode or while one app is shared (Cloud
    voice cannot be on then), never for a holding word or a sentence of up to four syllables with one in it, as heard when the sentence is sent, nothing between sentences, nothing while the microphone is
    off. Only the overlay's own switch line carries either switch; no remote action, MCP tool or voice intent can
    turn them on, and the bridge forgets both when Cloud voice goes off. With the GPT-Live-1.2 preview they work as its preview describes. They are two
    boxes in **Settings → Voice**, which is locked in Private mode (and both are cleared then),
    each with a line saying what goes; the panel names the pictures while Cloud voice is on; they are read when cloud voice starts and cannot be
    changed while it is on. What you tick is kept for each provider in `settings.json` and used each time that
    provider starts, until you untick it or choose Private mode. The GPT-Live-1.2 preview names them in the question it asks before each session.
  - *When:* the microphone stays on while Cloud voice is enabled, including during replies. Audio leaves
    the computer only for detected speech after local command checks. The
    connection stays open while Cloud voice is on (Gemini, Qwen, GPT Realtime and OpenRouter, above) and carries nothing between sentences.
  - *Cost cap:* $5.00 in any rolling hour. The bridge checks before sending more and turns off at the limit.
    Billing arrives after each reply, so the final reply can exceed the remaining budget. A reply whose
    cost the server does not report is counted as $0.05, several times what one costs. A reply the
    provider refused for credit or a rate limit counts nothing, and a sound in which Gemini found no speech
    counts its audio alone. What it spent is kept on
    your computer, amounts and times only, in `live-voice-spend.jsonl` in openSkydive's application data
    (`~/Library/Application Support/dev.thinkflowlab.openskydive/` on macOS), so a restart does not reset it.
  - Run logs record that a sentence was heard and what was done, with text lengths, how loud it was and
    the code Google gives for why a Gemini reply ended, never your words. When two hearings of a number differ, they record how many numbers each had, which one
    differed and how (a sign, a digit), never the numbers. When a request is not run because the words the voice
    model quotes are not in the transcript, they record the quote's length, how many characters differ and what
    kind of difference it is (nothing quoted, a number, words, a sign, a negation).
