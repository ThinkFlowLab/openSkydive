# Patches to the computer-use driver

`scripts/computer-use.ref` pins one computer-use commit for macOS, Windows and Linux. When it needs a change that
upstream does not have yet, the change lives here as a patch and is reported upstream as an issue.
[UPGRADING.md](UPGRADING.md) says, for each patch, whether the pinned commit still needs it and which test shows that,
and how to move to a newer commit.

Every setup and runtime build applies the `*.patch` files here in name order, with `git apply`, through
`scripts/computer_use_patches.py`: `setup-agent.sh` and `bundle-runtime.sh` (macOS, Linux), `setup-agent.ps1` and
`bundle-runtime.ps1` (Windows). A patch that does not apply stops the setup or build with its name and git's
reason. A checkout already patched is found so and left as it is. git apply needs neither sed nor bash, and reads
and writes files through git's own line-ending conversion, so a Windows checkout with CRLF line ends is patched
like any other.

A patch's edits are not the user's own: when the pinned commit changes, setup undoes them (and removes the files a
patch added) before it moves the checkout, then applies the patches again. It knows them by the tree it recorded
in the checkout (`refs/openskydive/patched`), so this holds after the patches here have changed too.

## The patches

Each patch's note says what it does in full. In short:

- `0002-click-and-read-without-waits.patch`: a click or read can skip the driver's fixed waits.
  On Windows a worker without global input also rejects requests to bring a window forward on read.
- `0003-end-what-a-call-leaves-running.patch`: what a `computer_use` call leaves running is ended when the call
  ends.
- `0004-start-the-helper-outside-the-worker.patch`: the MCP session starts the native helper, not the worker.
- `0005-pass-the-desktops-application-directories.patch`: the MCP server gets the host's `XDG_DATA_HOME`,
  `XDG_DATA_DIRS`, `XDG_CONFIG_HOME`, `XDG_CONFIG_DIRS` and `XDG_CURRENT_DESKTOP`. Without them, it could not
  list or launch Linux apps found only through them, such as Ubuntu's snap Firefox and Flatpak apps.
- `0006-use-pillow-13.patch`: the driver uses Pillow 13, for its security fixes, on Linux in the desktop driver's own
  copy too.
- `0007-list-installed-apps-by-their-localized-name.patch`: on macOS an app that is not running is listed and found
  by the name the user sees (计算器), not only by its English bundle name (Calculator), which stays an alias.
- `0008-prestart-a-clean-worker-after-reset.patch`: with `COMPUTER_USE_PRESTART_WORKER=1` (the bridge sets it on
  macOS and Linux), a reset starts the next clean worker and its native connection, so the next task's first call
  does not wait for them. Not with that value on Windows: that worker's native driver would start without the
  session's input guard (see 0015).
- `0009-check-an-element-before-acting-on-it-by-number.patch`: with `COMPUTER_USE_ELEMENT_BASELINE=1`, an action on an
  element by number is not sent when its role or name changed since the host's model last saw it. Off otherwise; the
  bridge turns it on where the driver has it and marks the calls whose reads count.
- `0010-name-running-linux-apps-as-the-desktop-does.patch` lets Linux users find a running app by its desktop entry
  or a common X11 class that adds a suffix to the displayed name or verified executable name. For example,
  windows of the brave executable can report Brave-browser. The MCP server uses the desktop locale to list translated names.
- `0011-find-a-closed-app-by-name.patch`: `computer.list_apps(closed=name)` also gives the closed app of exactly that
  name on Linux and Windows, for the bridge to open the app a spoken request names before the model's first call. On
  Windows a running app that is listed by its file (win32calc) then also has the name of its Start-menu entry.
  Installed apps with a longer name that holds that one come with it, so that the bridge does not open the wrong one.
- `0012-wait-for-a-linux-app-s-elements-after-opening-it.patch`: on Linux, opening an app and reading it in one call
  waits up to 1.5 s for the window's elements, which come a little after the window. That read was often empty.
- `0013-let-a-click-end-the-wait-on-the-windows-report-on-windows.patch`: `Element.click(settle="reported")`. On
  Windows the picture after that click is taken once the window has reported a change and is quiet, at most the 500 ms
  that every other picture waits. For a click whose picture nobody looks at.
