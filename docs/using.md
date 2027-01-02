[← openSkydive](../README.md) · [All guides](README.md)

# Use openSkydive

## Modes

| Mode | What happens |
| --- | --- |
| Act | The agent does the task. It brings the app it works in to the front, so you see what it does. When it asks first is up to [Normal or Safe mode](#normal-and-safe-mode). |
| Background | As Act, with the same questions, but the app is left where it is and touching the mouse or keyboard does not pause it: you keep using the computer while it works. A step that needs the real mouse and keyboard, such as a click at a point on the screen, asks first in Safe mode and brings its app forward, and while that step runs, touching the mouse or keyboard pauses it as in Act. On Windows an [instant command](#instant-commands-no-model-call) uses the real keyboard without that question, because you gave the command yourself. |
| Dry run | The agent plans and shows each step; nothing is clicked or typed. When it is done, **Run it for real** does the same request in Act mode. A follow-up has no such button. |
| Guide | The agent shows you each step to do yourself. It circles spots on your main screen. For a spot on another screen it draws no circle, and the step says so. |

Choose the mode in the panel before you run a task; a task started by voice uses the mode chosen there. The app starts
in the mode you last picked. A task another agent asks for runs in the mode that agent names, and the panel shows that
mode while it runs. Your own mode is back when it ends. While the bar has the keyboard and its box is open or has
words in it, another agent's task is turned down. Retry of an agent's Dry run or Guide keeps that mode; any other uses
yours. Another agent can change your mode to Dry run or Guide with `set_mode`, but not from those to a mode that
clicks. That change lasts until the app closes. **Run it for real** runs that one task, and your mode stays Dry run.
Background replaces the earlier *Work in the background* switch in Settings: if you had it on and have picked no mode
since, the panel starts in Background.

The screen's edge glows blue while the agent works, and amber when it needs you.

If you touch the mouse or keyboard while the agent works in Act mode, it pauses within a moment (in Background
mode only during a step that took over the mouse and keyboard, and not with *Pause when I use the mouse or keyboard* off). The bar says so, and
**Resume** (or ⌘P in the panel) continues (⌘P still means Pause within a second of such a pause, and while a key of it is held since before); with Cloud voice on, so does saying "继续" (it goes on at once, and
touching the desk again pauses it again). What you pressed to start the task or to resume doesn't count, nor do
the agent's own clicks. On macOS, the mouse may also move on from your click for up to 5 seconds: once your hand stops, or
you press a key or a button, input counts again. While the agent is in the middle of one of its own steps, your input is hard to tell apart from
its clicks and keys. Two things pause it in the middle of the step too:

- Keep moving the mouse, to and fro, for about half a second. A knock or one short move does not count, and it does not
  work during a step that may drag something, or on Wayland.
- On Linux with X11, press a key or a mouse button, or turn the wheel. A click shorter than a twentieth of a second may be
  missed, and so may the wheel of some mice. A touchscreen, and input sent by a program such as a remote-control server
  or an on-screen keyboard, may not count. On Windows, macOS and Wayland keys, clicks and the wheel do not count here.

If you keep going, it pauses once that step ends in any case; to stop it at once, press **Esc Esc**. For this openSkydive
looks at where the pointer is and, on X11 and macOS, at when your keyboard and mouse buttons were last used, never at which key, and writes neither down.
Turn it off in Settings → Privacy and safety.

### Notes for one app

Keep short notes the agent follows in one app, for example Mail: *Sign emails with 'Best, Sam'*. Add and remove
them in Settings → Notes for one app. A task gets an app's notes when its request names the app, or when that app
was in front as you last opened the bar (on macOS and Windows). On Windows an app in front goes by its Start menu name if it comes
from the Microsoft Store or is File Explorer, else by the name Task Manager shows. Other tasks never see them. You can keep notes for 10 apps, 5 notes per
app, 200 characters per note. The check before risky steps never reads notes, and the agent is told that
notes change no confirmation. *Never send notes* keeps them stored and sends none.

### Normal and Safe mode

Pick one in Settings → Privacy and safety. A choice you saved before stays as it was.

- **Normal mode** (the default) does what you asked without asking again, also when it sends, pays, moves a file to
  the Trash or the Recycle Bin, or **runs a command in a terminal or the Run dialog**. It still asks before it deletes
  something for good, and before it pays when you did not say both how much and to whom. On Windows the
  agent presses most shortcuts with Ctrl or Alt, such as Ctrl+S, on your keyboard in the app in front without asking. It
  still asks once before one that is known to send, discard, quit or close a document, such as Ctrl+Enter or Ctrl+Q, before
  one that an app would run as a command, and before Alt+Space and Ctrl+Shift+Space, which open openSkydive or a launcher.
  It does not know which other shortcuts a program took for itself, or the key you chose to open openSkydive: Windows may
  give such a shortcut to that program instead of the app in front. Safe mode asks once before each of them; Background and
  Private mode do not. In both modes it presses none in a terminal, a developer tool with a terminal pane open, a
  remote desktop, a virtual machine, a Windows prompt for a password or a permission, or a program it cannot identify.
  openSkydive knows the shortcuts that delete files for good, such as
  Shift+Delete. For the rest it asks the task's own model: once about the task, while the agent plans its first step,
  and, unless the answer is that the task would never do either, again before each step that clicks or types. A
  payment goes without a question only when the amount, with its currency, and the whole name of the payee stand in
  your last words and in the window it works in, which openSkydive reads once more right before, and the step does
  nothing but that one click or key. A name with letters or another word right beside it may be part of a longer one,
  so it asks then too: "Pay $50 to Ben" is clear to it, "Send Ben $50" is not. Asking is what it falls back on: no
  answer means it asks you, and so does a step whose effect cannot be seen, because its code cannot be read or because
  it clicks a point or presses a key in an app whose text is not known or too long to send. When something was clicked
  or typed in a window since it was read, openSkydive reads it again before it judges the next step there, and asks
  you when that fails. The model can still miss one. With no model to ask, as with a brain that runs over a live
  connection, openSkydive asks as in Safe mode, but not about a shortcut that nothing marks as risky.
- **Safe mode** asks as well before a step that looks like sending, deleting or paying, before input that may run a
  command unless the agent says it is harmless, before a step that takes over the real mouse and keyboard, and each time
  repeated clicking starts.

After a no, the step stays not done until you say something new. In the same task, a step that the agent
writes the very same way does not run again; no model is asked. Your model is asked whether any other later step
that clicks, types or deletes is the same thing in another way; such a step does not run, and you are not asked again. Known limits:

- The model can be wrong either way, and without an answer in five seconds the step goes on.
- In Private mode, or when no model is set up for it, only the very same step is held back.
- The very same step is held back also where it would do something else by now, as on a page that changed or in another window
  in front. The agent can write that window into the step, which is then judged as any other. A brain that runs over a live
  connection cannot write one into a key press.
- Letting go of a drag is not held back in this way, so that the mouse does not stay pressed, nor are the clicks of repeated
  clicking that you agreed to since in Safe mode.
- A no to taking over the mouse and keyboard counts as a no to the step itself, also when it could be done without them. Say
  something new, such as "do it without my mouse", and it goes on.

#### Deleting in File Explorer

On Windows, openSkydive deletes a file or folder of a folder that is open in File Explorer as one action. The agent only says
which one, and whether for good. openSkydive finds the item on disk, compares it with your words, deletes it without the
keyboard or the mouse, and checks that it is gone.

- In **Normal mode**, "delete report.docx" moves it to the Recycle Bin without a question. It asks first when the Recycle Bin
  may not take the item, or when your words name no item. "Delete it" moves the only item selected to the Recycle Bin without
  a question if you selected it yourself.
- **The folder you say counts.** "Delete report.docx in Invoices" deletes it only from that folder or one inside it. An item of the same
  name in another folder stays: the agent is told so, and opens the folder you said or asks you. When the folder you said has an item of
  the name and so has the open one inside it, the agent asks which one. When openSkydive cannot tell whether you mean the folder it
  is in, it asks once and names that folder. So it does when you name two folders apart, as in "delete a.txt in Work, keep the one in
  Invoices". With an item of the name in each of two open folders, "the one in Invoices on drive D" is deleted without a question when it is
  the only one there.
- **Deleting for good is asked about once every time**, in both modes, also when you asked for it: with the item's name on
  disk, its folder and that it cannot be restored. After your yes it is deleted without another question. After a no it
  stays, until you say something new, such as that the Recycle Bin is fine.
- **Several items that you do not name**, as in "delete what I selected", go by the Delete key, and the usual rules for a step hold. In Normal mode openSkydive does not ask
  because a drive has no Recycle Bin, as a USB stick or a network drive may not: what it deletes there by key is gone for good.
- In **Safe mode** it asks Windows first whether the Recycle Bin takes what is selected. Where it does not, or where that cannot be
  told, the question before the key says that it is, or may be, deleted for good. With nothing selected it goes by the drive of the
  open folder. There are exceptions: this check can miss a step that does more than press Delete, and it does not cover
  Delete in a right-click menu.
- In **Safe mode** it also asks once before it moves an item to the Recycle Bin.
- In both modes nothing is deleted when several items fit the name and your words do not tell which, when none has the name you said (the agent asks which one),
  or when the item changed after it was checked. The same goes when your words name the item but do not ask to delete it: the
  configured model tells that, and which folder you say. Without its answer, as in Private mode, with no such model or when it is too
  slow, an item that your words name and the agent wants to delete goes to the Recycle Bin in Normal mode without a question. If you
  said another folder, that may be the wrong item: you can restore it from the Recycle Bin. Only a drive letter or
  a full path in your words, such as `drive D` or `D:\Work\report.docx`, is still compared then: when it is not that of the item or
  its folder, or when you name two folders apart, openSkydive asks once. A link is deleted itself, not what it points to.
- It never deletes past a file in use, a missing permission or, for good, a file or folder marked read-only: the agent tells you
  what is in the way. Inside one folder that is deleted for good, it stops at the first such file. A pause or a stop keeps the
  files of that folder that are not deleted yet; what is already deleted for good stays deleted.

It can delete up to 10 items of one folder in one go, when your words name each of them. A question about several items
shows every name. All this is on Windows only.

- **Before the first one** openSkydive checks all of them. If one is not certain, has changed, or is one that the
  configured model recognizes from your words as one to keep, none is deleted. Without its answer, the rule above holds.
- **After that** it deletes one after the other, and nothing already deleted is put back. When Windows does not let go
  of one, such as a file in use, that one stays and the others are deleted. When openSkydive cannot check what became of
  one, or one has changed meanwhile, it begins no other. A pause holds the ones not begun until you resume; a stop or a
  new instruction leaves them. Unless you stopped the task, the agent is told which are deleted, which are not, which
  were not begun, and which openSkydive could not check.

**Passwords.** In both modes, openSkydive types a password only into a field that it recognizes as one to sign in with.
Every other field for a password or a code is yours to type, also when you gave the text in your request: a code, a PIN, a
payment password, a new password, a password in a window of the system that openSkydive knows, and one in a window that
cannot be read whole or that has a button for sending, deleting or paying. The agent then asks you to type it, and to say
when to go on. A step that does more than type the password into one named field is not run. A field that is not marked as
one, and whose name does not say so, may not be recognized.

- In **Normal mode** it types a password without a question, but only one that you typed or said yourself in this
  task, word for word ("Log in to Chat, the password is ..."), and only for the app you named or the website whose
  address you wrote, such as `example.com`. It asks the task model two questions at once, both without the password.
  From your words alone: which app or website is it for, and do you want it typed? From the window's buttons, texts
  and links alone: is this an ordinary sign-in? openSkydive itself then compares the name in your words with the app's
  whole name, or with the page's address: a password for "Chat" is not typed into "Chat Reader". Any name that the
  computer has for the app counts, such as WeChat for 微信. It reads the window again right before it types. On Windows
  it first puts the text cursor into that field, and reads the window once more after it. The model can misread you.
- Where the window is not the one you named, it types nothing, asks you nothing, and tells the agent to find the right
  one. After two wrong windows, or the same one twice, it leaves the password to you.
- In every other case Normal mode leaves the password to you too: in Private mode; when the model does not clearly say
  yes or cannot be asked; when the window has too much text to send whole or changes in the meantime, has another
  password field, or shows text in something that is no text field; when the words differ, as after a word misheard;
  when you gave more than one password, or one of digits only; and when the app or the address cannot be told. On
  Linux openSkydive does not see the address of a web page, so a password in a browser that it recognizes is always
  yours to type there; a rare browser may pass for an app. A password in what another agent asked is never typed; one
  that you add yourself to its task may be.
- In **Safe mode** it reads the window, asks with the names of the app and the field but without the password, and reads
  the window again after your yes.

On Windows openSkydive counts the dots that the field shows for the password, without reading it. When some are missing, it
does not sign in. Some fields show no dots that it can count, and then it does not sign in either. It may clear the field and
type the password once more. When it still cannot confirm the whole password, it stops there and says so: look at the
password field, then tell it to go on. On macOS and Linux it does not count the dots, so there it cannot tell whether the whole
password arrived, and it goes on when the typing gave no error.

Before it first types into an app that it has not seen yet, openSkydive reads the window for such a field,
unless the step names a field that it knows. An app that is not open yet is opened in one step and typed into in the next.

A task that [another agent](mcp.md) hands over follows the same choice. For one that it drives itself, your
model judges each step in the same way, but your own words are not known: every step judged to pay is asked about. In
Private mode those steps are not sent to your model, and openSkydive asks as in Safe mode.

When an app itself asks whether to save your changes or replace a file, and you did not say which, the agent is told to
leave that window to you, in both modes. openSkydive also refuses a press on such a button when it recognizes the
question on screen. It does not recognize one answered with a key or by a click at a point, with one exception: when Windows itself asks
whether to replace a file, as it does when you save under a name that is taken or copy files, openSkydive can know the window by how
it is built. When it does, it leaves the window to you, or asks you in Safe mode. When
you asked for that very file to be replaced, by its name, Normal mode does not ask you again. It may not recognize a window that an app draws
itself or one that is slow to appear, and does not check the steps of a task that another agent drives.

In Normal mode, if a step may have clicked something that was not planned, the task goes on and says so at the end. In
Safe mode it pauses. In both modes, touching the mouse or keyboard pauses as [Modes](#modes) says, Esc Esc stops, and
Private mode holds.

### How sure is "asks first"?

This is about Safe mode, except where it says otherwise. For most apps, openSkydive judges whether a step is risky
from the words the agent uses to describe it and from the keys it presses. This catches most risky steps and misses some. Overwriting a file and closing without saving count as risky; a button that says
only Replace does not, as in find and replace. For a hard guarantee, turn on Settings → Privacy and safety → *Ask before
every click or keystroke*. With it on, every step that changes anything waits for you. On macOS and Windows, a save,
submit or send that an edit request does not name asks as well.

Normal mode closes a window without asking. If the app has several and you asked for one, it closes the one used
last, leaves the others open and tells you how many are left. In Safe mode openSkydive asks before every close it
recognises, and names the app and the window's title where it can tell them. That covers a direct close, the window's own
close action, the shortcuts that close a window and, on all three systems, the close button of a title bar, which
openSkydive knows by its role or by where it stands, not by its name. It can miss the button of an app that draws its own
title bar. A step that does not show which action it does, or which button it presses while the app has such a close button,
asks too, as it may close a window. Whether to save stays your answer in both modes.

On Windows, while a menu that Windows itself draws is open, such as *Show more options* in File Explorer, Safe mode
does not carry out a step in that app that does not show which item it would choose: a click at a point, a click on
an element whose text the agent has not read, text, or a key that may choose an item, such as a letter, a digit,
Enter or Space. The same goes for the command "press Enter". A key in a step that openSkydive asks you about anyway
still goes after your yes. A click with the real mouse at a point of the screen counts whichever app it is for; one
on an element that was read goes on. So the agent has to read the menu and click the item by its number, and
openSkydive then asks when the item is, for example, Delete. In a submenu, such an item may not be carried out at
all.

A step that may open a menu, by a right click, the menu key or Alt and a letter, has to end there: a click, text or
such a key after it in the same step is not carried out, in whichever app and also where it would have been
harmless. The same holds when the step does not show which mouse button or key it uses. If a menu opens just before
a step is sent, or Windows does not say whether one is open, the step is held back too. Menus that an app draws
itself are not covered, and neither is one that a left click opens earlier in the same step.

In Safe mode, openSkydive also asks before each step that uses a shortcut in
[`RISKY_CHORDS`](../bridge/openskydive_bridge/chords.py). Examples include Ctrl+Enter to send, Cmd+W to close a tab,
Alt+F4 to close a window and Shift+Delete to delete. The question names the shortcut and warns if it may run more than
once. You may also see a question when Ctrl+Enter would insert a new line in your app. Normal mode asks only about those
that delete for good: Shift+Delete, Shift+Backspace, and the shortcuts that empty the Trash. On Windows it also asks about
those of that table with Ctrl or Alt that do not close a window, and about [a few others](#normal-and-safe-mode).

If the model computes a restricted shortcut during a step, driver patch 0071 blocks it unless you approved that shortcut
for the step. In Normal mode that holds for the shortcuts that delete for good. The agent can request approval by spelling
out the shortcut in a separate step. With an earlier driver, Safe mode asks before a step whose keys openSkydive cannot
identify.

Some shortcuts depend on the app or the menu. The shortcut check excludes Ctrl+D, Win+L, Ctrl+Shift+H, Cmd+Shift+H and
sequences such as Alt+F followed by C, and it counts Cmd+Option+Backspace only where the Finder gets it.
Other checks can still ask about these steps.

A click at a point, as on a page drawn as one picture, has no button name to go by. Before a step that clicks at a point,
openSkydive reads the text there, or up to 24 pixels beside it, on your computer. It asks when that text names something
risky, such as a price. It does not ask in these cases:

- The text cannot be read. On Linux this needs the `local-ocr` extra.
- One such read took longer than 8 seconds: the clicks of that task are not read any more.
- The button shows only a picture.
- The step's code does not write out the point or the app, names the app in another way than the last look did, or is a `run_plan` step.
- The last pictures the agent was given do not show that window, or there was a separate one for each of several windows.
- An earlier click of the same step changes the text.

Input to an app that runs what it is given as a command does not depend on those words. In Normal mode it is not asked
about, unless it may delete for good or make such a payment, or it is a shortcut with Ctrl or Alt on Windows, such as Ctrl+V. In Safe mode, unless the agent says that the
command is harmless and the question could show all of it, openSkydive asks before each step that types, pastes, drops something or presses a button there: in terminals (an editor counts
while its terminal pane is open), Script Editor and Automator on macOS, and the Run dialog and PowerShell ISE on
Windows. The question shows the whole typed command, and **Allow** stays greyed out until all of it was on screen. For text from
the clipboard, a dropped file or a Run button, it says that it cannot show what would run. It does not ask again for the
Enter right after a typed command that you allowed, in the same place, nor for the later clicks of repeated clicking
that you agreed to. Safe mode always asks about text whose first line is empty or invisible, because it may run what already
stands there.

Which app a step means, openSkydive finds out by itself. It lists the apps again when the step gives a number of an
earlier list, and reads an app that is not in any list, which opens it if it is closed. On Windows it waits only for
what the step names; the other open apps are read in the background. It does not ask you what it cannot tell. The step
is not run, and the agent is told why, when the code names no app, when text is typed after a click or a shortcut of
the same step that may open a terminal pane or an address bar, when an app cannot be found or its number now means
another app, and when Windows does not say within ten seconds what the app is. Plain text without a line break is
typed after a click, as it runs nothing by itself. An app that the step had to open first gets its input in the next
step if it may start a command line. After three steps in a row that were not run, the agent is told to stop trying and
say which one was not done; if the task ends without it, openSkydive says so itself. A pause also ends these reads at
once. openSkydive does ask when reading the open apps fails, and when an open app is not in any list while a terminal
is open.

On Windows, a program that has a console but shows only a window of its own does not count as an open terminal while
the input goes elsewhere. In a plan, shortcuts with Ctrl or Alt are asked about as in any other step: a few in Normal
mode, each one in Safe mode.

On Linux, several lines are pasted into a terminal only when the question showed all of them and you allowed it. Some
terminal programs run each line as soon as it arrives, and openSkydive cannot stop that midway; the question says so.

In Safe mode on Windows and Linux, search boxes and launchers ask only about what is typed or pasted into them. File Explorer on
Windows does so while its address bar, one of its menus or one of its dialogs is open. Otherwise it asks only
about keys that may delete or start a file, undo something
or open a menu, so making and naming a folder does not ask,
and neither does Ctrl+L, which only goes to the address bar: what is typed there does.
Not covered: Spotlight, a terminal inside a web page or a remote desktop, an app that runs code typed into its own
window without a terminal (such as IDLE, RStudio or a database tool), and opening a script file by double-clicking it.

For your first try, open an app with nothing sensitive in it. Before you allow a step that sends, pays or deletes, check
the target and the content yourself.

## Change course mid-task

Type in the panel while it works ("not 30, make it 20") and press Enter: the agent
reads it before its next step. Clicking and typing in the panel is using the mouse and keyboard, so the agent
usually pauses meanwhile, and goes on once it has your change. If you paused it with **Pause** or by voice, it stays
paused until you resume it. A question open then is withdrawn and asked again
only if still needed, and so is a guide's pointers. Words the agent did not get to before it finished come back
to the box. Retry, a follow-up and the history keep the changes it read. Retry on a follow-up goes on with
its conversation, so "now delete it" still knows what "it" is. The classic agent cannot do this and
says so: stop it, open the bar, press **Follow up** and send the change.

**Stop** ends a task at once. **Resume**, the triangle that comes in its place, starts a new task that is told what the
stopped one was asked, and to look at the screen first and go on from there. It runs in the mode the stopped task ran
in, unless you picked another since. After a stopped **Run it for real** that is Act, and the button says so.

After a stop, what you type in the opened bar starts a new task that knows nothing of the stopped one. Press **Follow
up** over the box to go on from it with your own words. After a task is done or failed it is the other way round: what
you type or say next goes on from it, and **New task** starts one that knows nothing of it. The two switch back and forth
until you send, and your words stay in the box.

## Windows direct input to controls (preview)

Turn on **Settings → Privacy and safety → Send input directly to controls (Windows)**
before starting a task. The agent can click or type in supported controls even when another window covers
them. Global mouse and keyboard input and repeated clicking are disabled. If a control requires the foreground,
the agent needs your help. Keep the window open and restored. Apps may bring themselves forward.
**Pause when I use the mouse or keyboard** still pauses the task in Act mode if enabled. This switch is
off by default and leaves your confirmation settings unchanged.

## Shortcuts

| Action | macOS | Windows and Linux | Works |
| --- | --- | --- | --- |
| Open the bar / put it back | ⌥Space | Alt+Space (Linux: Ctrl+Shift+Space) | anywhere |
| Stop | Esc Esc | Esc Esc | anywhere, while a task runs or an answer is read aloud |
| Pause / resume | ⌘P | Ctrl+P | in the panel |
| Microphone | ⌘D | Ctrl+D | in the panel |
| Act / Background / Dry run / Guide | ⌘1 / ⌘2 / ⌘3 / ⌘4 | Ctrl+1 / 2 / 3 / 4 | in the panel |
| Allow / skip a confirmation | ⌘↩ / ⌘⌫ | Ctrl+Enter / Ctrl+Backspace | in the panel |
| Run a failed task again | ⌘R | Ctrl+R | in the panel |
| History / Settings | ⌘Y / ⌘, | Ctrl+Y (Linux: Ctrl+H) / Ctrl+, | in the panel |

On Windows, Ctrl+Shift+Space opens the panel too, until you set your own key. Use it if another app has taken Alt+Space.

If another app has the key that opens the bar, the panel and Settings → Shortcuts say so, and name the other key that works,
if there is one. If another app has Esc, the bar says *Esc Esc is off* while a task runs or an answer is read aloud: use **Stop**. openSkydive asks
the system for the open key as it starts and when you change it, and for Esc as a task starts or a reading begins.

The bar's buttons are icons. Only **Stop** has its key written beside it, *Esc Esc to stop*, and stays in one place while a task
runs. Beside the badge of cloud voice there is not always room for the key. Point at a button to see its name, and its key if pressing it does
something now: while another app has the keyboard, only the keys that work anywhere show. Click in the panel to give it
the keyboard. On Windows, Ctrl+Y in the box does again what you undid, and Ctrl+Backspace there erases a word, so in the
box they do not open the history or skip a question; click on the panel beside the box first. On Linux the system's tooltip says what a
button does. The box has one main button: the microphone
while it is empty, **Run** (the arrow up) once it has words. A microphone that listens stays beside it, so that you can turn it off.

A button that lets the agent act takes no click in the first half second after it came or moved, so a click on its way to
**Stop** cannot allow a question that has just appeared. These are the button that allows a question, the yes to a number
read back, **Retry**, **Run it for real** and, once the panel has opened, **Run** and **Stop current task and run this**.
The button is greyed out for that half second, and shakes with a yellow edge if you click it too early: click again. Every other button works at once. The second click of a double-click does not press
a button that has just come. Shortcuts do not have this wait. While a task is paused, **Pause** on Linux stays in its
place, greyed out, and **Resume** is at the left of the other buttons.

The arrow at the right end opens the bar and puts it back, as ⌥Space does. A task that runs goes on in the pill; one that
ended is put away and stays in History.

In the panel, a question or a failure scrolls into view by itself. The button that allows a question, and its key,
work once the whole question has been in view for half a second. A question with a picture or a
command, or too long for the pill, says *Needs your OK* there: press **Review** to see all of it.

While the agent thinks or works without Cloud voice, a crossed-out microphone on the pill says that nothing listens.
The arrow beside it opens the steps, with a box to type a change.

The bar shows a **Pause** button on Linux only. ⌘P / Ctrl+P in the opened bar pauses in every mode and on every system, and in Act
so does your mouse or keyboard, unless you turned that off.

A panel shortcut goes by the letter, digit or mark on the key. On a layout without Latin letters, and for a shortcut with
⌥ or Alt, it goes by where a US keyboard has that letter. A shortcut you changed in an earlier version stays on the key you
pressed for it, until you set it again.

Change any of them in Settings → Shortcuts: click a shortcut and press the new keys. Esc Esc is fixed. Settings →
Shortcuts → *Show shortcuts when you point at a button* turns the keys off there.

## Appearance

The bar opens at the top of the screen. Drag it by any empty part to where you want it, on any screen; it stays there.
Double-click an empty part to send it back. When a step uses the shared mouse, its clicks pass through the bar for
up to 3 seconds; the bar's own buttons cannot be clicked meanwhile. **Esc Esc** still stops the task, unless that step
presses keys itself.

**Settings → Appearance → Show mascot** (on by default): Glide the owl sits in the bottom-right corner and
shows by its pose how the task is going. Click it to open the bar, or drag it anywhere on the screen; it stays there.
Right-click it and choose **Hide until next start** to send it away until you open openSkydive again, or until you turn
**Show mascot** off and on. While the agent clicks and types, clicks pass through it.

The bar has two sizes:

- **The pill**, while a task runs: one line that keeps its width while the task works or is paused. A question or a
  failure is wider and takes as many lines as it needs, with its buttons under it. Nothing the agent sends makes it
  larger than that. A few seconds after a task is done or stopped, the pill folds to a small **Done** or **Stopped**; its
  arrow opens the bar. **Answered** in its place means that the agent took no step: it only answered or
  asked you something.
- **The panel**, once you open it: every step with a tick, the full answer, earlier turns, and a box to follow up. When the
  task ends, open the bar and click the mic to say the follow-up. **Settings → Voice → Keep listening** (off by default) does that
  with dictation after each task of yours, until you turn the mic off; while the bar is closed nothing listens. The box says *Listening…* while dictation
  listens, and a line under it why it does not. Empty the box while it listens to drop what you said. The next sentence then waits in the box for **Run**.
  **Settings → Voice → Speak answers aloud** (off by default) reads the final answer and each question out with
  a voice on this computer, for when you are looking at another screen; with no local voice for the language it
  stays silent rather than use one online. Nothing is spoken in Private mode. While a task runs, **Esc** in the panel stops only the reading and **Esc Esc** stops the task; once the task is
  done, either stops only the reading and the answer stays on screen. Dictation takes nothing while an answer is
  read, and nothing is read aloud while Cloud voice is on or opening.

<table>
  <tr>
    <th width="50%">Pill</th>
    <th width="50%">Panel</th>
  </tr>
  <tr>
    <td valign="top"><img src="../assets/appearance/pill.png" width="100%" alt="The pill during a task: the current step, Choosing PDF, a crossed-out microphone, Stop, and an arrow that opens the bar."></td>
    <td valign="top"><img src="../assets/appearance/panel.png" width="100%" alt="The panel after the task: four ticked steps, the answer Saved Q3-revenue.pdf to Desktop, and a box to follow up."></td>
  </tr>
</table>

Press **⌥Space** to open the panel and type there, and again to put it back.

The box grows with your request. **Enter** runs it and **Shift+Enter** starts a new line.

**History** opens your finished tasks inside the panel. Click one to see its whole request and its result. A result
keeps the language the interface had when the task ended. **Edit and
run again** puts the request back in the box and turns dictation off, so that it does not replace the request. Turn it
on again with the microphone button: it listens once the box has no text you typed or put back. If it was on before, it is on again the next
time you open the bar. Cloud voice stays on, and a task you say to it still starts.

### Interface language

The windows, the menus and the questions openSkydive asks, on screen and read aloud, are in one language: your system's, or
English where openSkydive has no text in it (Traditional Chinese included). Pick another at the bottom of the list in
Settings; **Same as the system** goes back. Only the screen changes at once: a question read aloud follows with your next request. What the
agent answers stays in the language you use with it. Its step titles, which questions quote, are in that
language too; for a Chinese request in an English interface the model is asked to write them in English.

If you used version 0.4.0 or earlier, your settings may name English although you never picked it, and it stays English
until you pick another.

### My language

Settings → Appearance → **My language**: Automatic (the default), English, 中文（简体）, 日本語, 한국어, Español,
Français or Deutsch. Automatic leaves each model to tell your language from what you say and type. Pick yours when it
guesses wrong, for example when a short English request gets Chinese steps, or when cloud voice writes "继续" as "繼續"
or hears "click it" as another language. A picked language:

- is named to the task model with each request, which then writes its step titles and answers in it;
- is given to cloud voice's speech recognition as a hint (GPT Realtime, OpenRouter and Gemini) the next time you turn
  cloud voice on. Qwen and GPT-Live are not told and still guess ([why](live-voice.md#setup));
- is named to the Qwen Omni brain too, when it decides the task;
- is the language the microphone's speech recognition listens in, instead of your system's.

The language's name goes to the model providers you already use, with your request or your speech. A task another
agent starts through MCP goes without it.

## Undo that

Say or type `undo that` after a task, and openSkydive puts back the text that its last request typed over. It uses no model.
`undo it`, `revert that`, `take that back`, `change it back`, `put it back how it was`, `撤销`, `还原` and `改回去` do the same. Only
the whole sentence counts: `undo that and send it` goes to the agent.

- **What it puts back:** the text of a field that was empty or had one short line. It types only while the field still says what the
  agent left there, so what you wrote since then stays. If the window's title is another one now, or cannot be told,
  it asks first.
- **What it cannot put back:** clicks, keys, saved, sent or deleted things. It names those steps. It also says when it did not keep a
  field's old text: from password fields it keeps nothing, and it does not keep long texts or several lines. A line with formatting
  (bold, a link) comes back as plain text.
- **How long:** until your next request that may act, and for at most 10 minutes. A field whose window was closed can still be put
  back within that time: open the window again and repeat it.
- **On Windows, a browser window that another window covers whole** (in Background, say) still reports the text from before. Undo then
  says that it is not sure, and what the agent typed there may not have been kept. Uncover the window and look.
- When the last request typed nothing, or in Dry run and Guide, the sentence goes to the agent. So does it after a task that another
  agent drove.

It goes through the same safety gate, Private mode, Pause and **Esc Esc** as every step.

## Instant commands (no model call)

For a local timer, type `set a timer for ten minutes` or `设置十分钟的计时器`. Use `how long is left?` or
`计时器还剩多久` to check a single timer. Use `stop the timer` or `停止计时器` to cancel it.

For an alarm, use `set an alarm for 06:30` or `设置上午六点半的闹钟`. For a reminder, use
`remind me in two hours to call Mia` or `两小时后提醒我给小米打电话`. Use `list timers` or `查看计时器` for the
deadlines. The list omits reminder text. The alarm window displays that text when the reminder is due.

Keep openSkydive running to hear an alarm. After a restart, the window shows overdue entries with their
original times. Stop dismisses all entries on display. Snooze delays them by nine minutes.
To delay one due alarm, use `snooze the alarm` or `闹钟稍后提醒`. If you turn the clock back while an alarm
is on screen, use the button. The command checks the current clock.

The [local schedule](privacy.md) can contain 20 entries. Use a duration of at most seven days.
The app deletes the schedule when you dismiss the last entry. Cloud voice still sends speech to the
provider you chose. Type a reminder to avoid transmitting it as speech.

On macOS, say `switch to Notes` or `切换到备忘录`. Use the name of one running app.
Say `hide Notes` or `隐藏备忘录` to hide its windows while the app stays open.
Use the switch command to bring it back.
On Linux with X11 and `/usr/bin/xdotool`, say `switch to Thunar` or `切换到Thunar`.
Use the process name or window class of one local window.
On Windows, say `switch to Notepad` or `切换到Notepad`. Use the registered app name or the program name without `.exe`. The local command requires one matching window on the current desktop.
If several apps match, the request goes to the model. Guide and Dry run leave the current app in front.

On Windows, say `minimize this window` or `最小化当前窗口`. Say `maximize` or `最大化` to fill the work area.
Use `restore this window` or `还原窗口` to return a maximized window to its previous size.
After `minimize`, or after a request that the model answered, `restore this window` goes to the model, because it can mean a minimized window.
The command checks the foreground window and its process again before sending the request.
An app can finish a resize after you press Stop.

On Windows, say `left half` or `右半屏` to put a resizable window on one half of its screen, without the taskbar.
The screen is the one with the middle of the window. With two screens, say `move to the other screen` or `移到另一个屏幕`.
The window takes the same share of that screen. A maximized window is restored first and stays maximized on the other screen.
Say `put it back` or `把窗口放回原位` to undo the last move. This works while the same window is in front at the place
where the move left it and the screens are unchanged. Otherwise the model gets the request.
If the app keeps a size of its own, openSkydive says that the move failed.

On Windows, say `Notepad left, Explorer right` or `Notepad放左边，Explorer放右边` to put two apps side by side.
Each name needs exactly one open window, as for `switch to`, and both windows have to be on the same screen.
`Put it back` then undoes the move of the left window only.

On Windows, say `next window` or `下一个窗口` to bring the window behind the one in front forward, as Alt+Tab does once.
The model gets the request when that window is minimized or waits for a dialog, or when a window is kept on top of the others.
`Full screen` also goes to the model on Windows. Each app has its own way to fill the whole screen.

On Linux with X11, say `maximize`, `restore this window`, `full screen`, `exit full screen`, `minimize` or `next window`,
or `最大化`, `还原窗口`, `全屏`, `退出全屏`, `最小化` or `下一个窗口`. The bridge asks the window manager and then reads the result.
Halves, the other screen and `put it back` go to the model there, and on Wayland every command does.
In a browser `exit full screen` goes to the model too, because a video on the page can be what is full screen.

On macOS and Windows, type `close Calculator` or `关闭计算器` with the app's displayed name.
The local command closes the app's window, the one used last when it has several, and tells you how many are left. It
does not ask. In Safe mode the agent does the step instead and asks first. If the app asks whether to save changes,
answer that question yourself.

On macOS and Linux, say `open Downloads`, `open the Pictures folder` or `打开文档文件夹`.
Use the word `folder` for Home, Desktop, Documents, Music, Pictures and Videos. On macOS, Videos opens Movies.
Linux needs `xdg-user-dir` and `xdg-open`. The local command skips symbolic links and locations outside your home folder.
Guide and Dry run preview the command without opening a folder.

On macOS this also opens the Applications folder and pages of System Settings, as in `open Wi-Fi settings` or
`打开声音设置`: Wi-Fi, network, VPN, Bluetooth, printers, mouse, display, sound, notifications, battery, storage,
wallpaper, login items, date and time, language and region, microphone and camera privacy, software update and About.
A page takes the word `settings` or `设置`, so `打开蓝牙` still goes to the model. A name that an app may have too, such
as `display settings`, opens a page only as the first task of a conversation, and so do `打开文稿文件夹`, `打开影片文件夹`,
`open the Movies folder` and the Applications folder.

openSkydive then says that it is opening the folder or page, not that it is open: it does not check that the window is
in front. For a page it does check that a System Settings window gets the page's title within about three seconds, since
an update of macOS may move a page. It knows the titles in English and in Chinese. With macOS in another language, a
page whose title differs from both goes to the model after that time. The model also gets the request when macOS does not
take it for a folder or a page. While no mouse is connected, macOS hides the Mouse page, and the model gets that request
at once.

Say `make a folder named "Travel Plans" in Downloads` or `在下载里新建名为照片的文件夹` to create one folder.
Put English names with spaces in double quotes. The local command accepts up to 80 letters, numbers, spaces,
underscores and hyphens. It leaves existing files and folders untouched. Guide and Dry run show a preview.

On Windows, select one file in Downloads with Explorer in front. Say `zip the selected file` or `压缩选中的文件`.
For example, `Travel Plans.txt` produces `Travel Plans.zip` beside the original. An existing ZIP stays intact.
The local command accepts files up to 16 MiB with a simple name and at most one extension.
It skips links, hidden files, temporary downloads and ZIP archives. A changed selection cancels the command.
The ZIP contains the bytes read at the start. The final check compares file identity, size and modification time.
An edit that preserves all three can go undetected.

To rename a file under the same conditions, select it in Explorer and say
`rename the selected file to "Trip Notes"` or `把选中的文件重命名为“旅行”`. Leave out the extension.
For example, `Plans.txt` becomes `Trip Notes.txt`. To undo the change, select the renamed file and say
`rename the selected file to Plans`. Windows refuses a name already in use.

Say `again`, `do it again`, `once more` or `再来一次` to run the last of these commands once more, for example after
`scroll down` or `next track`. It runs as if you had said its words again, in the window that is in front now. A command that asks first
asks each time, whatever you answered before. This works in the same task, also when the command failed or you skipped it.
After a stop, or a request that the model carried out, `again` goes to the model. So does it when the command cannot run at that moment. It does so after `undo that` and `put it back` too, where it could mean either of two things.

Say `show my latest download` or `显示我最近下载的文件` to select a file in Finder or a Linux file manager.
The command uses the latest modification time in Downloads. A file can retain its original date after download.
The command skips dotfiles, symbolic links, directories and common temporary download extensions.
If two files share the latest time, the command selects neither. Linux needs `xdg-user-dir`, `gdbus` and a file manager
that provides `org.freedesktop.FileManager1.ShowItems`.

Say `show my latest screenshot` or `显示我最近的截图` to select the most recently modified screenshot.
The command looks on the Desktop on macOS and in the Screenshots folder on Windows and Linux.
It checks common English and Chinese screenshot names with PNG or JPEG extensions. It skips links and files outside
your home folder. It leaves the image unopened. Custom screenshot locations and names may give incomplete results.

These commands run on your computer without calling a model when the window in front is a web browser openSkydive knows:

- **Tabs**: `next tab`, `previous tab`, `tab 3`, `the last tab`, `new tab`, `close this tab` (asks first in Safe mode), `reopen the closed tab`,
  `下一个标签页`, `切换到第三个标签页`, `新建标签页`, `关闭标签页`, `恢复标签页`. In Opera `the last tab` goes to the model, and on a Mac
  `find on this page` too.
- **Page**: `go back`, `go forward`, `refresh the page`, `go to the address bar`, `find on this page`, `bookmark this page`, `后退`, `前进`, `刷新`,
  `地址栏`, `页内查找`, `收藏这个网页`. In Chrome, Edge, Brave and Chromium also `the browser's home page`, `the downloads page` with `open` or `show`
  before it, and `open the history`.
- **Scrolling**: `scroll down`, `scroll up`, `scroll down a little`, `scroll to the top`, `scroll to the bottom`, `向下滚动`, `往上一点`, `回到顶部`,
  `滚动到底部`. On Windows and macOS also `scroll to Delivery dates` or `滚动到“运费说明”` with a text of the page.
- **Zoom**: `zoom in`, `zoom out`, `reset zoom`, `放大`, `缩小`, `恢复默认大小`.
- **Text**: `select all`, `copy that`, `cut that`, `paste`, `undo`, `redo`, `全选`, `复制`, `剪切`, `粘贴`, `撤销`, `重做`.

openSkydive answers these questions on your computer in all modes, including when you share one app. The panel displays the result without sending it to cloud speech. A paused question waits for Resume. Time and date answers use the clock at resume.

- Time and date examples include `what time is it?`, `what day is it?`, `现在几点了` and `今天星期几`.
- Ask for a city’s local date and time with `what time is it in Tokyo?` or `伦敦现在几点`. The app uses a built-in list of 22 cities and the computer’s time zone database. Unknown cities go to the model.
- Ask `how many days until 24 December?` or `到12月24日还有几天`. The app counts calendar days from today in your time zone. Without a year, it uses the next occurrence. Today counts as zero.
- Arithmetic examples include `what is 12 times 7?`, `15% of 80` and `12乘以7等于多少`. Results below one in absolute value can show extra decimal places to preserve six significant digits.
- Unit conversions include `5 miles in km`, `20 celsius in fahrenheit` and `5公里是多少英里`.

The whole request must match a command. openSkydive sends ambiguous requests such as `next page`, `1,500 + 200`, `3 - 5`, `24/7` and `1920x1080` to the model. To ask for subtraction, say `what is 3 - 5` or `3 - 5 =`.

On Windows or a Linux desktop with loginctl, say `lock the screen`. The bridge waits for the current session to report a lock. If the bridge cannot confirm the lock, check the screen before you leave. Background, Private mode, sharing one app and requiring confirmation for every step each disable this local command.

Say `take a screenshot` or `截个屏` to save a PNG. Windows and Linux with X11 capture all displays. On macOS, the screen helper saves the main display to your Desktop. If the helper or Screen Recording permission is missing, the model receives the request. The local command requires Pillow and a folder that allows hard links. On X11, Pillow needs XCB. A second capture with the same name fails. Guide and Dry run leave the screen unread. Private mode, sharing one app or requiring confirmation for every step blocks local capture.

On macOS, Windows or GNOME, use `dark mode on` or `dark mode off` to change the desktop theme. Windows changes both the system and app settings. On GNOME, turning dark mode off restores the default preference. Apps can ignore that preference.

On macOS, openSkydive explains why it needs System Events before macOS asks for Automation permission.
If using the macOS dialog pauses the task, press Resume to continue. Stop cancels the request.
Decline the first question to skip the request. If macOS denies access, openSkydive sends the request to your chosen model.
You can review access in System Settings → Privacy & Security → Automation.

To enable [weather forecasts](privacy.md#optional-weather-forecasts), launch the app with `OPENSKYDIVE_WEATHER=met.no`.
Ask `weather in Tokyo` or `东京天气怎么样`. In Act mode, the app sends the city's approximate coordinates to MET Norway
and shows the forecast for the displayed UTC hour. It reuses that forecast until it expires. Guide and Dry run preview the request locally.
If MET Norway times out, the app reports that the forecast is unavailable.

The normal model settings apply when the service is off or the city is outside the clock's list of 22 cities.
They also apply in Background or Private mode, when sharing one app or when every step requires confirmation.

On macOS, keep one player open, either Music or Spotify. Say `pause the music`, `播放音乐`, `next song` or `上一首`.
openSkydive explains the Automation prompt for that player. Skip cancels the command.
If both players are open or neither is running, the request goes to the model.

On Windows and Linux, try `pause the music`, `play music`, `next song` or `previous song`. Windows uses the current media session. Linux checks up to four MPRIS players and gives priority to the one playing. A tie stops the command.
Play and pause check playback status. Next and previous report that the player received the request. Use a separate task after a model reply.

Use `open GitHub`, `open example.org` or `search YouTube for night trains` to open the default browser. A name or address in quotes, like `open "example.org"`, opens the same way. The browser sends the search words to the named site. A request to search the web uses Google. Search words keep their capitalization. Say `search Google for trains` to search directly. The planner receives requests such as `Google trains` because Google also names apps and services.
In Background or Private mode, with one shared app or with confirmation required for every step, the local command does not open the browser. Guide and Dry run leave the browser unchanged.

On Linux, Windows and macOS, use `louder`, `quieter`, `volume to 30`, `mute` or `unmute` to change the computer’s audio output. Chinese commands include `大声点`, `小声一点`, `音量调到30`, `静音` and `取消静音`.
Each command uses the output selected at the first read. The microphone stays unchanged. The panel reports successful changes without a cloud speech request. Relative commands change volume by ten percentage points. Raising the volume or setting a level also unmutes the output.
The model receives the request when you share one app, require confirmation for every step or have no readable output level. Linux needs `pactl` from `pulseaudio-utils`.
After a model task, phrases like `turn it up` and `volume 3` can refer to that task. Use `volume to 3` to set the output directly.

On macOS and Linux, use `use my headphones`, `使用耳机`, `use the speakers` or `使用扬声器` to choose the sound output. openSkydive does this when one connected output identifies itself as headphones or as speakers, and reports it after the system names that output as the default. With none, or with two, the model receives the request. On Linux this needs `pactl` 16 or later. Windows documents no way for a program to change the default output, so the model receives the request there. Private mode, Background, sharing one app or confirming every step also leaves the request to the model.

On Windows and Linux, say `make the screen brighter`, `dim the screen`, `screen brightness to 40%`, `把屏幕调亮一点` or `屏幕亮度调到40` to change the built-in screen of a laptop. Name the screen: `increase the brightness` can mean a picture or a video, so the model receives it. Brighter and dimmer move ten percentage points or to the next level the screen has. The panel shows the level that the screen reports afterwards. The lowest level is 1%, because 0 can turn the light of the screen off. The model receives the request on macOS, on a computer without a built-in screen and with more than one. Private mode, Background, sharing one app or confirming every step also leaves the request to the model.

On GNOME, say `turn on do not disturb`, `turn off do not disturb`, `打开勿扰模式` or `关闭勿扰模式`. The command sets the same setting as the switch in GNOME's menu and reads it back. macOS and Windows document no way for an ordinary program to turn it on. On those systems and on other Linux desktops, the model receives the request.

Say `put the computer to sleep` or `让电脑进入睡眠`. openSkydive always asks first. After a yes it reports that the computer was asked to sleep, because the system can still wait for another program. The model receives the request when Linux wants a password for it or says that a program holds it back, and on a Windows computer that has only Modern Standby. Before systemd 257, Linux does not say so for a program that you started yourself, so the computer can sleep after your yes while that program runs. `go to sleep` and `休眠` also go to the model.

Say `turn wifi off`, `turn wifi on`, `关闭wifi`, `打开蓝牙` or `turn bluetooth off`. Turning one of them off always asks first: Cloud voice and the model stop working without another network connection, and a Bluetooth keyboard, mouse or headset disconnects. Turning one on asks nothing. The panel shows the state that the system reports afterwards. Windows switches both when it lets openSkydive control the radio. Linux needs NetworkManager for Wi-Fi and BlueZ for Bluetooth. macOS switches Wi-Fi for an administrator of the Mac and documents no way for Bluetooth. The model receives the request when the radio is missing, when there are two, when the system wants a password, and for questions such as `is the wifi on`.

After a model response, `what's the date?` can refer to that response. The model receives that question. After a local answer or model response, the model also receives `copy that`, `cut`, `paste`, `undo`, `redo` and `bookmark this page`. If openSkydive can undo its last typing step, `undo` reverses that step first.

`bookmark this page` runs in Chrome, Edge, Brave, Chromium and Firefox. In Safari it goes to the model, because Safari first asks where to put the bookmark. `refresh the page`, `go back`, `go forward` and the home page do not ask, as when you press the button yourself. A page that does not warn can lose what
you typed in a form.

On Linux, instant browser commands require X11 and a window title the driver can match. Scrolling goes to the model.
After you type a command, the bar requests focus for the last active window on this workspace. The window must still be visible and belong to the same process.
The model receives the request in Private mode or when openSkydive cannot identify the active window. Background mode asks before sending the keys.

Use `scroll left`, `scroll right`, `向左滚动` or `向右滚动` on a wide page. Each request turns the wheel sideways once: by one page on Windows, by a quarter of a page on macOS.

For a single scroll on Windows and macOS, openSkydive sends a wheel turn near the right edge of the browser. Your pointer stays in place. A panel at that edge may scroll on its own. For a vertical scroll, openSkydive tries the middle once if the page stays still. It skips that turn when it detects a focused number field. A wheel turn could change its value.
openSkydive compares pictures of the window on your computer to check for movement. A playing video can look like scrolling.

On macOS, `scroll to the top` and `scroll to the bottom` go to the model in Firefox and browsers built from it.

On Windows and macOS, use `keep scrolling`, `keep scrolling up`, `继续向下滚动` or `继续向上滚动`.
The wheel turns at the right edge for up to 30 seconds. It stops when the picture stays still.
During the task, say `faster`, `slower` or `stop` (`快点`, `慢点`, `停止`). You can also use Stop or press Esc twice.
A pause ends automatic scrolling. Start a new request to scroll again.

On Windows and macOS, `scroll to` with a text asks the browser to bring that text into view. It clicks nothing, types nothing and leaves the focus where it is.
Say all the words of one heading, link, button or paragraph, in quotes when they contain `and`, `&` between words, a comma, or a place such as `top` or `chapter 3`. The model receives the request when no element or several elements have exactly these words, when they are a link or button and other text on the page contains them, when openSkydive cannot read the whole window and when you ask for something else in the same sentence.
On Windows, openSkydive then checks that the text is in view. macOS does not report this, so openSkydive says that it asked the browser. A text inside a folded part of the page can stay hidden.

On Windows, `scroll to the top` and `scroll to the bottom` use Home and End when the page, a button, a link, a check box or a radio button has focus. In lists, sliders, text fields and a page that is one large editor, openSkydive leaves these commands to the model.
Home and End can move playback in a media player.

On a Mac keyboard without `[` and `]` keys, such as the German one, `go back` and `go forward`
go to the model.

A command also runs this way when you give it after a finished task, so you can say several in a row.

Before dispatching, openSkydive binds the exact target app and window to a live driver window reference and checks it again after any confirmation or pause: switching even to another window of the same browser, or encountering ambiguous windows, stops the step rather than sending the shortcut to the wrong window. If the browser or its window is not in the driver's list, or the driver says that it did not send the shortcut, the request goes to the model, on macOS too. Anything negated, questioned, compound (`next tab and reload`), typed or said while a task runs, partial speech (`early`), or aimed at a non-browser or unverified window falls back to the model.

On Windows, Chrome and Edge show a small window of their own after `bookmark this page`, and Edge also for `find on this page`. The next command brings the browser's window back to the front first; the bookmark stays. While such a window is in front, `select all`, `copy that`, `cut that`, `paste`, `undo` and `redo` go to the model, because they can mean its text field. While a dialog waits for an answer, such as `Leave site?`, every command goes to the model.

On Windows the shortcut goes through the real keyboard, because a browser in front does not take a shortcut that is sent to its window. It is pressed once, and only while that browser window is in front: if another window comes to the front just before it is sent, nothing is pressed and the request goes to the model. openSkydive allows exactly that shortcut for that one step, outside the step's code, so a step that a model writes cannot ask for it. In Private mode and with `OPENSKYDIVE_BACKGROUND_INPUT=1` these requests go to the model.

Windows keeps the keys of one shortcut together, so that a letter you type at the same moment stays a letter. This ends while another program watches the whole keyboard through a low-level hook, as some key remappers, game tools and input methods do. A letter typed within about a thousandth of a second of the shortcut can then join it: `x` becomes Ctrl+X. That holds for browsers and for every other program.

A Windows app such as Calculator does not take Enter, Esc, the arrow keys or shortcuts that are sent to its window either. When a step of the agent presses one there while the app is in front, it goes through the real keyboard in the same way: it is pressed once, after a last look that the app is still in front. For Enter, Esc and the arrow keys that holds in Private mode too, and it changes nothing about what is asked first. In Private mode a shortcut with Ctrl or Alt is not pressed on the real keyboard. Elsewhere one with Ctrl or Alt is asked about first in Safe mode, and in Normal mode only [a few are](#normal-and-safe-mode). Letters and digits are still sent to the window. In Background mode and with `OPENSKYDIVE_BACKGROUND_INPUT=1` every key is, so such an app still does nothing with Enter or Esc there.

Every instant command still passes through the same safety gate, Private mode, Dry run, Guide, confirmations and **Esc Esc**. In Guide it presses and scrolls nothing and tells you what to do yourself. Set `OPENSKYDIVE_INSTANT=0` to turn it off.
