[← openSkydive](../README.md) · [All guides](README.md)

# Private mode

Turn on Settings → Privacy and safety → *Private mode*, then pick the app to share from the list of running
apps. The agent then works in that app only. The task is not written to History, also when you turn Private mode
off before it ends or follow it up later. While a task runs, the pill and the panel show the app, for example
"Sharing: Mail". With Private mode on and no app picked, a task does not start. The bar says to pick an app, and
Settings opens at Privacy and safety. A task from another agent through MCP is turned down with the same reason.

**Retry**, **Run it for real** and Run again on a private task start a task with the same request; a follow-up goes on
with its conversation. That task does not appear in History either, also after you turn Private mode off. openSkydive
remembers the last 8 tasks. When it no longer knows the task you try again, it leaves the new one out of History too.

Before each step runs, openSkydive checks the step's Python code. The check passes a step only if every use of
the desktop is `computer.app("Mail")`, with the name of the app you picked. It refuses:

- screenshots and reads of the whole screen,
- other apps, an app chosen by number or window title, and the app list,
- clicks and keys sent to the whole screen instead of to the app,
- imports, class statements, class patterns in `match`, and `str.format`,
- builtins outside a short list of plain ones such as `len` and `print`, for example `type`, `getattr`,
  `eval` and `exec`,
- names that start with an underscore, and generator, coroutine, frame and traceback attributes such as
  `gi_frame` and `f_globals`.

A refused step does not run and is not shown. The model is told which app it may use. In Dry run and Guide,
steps that click or type never run, and they are shown as before. Steps from another agent through MCP get the same check.

Windows on top of the shared app stay out of its screenshots. openJiuwen captures one window's own pixels:
ScreenCaptureKit on macOS, Windows.Graphics.Capture or PrintWindow on Windows, XComposite on X11. This is from
reading openJiuwen's source. It was not tested on each system.

## When the settings file cannot be read

An edit by hand that leaves out a brace, for example, makes `settings.json` unreadable. openSkydive then keeps a copy of
the file as `settings-unreadable.json` in the same folder. The bar says so when openSkydive starts, when you open the bar,
and after a change in Settings. While a task or its result is on the bar, that waits until you dismiss the result.

- **When openSkydive starts**, Private mode is on with no app picked, and nothing is written to History. The values that
  can still be read are kept. Where the switches for asking cannot be read, it asks before every step. Choose again in
  Settings → Privacy and safety; that save replaces the file.
- **While openSkydive runs**, it goes on with the choices it had before, also when the file is deleted. The next change
  you save replaces the file.
- **When openSkydive may not read or replace the file**, no change can be saved. Give your account access to the file and
  its folder, then start openSkydive again. Or move the file away and choose again in Settings, which makes a new file.
  If you start openSkydive again before that, it uses its defaults: Private mode off, "Ask before every click" off and
  History on.

After you repair the file by hand, start openSkydive again. It reads the repaired file at once, but the bar keeps the
choices from before until the next change is saved. An agent that already started keeps them until openSkydive starts again
or a setting it starts with is changed, such as Private mode or the model. If openSkydive started with the damaged file, that
agent shares no app and refuses every step on the screen.

The first change you save after the damage replaces the repaired file, which is then kept as `settings-unreadable.json`.
There is one such copy: a later one takes its place. openSkydive never reads it. To use it again, repair it, put it back as
`settings.json`, then start openSkydive again.

## What Private mode does not guarantee

- **Code written to get past the check could still reach another app.** The check reads the code text before
  it runs. The code then runs as Python with openSkydive's rights, and openJiuwen has no setting that limits it
  to one app. The check refuses only the routes listed above. Python may have other routes that the check
  misses.
- **Saved methods for the shared app run code the check does not read.** openJiuwen can add methods saved
  for an app, for example by an earlier task, to `computer.app("Mail")`. From reading openJiuwen's source,
  those methods act on the shared app, but their code is not checked.
- **What the shared app shows goes to the model**, including anything from another app that it displays, such
  as a pasted screenshot or a quoted message.
- **Guide mode can place a circle off its target**, because Guide circles use whole-screen coordinates and
  Private mode refuses whole-screen screenshots.