- `0015-prestart-only-the-python-worker-on-windows.patch`: with `COMPUTER_USE_PRESTART_WORKER=worker` (the bridge sets
  it on Windows), a reset starts the next Python worker only. Its native driver starts within the next call, after
  that call's input guard. On Windows the value `1` does the same.
- `0016-read-many-unread-nodes-in-one-request.patch`: finding a control by name on a large page fills in the nodes it
  has not read with a few requests, not hundreds. The search still reads every node before it accepts one match.
- `0017-wait-in-a-read-until-text-appears.patch`: `app.read(until_text="…")` returns as soon as the app shows that text,
  so a model need not guess a sleep while a page loads. Only the read it returns is shown to the model. The search it
  just typed does not count as a result (unless `until_text` is all of it), though the window title, the tab, the
  address and the search box all show it.
  A number of four or more digits is found with or without the separators of its thousands (39483 and 39,483).
- `0020-say-why-the-keyboard-cannot-type-a-text-on-linux.patch`: on Linux, text that cannot be typed with the keyboard
  layout is refused with that reason and a pointer to `paste(text)`, not with "No confirmed route".
- `0021-find-and-place-the-controls-of-gtk4-windows.patch`: on Linux with X11, the controls of a GTK4 window are found
  wherever the window stands, not only in the top left corner. Pointer input is refused where GTK4 reports a
  wrong place or something hidden is in the way: in a popover, scrolled out of view, on a page that is not shown.
- `0023-compare-the-name-again-when-a-search-ends.patch`: when a control was renamed while it was
  looked up by name, the search runs again within its own `timeout_ms` and then fails with `stale_target`, instead of
  returning the renamed control to be clicked.
- `0025-open-a-folder-window-when-only-the-desktop-is-there-on-windows.patch`: on Windows `app.reopen()` for File
  Explorer opens one folder window at This PC when only the desktop and the taskbar are there. The lists
  say so and name the action that opens an item on the desktop. A read also names `app.reopen()` for a folder elsewhere.
- `0026-handle-repeated-records-once-on-windows.patch`: on Windows a read handles the records that almost every element
  repeats (absent fields, empty relations) once, not at every element. The reply is the same.
- `0027-click-an-element-without-the-picture-after-it-on-windows.patch`: `Element.click(observe="none")` leaves out the
  read after that click. openSkydive uses it for a plan's clicks on Windows, whose picture nobody looks at. It is written
  on top of patch 0013, whose own option openSkydive does not use.
- `0030-ask-for-a-linux-window-in-one-go.patch`: on Linux a read asks for the facts of many controls at once instead
  of waiting for each reply. The content is the same; the patch says what was measured.
- `0032-wait-for-the-answer-to-an-action-by-number.patch`: on Linux, an action on an element by number ends when the
  application has reported a change and is quiet, or after 350 ms. A GTK 4 button acts 250 ms after it was told to, and
  the result showed the window as it was before the click.
- `0033-type-text-through-the-queue-of-a-window-without-a-text-field-on-windows.patch`: on Windows text typed into a
  window without a text field, such as a calculator, goes through the window's message queue, where the window looks
  for it, and the receipt says when no text of the window changed.
- `0034-leave-out-the-read-after-a-click-nobody-judges-on-linux.patch`: on Linux a click with `settle="reported"` (0013)
  that was sent as the control's own action is answered without reading the whole window after it, when the application
  has reported a change while 0032 waited for one. With no change reported the window is read as before. 0044 makes that
  wait tell what it heard; without it the window is always read. run_plan gives the option for a click that has no check
  and is followed by a click on another numbered element, which it reads again itself.
- `0035-ask-about-the-mouse-only-when-it-is-needed-on-linux.patch`: on Linux a click on an element whose own action is
  ready no longer asks the application where the mouse would have to click; that was never used.
- `0037-write-repeated-read-records-once-on-linux.patch`: on Linux a reply holds each repeated read record once. What a
  caller gets is the same; the reply for a web page is half as long.
- `0038-open-list-items-that-can-only-be-opened-on-windows.patch`: on Windows an ordinary click on a list item that can
  only be opened (a row in Settings) opens it. Such a window ignores mouse button messages, and the receipt says so.
- `0039-double-click-in-a-list-view-behind-another-window-on-windows.patch`: on Windows a click or double click in a
  native list view, such as a desktop icon, no longer waits for itself while another window is in front.
- `0040-say-what-opening-or-selecting-an-item-did-on-windows.patch`: on Windows a click that was sent as a selection of
  a list item says so and how to open it, a refused short action name comes with the full names, and, only where the host sets
  `COMPUTER_USE_REPORT_OPENED_APPS=1`, an action that can open something names the other applications that newly show
  a window.
- `0041-keep-pasted-text-until-the-control-has-it-on-linux.patch`: on Linux, pasted text stays on the clipboard
  until the target control reports inserted text, for 1 s at most, so Chrome no longer pastes nothing.
- `0042-read-a-windows-tree-with-fewer-questions-on-windows.patch`: on Windows a read no longer parses and writes
  again a tree that it only passes on, asks for pattern properties only where the pattern is, takes window
  handles together with the elements, and throws no exception for a field that an element does not have.
- `0044-do-not-take-a-clock-for-the-answer-to-an-action-on-linux.patch`: on Linux the wait of 0032 is not over before a
  GTK 4 or Qt button can have acted, and what changes by itself (a clock, a progress bar) does not end it. 0034 needs it.
- `0045-keep-a-click-in-the-window-in-front-from-becoming-a-drag-on-windows.patch`: on Windows a left click in the window
  in front is pressed and released in one step. A file list could take the pause between the two for a drag, and a double
  click then waited until the time limit. If it still becomes a drag, the click is reported as not confirmed.
- `0046-show-the-folder-window-or-the-desktop-at-once-on-windows.patch`: on Windows a read of File Explorer shows the
  controls of its only open window, or of the desktop when there is none, instead of a list of windows. The desktop
  and the taskbar no longer count as windows that could be meant.
- `0047-paste-into-a-terminal-on-linux.patch`: on Linux, pasting into a terminal works (Ctrl+Shift+V instead of Ctrl+V).
  Control characters are refused there, and so are several lines unless the host passes on that the person agreed to
  exactly that text.
- `0048-select-the-old-text-of-an-address-bar-before-replacing-it-on-windows.patch`: on Windows, replacing the text of an
  editor that shares its window with other controls, such as Chrome's address bar, selects the old text through the
  editor and checks it. If the old text is known to be unselected, nothing is typed and the action fails.
- `0049-list-the-shells-own-windows-without-ui-automation-on-windows.patch`: on Windows, listing the apps finds the windows
  that EnumWindows leaves out (Start menu, notifications) with FindWindowEx, not with UI Automation's window list, which
  took more than a second on some computers, at every listing.
- `0050-tell-a-closed-store-app-that-windows-keeps-suspended.patch`: on Windows, 0011's `closed=name` also finds a Store
  app that Windows keeps suspended after it was closed (Calculator), unless it has a window on any virtual desktop.
- `0051-open-a-desktop-icon-that-another-window-covers-on-windows.patch`: on Windows a desktop icon opens while a window
  covers it. Its `Invoke.Invoke` selects that icon only and posts Enter instead of using Windows' own Invoke, which fails
  when the icon is covered. A left click or double click in a native list view puts DOWN and UP into its queue together,
  because the list waits for UP before it answers DOWN.
- `0052-take-window-pictures-from-the-compositor-on-windows.patch`: on Windows 10 a picture of a window no longer fails in the
  compositor first because of the window's invisible borders. It shows the visible window only, and points on it map to the
  pixels they show. A window that changes size is still refused. The desktop goes straight to PrintWindow.
- `0055-take-the-place-of-an-app-click-first.patch`: `app.click(p)` and `app.click(p, ClickOption(count=2))` work. The first
  argument was the option, so a place written there was a Python error.
- `0056-read-the-names-of-installed-apps-in-one-pass-on-windows.patch`: on Windows, `list_apps(closed=...)` reads the names of
  the installed applications in one pass over Windows' list. Nothing is kept between lookups.
- `0057-forget-between-calls-without-ending-the-worker.patch`: a host can have the worker drop the names its code left, and the
  record of what the model was shown, and keep the process and its numbers. openSkydive does so at the end of a task that
  ended as usual, and resets after a stop, a pause or a failure.
- `0058-build-without-downloading-the-unicode-tables.patch`: the build takes the Unicode tables and three license texts from
  the driver's own files, checked by their SHA-256, and not from two servers that sometimes answered 503.
- `0059-open-a-closed-app-again-by-its-name-on-windows.patch`: on Windows an app that was closed opens again by its name. The
  driver reports ended applications at each listing, as on macOS, and a read of an app without a window says whether it is
  hidden, just starting or closed. `app.reopen()` is named only when it can work.
- `0060-give-long-changes-as-the-window.patch`: changes that would be longer than the whole window are given as the whole
  window.
- `0060-read-what-changed-after-an-action.patch`: the tool's text and its example read what changed after an action, and not
  the whole window every time.
- `0061-read-a-list-of-icons-without-the-fallback.patch`: a list of plain items set out in rows and columns, such as the
  Windows desktop, is read as a list. Its layout was refused and the raw facts printed, more than a reply may hold.
- `0062-say-when-a-key-changed-nothing-in-a-uwp-window.patch`: a UWP window accepts the messages of a key it does nothing with,
  such as Enter in the Windows Calculator. The driver compares the window before and after the key and says when nothing
  changed, or that it cannot tell. The key is sent once, and what is read is not logged.
- `0063-let-a-host-allow-one-shortcut-on-the-real-keyboard-on-windows.patch`: on Windows a browser in front takes the driver's
  messages for ctrl+tab as a plain Tab. A host can name one chord with a call, as request metadata: the first press of it in
  that call goes through the real keyboard, only while that window is in front; otherwise nothing is sent. Code cannot ask for
  it. openSkydive names it for its instant commands only.
- `0065-press-a-shortcut-in-the-app-in-front-on-windows.patch`: a shortcut such as Ctrl+S reaches a Windows app that is in
  front, such as Notepad. The key is posted to that window only, and the driver marks its modifier as held in that window's
  own input queue, as it already did for an app behind another.
- `0066-refuse-a-shortcut-that-would-arrive-as-its-plain-key-on-windows.patch`: on Windows the driver cannot mark Ctrl in a
  window's queue while a key is held, a menu is open or another window of the same program is in front. A window would then
  take ctrl+tab as a plain Tab. The driver refuses such a shortcut before anything is sent, and its own Ctrl+A and Ctrl+V too.
- `0067-send-a-browser-window-no-keys-that-another-takes-on-windows.patch`: on Windows Chrome and Edge drop keys for a window
  of theirs while another one is in front, and Firefox gives them to its window that was used last. Keys, text and pastes for
  such a window are refused before anything is sent.
- `0068-keep-the-text-of-a-paste-out-of-the-clipboard-history-on-windows.patch`: on Windows the driver's own text is on the
  clipboard for the moment of a paste. It is marked, so that Windows keeps it out of the clipboard history and of the person's
  other devices.
- `0069-press-keys-in-a-windows-app-in-front-on-windows.patch`: a Windows app such as Calculator does nothing with the messages
  of Enter, Escape and other keys that write no character. While such an app is in front, the driver presses them on the real
  keyboard, and looks just before that the app is still in front; otherwise nothing is sent. It does so only in a call for which
  its host allows it, which Background mode never does.
- `0070-find-an-app-at-once-on-windows.patch`: on Windows the names of the installed apps are read once when the driver starts
  and kept for 60 seconds, so opening an app by its name no longer reads them up to three times. A match is checked with the
  system first.
- `0071-check-shortcuts-before-dispatch.patch`: the host lists unapproved shortcuts for each call. The driver
  checks each shortcut before dispatch, including keys that the model code computes at runtime.
- `0072-open-a-folder-or-settings-page-by-a-fixed-name-on-windows.patch`: `computer.app("place:downloads")` opens a folder
  or a Settings page from a fixed list and asks Windows to bring its window forward; a caller cannot give a path or an
  address. Whatever is opened, its window is enough: the driver no longer waits for a call to Windows that can hang for
  many seconds. The read that opens a window waits for its elements, as 0012 does on Linux, and a window closed earlier
  no longer empties that read. It reads that window once, no longer twice, but looks again while
  only the window's frame is there. A caller can say how long a read may take, and gets what was read by then.
- `0073-wait-for-a-paste-from-an-empty-clipboard-on-windows.patch` gives a browser time to read a Windows
  paste when the clipboard started empty. A newer copy ends the wait.
- `0074-find-an-app-by-its-name-in-another-language-on-windows.patch`: a Chinese Windows shows Calculator under its Chinese
  name only. An app is also found by the name that its own files give it in another language. The driver has no list of names.
- `0075-bring-a-window-forward-without-a-key-on-windows.patch`: brings a window to the front without a key event, which
  a host took for the person's own and paused. When Windows refuses, a short process of the driver makes
  the call. The fallback that pressed Escape on a hidden window in front is gone.
- `0076-make-each-repeated-record-of-a-read-once-on-windows.patch`: on Windows a read makes a record that many elements
  share (a missing pattern, an empty relation, the list of fields) once, with its JSON, and uses it at every place. The
  reply and the point where a long read stops stay the same.
- `0077-identify-an-unread-window-parent-on-linux.patch` reports when the parent of the requested node
  is the only unread object. The desktop helper requests this detail with `COMPUTER_USE_UNREAD_PARENT=1`.
  Model requests and reads with missing descendants retain the general warning.
- `0078-do-not-bring-back-the-old-clipboard-after-an-untaken-paste-on-linux.patch`: on Linux, when a program did not take
  a pasted text in time, what was copied before does not return to the clipboard, where the program could paste it late.
- `0079-apply-a-number-typed-into-a-number-field.patch`: on Linux a plain number that replaces the text of a number field
  by element number becomes its value, or the answer says that it did not.
- `0080-choose-a-list-item-by-its-number.patch`: on Linux a click by number on an item of a list of a web page in a
  Chromium program chooses it by its own action.
- `0081-close-the-shell-overview-before-input-to-a-program.patch`: on Linux input to a window of a program closes the
  overview of GNOME Shell first, if it is open.
- `0082-keep-the-number-of-a-spreadsheet-cell.patch`: on Linux a LibreOffice Calc cell keeps its element number from one
  read to the next and after a pause, so it can still be clicked, and unchanged cells are not sent again.
- `0083-click-spreadsheet-cells-and-past-tooltips.patch`: on Linux a LibreOffice Calc cell can be clicked by number, and
  so can a target that a tooltip covers. Needs 0021.
- `0084-leave-closed-menus-out-of-a-window-read.patch`: on Linux a window read lists a closed menu without its items, and
  at most 32 cells of a spreadsheet: the first selected ones, then the first on screen. In LibreOffice Calc this
  halves the text.
- `0085-act-on-controls-under-a-windows-second-root.patch`: on Linux LibreOffice's toolbar buttons can be clicked by
  number.
- `0086-aim-again-when-a-control-moves-before-the-click.patch`: on Linux a click by number reaches a control whose bounds
  the program corrects only when the pointer moves in its window, as LibreOffice Calc does after its start.
- `0087-bind-a-windows-shortcut-to-its-approved-window.patch`: a host can authorize one shortcut for one foreground
  window. A different process ID or window handle stops the press.
- `0088-refuse-unsafe-windows-shortcuts.patch`: Windows refuses shortcuts that would post a key with temporary
  modifiers. Ctrl and Alt shortcuts require a separate permission to use the keyboard. It also
  keeps the driver from opening an app's closed menus to run the command of a shortcut that nobody was asked about, and from taking that command from an open one, and
  refuses a key for an app when Windows does not report the focus. Needs 0087.
- `0089-leave-empty-store-app-frames-out-of-the-windows.patch`: on Windows a Store app such as Calculator can show an empty
  frame before its real window. That frame is no window of the app when the app also has another one, and opening an app
  waits up to a second for the content.
- `0090-close-a-window-after-its-menu-or-a-title-bar-click.patch`: on Windows a window in the background closes also
  after its menu was opened, and a click on its close, minimize, maximize or help button does what the button does.
- `0091-type-each-character-with-a-key-press-on-windows.patch`: on Windows, each character sent straight to a window
  comes with a key press. Chromium dropped all characters that followed a key it had handled itself. Text that goes
  through a window's message queue is sent as before.
- `0092-say-whether-the-field-took-the-text-on-windows.patch`: on Windows, the receipt for typed text says when the field
  did not change, or that this cannot be told. Only the length and the selection are compared. Nothing is typed again.
  Needs 0091.
- `0093-focus-the-named-field-before-typing-on-windows.patch`: on Windows, text and keys for a named text field reach
  it without a click first. When the field has no focus and its window is in front, the driver gives it the focus,
  checks that the focus is there, and checks again before every character. Otherwise nothing is typed. A password field
  gets no focus. A field that takes its whole text at once is replaced without it. Needs 0092.
- `0094-send-an-approved-shortcut-to-ordinary-programs-in-front-on-windows.patch`: a shortcut that the host approved for one
  window also reaches Notepad and other ordinary desktop programs. Before, only a browser or a Windows app got it. Consoles,
  remote desktops, virtual machines, Windows prompts and windows that cannot be identified get none. Needs 0087.
- `0095-ask-before-a-published-command-in-front-on-windows.patch`: without an approval, a shortcut with Ctrl, Alt or Win does not
  run the button or menu item behind it in the window in front. Windows at the back keep it. Needs 0094.
- `0096-report-closed-apps-on-linux.patch`: on Linux the driver reports which apps have closed, as on macOS and Windows. The
  name of an app that was closed and started again then means the new one. Before, each read by that name failed.
- `0097-open-and-read-menus-and-close-a-window-on-linux.patch`: `open_menu`, `read(menu_path=...)` and `close_window`
  work on Linux, the last one on X11 only.
- `0098-read-a-window-in-one-visit-on-windows.patch`: on Windows, reading a window asks its application once for all of its
  elements. An application that does not answer so in 800 ms, or in half of the time the read has, is read as before. A
  click or a key still asks the application again before it is sent.
- `0100-start-the-picture-helper-ahead-on-windows.patch`: on Windows the helper that takes pictures starts with the driver.
  It captures nothing until it is asked.
- `0101-keep-the-driver-at-full-speed-on-windows.patch`: on Windows 11 the driver asks Windows not to slow it down. After
  the first typed text its reads took about half as long again.
- `0102-keep-the-line-breaks-of-typed-text-on-windows.patch`: on Windows typed text keeps its line breaks in Notepad and other
  rich text editors. A break is inserted as text there, not as an Enter key, and never into a read-only editor.
- `0103-say-whether-a-password-field-took-every-character-on-windows.patch`: on Windows, the receipt for text typed into
  a password field says whether the field took every character, or that it cannot be told. The driver counts the
  signs that the field shows and reads no password; the number is in no receipt. Needs 0092 and 0093.
- `0104-refuse-keys-that-an-open-menu-would-take.patch`: on Linux keys sent by element number are refused while a menu of
  the program is open. Such a key could run the selected item of the menu.
- `0105-click-in-open-menus-and-lists-on-linux.patch`: on Linux an open menu or list is part of its window, also when it
  opens again, and its items can be clicked by point. Items of GTK 3 popup windows can also be clicked by number.
  Needs 0021 and 0085.
- `0106-go-on-typing-in-the-editor-that-opens.patch`: on Linux text typed into a sheet goes on in the cell editor that
  its first character opens, and text, a key or a paste for a paragraph of Writer without the caret leaves the text of
  the others alone. Needs `0079-apply-a-number-typed-into-a-number-field.patch` and
  `0104-refuse-keys-that-an-open-menu-would-take.patch`.
- `0107-type-into-the-fields-of-gecko.patch`: on Linux text for a field of Firefox or Thunderbird before version 161 is
  typed with the keyboard, because these versions accept a direct edit and drop it.
- `0108-paste-without-a-clipboard-manager-and-keep-what-was-copied-on-linux.patch`: on Linux without a clipboard manager,
  such as Ubuntu with GNOME, a paste is no longer refused when something was copied; a small process keeps it.
- `0109-wait-for-the-window-of-a-started-program.patch`: on Linux the first read of a started program waits for its
  window, not its start-up picture.
- `0110-wait-for-the-window-of-another-process.patch`: the same for LibreOffice and Terminal, whose window belongs to
  another process.
- `0111-give-a-new-program-longer-for-its-first-answer.patch`: on Linux a program that answers slowly while it starts
  no longer blocks the others.
- `0112-open-every-installed-application.patch`: on Linux programs that start through D-Bus (Files, Text Editor) open,
  and started programs begin in the home folder.
- `0113-keep-the-name-of-a-program-that-hangs.patch`: on Linux other programs open by name while one that answered
  earlier hangs.
- `0114-refuse-a-closed-program-by-its-number-too.patch`: on Linux the number of a closed program is refused, like its
  name, until the programs are listed again.
- `0115-read-the-window-of-the-program-that-was-named.patch`: on Linux Writer and Calc each read their own window by
  name, and typing by a name is refused while the other was read last.
- `0116-keep-a-page-of-the-wheel-within-the-window-on-linux.patch`: on Linux a page of scrolling fits into
  the window, so that fewer lines are passed over unseen.
- `0117-type-into-a-word-document-through-its-queue-on-windows.patch`: on Windows text typed into a Word document goes
  through the window's message queue. The driver checks each span of up to 64 UTF-16 units before the caret and
  stops on incomplete or unreadable text. A line break is the Enter key, also in a list. A paste into the document
  is refused and names type_text. Needs 0033, 0091, 0092 and 0102.
- `0118-fail-a-call-whose-shortcut-was-not-sent.patch`: a refused or uncertain shortcut fails the call, also when its code
  caught the error and whatever it did afterwards. The error names what was sent and what was not. On Windows a shortcut that
  Word would answer and drop is refused. Needs 0009, 0071, 0088 and 0117.
- `0119-read-a-chromium-window-with-a-label-on-linux.patch`: on Linux a guest or incognito window of Chromium, and one
  that shares a tab or plays sound, can be read.
- `0120-open-a-browser-tab-by-its-number.patch`: on Linux a click by number opens a tab of Chrome.
- `0121-choose-an-item-of-a-context-menu-on-windows.patch`: on Windows an item of a classic context menu can be chosen,
  by its number and by a point, also in a submenu. The driver goes by the running menu loop, since such a menu names no
  owner window, and refuses when it cannot tell whose menu it is. Needs 0090.
- `0123-right-click-a-row-of-a-list-on-its-name-on-windows.patch`: on Windows one right click on a row of a list goes to the
  text of the name in it, not to the middle of the row, which a list can count as its empty area. Where the name is not
  known, not in view or a box of its own, the click is as before.
- `0125-open-the-menu-of-a-classic-list-on-windows.patch`: on Windows a right click in a classic list control puts press
  and release into its queue together, as 0051 does for the left button. Before, the list opened no menu while the real
  mouse was over it, and otherwise the click was reported as not acknowledged. Needs 0051.
- `0126-choose-in-a-windows-forms-window.patch`: in a Windows Forms window of today's .NET a radio button and a row of a
  dropdown can be chosen, the choice stays when the list closes, and an open dropdown shows its rows, not the desktop. It
  applies to every dropdown that is a Windows control of its own. The choice is accepted with Enter, sent to that dropdown
  alone: a program that does something more on Enter there does it.
- `0127-type-into-the-parts-of-a-web-date-on-windows.patch`: on Windows the month, day and year of a date field on a web
  page take text by element. Needs 0093 and 0126.
- `0128-select-all-in-a-multi-line-text-box-on-windows.patch`: on Windows Ctrl+A selects everything in a text box with several
  lines while its window is behind, so that new text replaces the old.
- `0129-report-typing-that-stopped-before-its-first-character-on-windows.patch`: typing that a program cut off by moving the
  focus on the first key is reported as such, and the session goes on. Needs 0091.

## Adding a patch

1. In a checkout of the pinned commit, make the change and test it on every system it touches.
2. `git diff > scripts/computer-use-patches/NNNN-short-name.patch` (the next number; LF line ends). For a new
   file, `git add -N` it first.
3. Above the first `diff --git` line, write the note (git apply skips it), in English and so that it can serve as
   the upstream issue's description: what happens, numbers measured, that the default does not change:

   ```
   What: what it fixes or adds, and for whom.
   Default behaviour changed: no (or what changes, and why that is safe).
   Systems: which systems use the files it changes; it is applied on all three.
   Driver commit: <the full commit in scripts/computer-use.ref>
   Upstream: the link of the issue that reports it (TODO until there is one).
   Remove when: the pinned commit has it upstream (or what else makes it unneeded).
   ```

4. Raise `SETUP_VERSION` in `scripts/start.sh`, so that development setups apply it. Each one then runs
   `scripts/setup-agent.sh` again, which also rebuilds the native helper: say so in the pull request, since on macOS
   the rebuilt helper may need Accessibility and Screen Recording granted again.
5. Add its row to the table in [UPGRADING.md](UPGRADING.md).
6. `python3 -m unittest discover -s scripts/tests -p 'test_computer_use_*.py'`. CI's `driver-patches` job fetches
   the pinned commit, checks that every patch applies to it, and runs the tests that the patches add or change.

Patches should not change the same lines as each other: each is checked on its own on a checkout that has edits of
its own.
