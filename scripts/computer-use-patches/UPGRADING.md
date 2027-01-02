# Moving to a newer driver commit

This file says, for every patch in this folder, whether the pinned computer-use commit still needs it, and how to move the
pin to a newer commit of the `develop` branch. The [README](README.md) says what each patch does.

`.github/workflows/driver-develop.yml` tries the patches on the newest `develop` every Monday and keeps one issue open
about it: new commits, patches that upstream now has, and patches that conflict. It never moves the pin.

## When to upgrade

Right after a release, so that the new driver has the longest time on `main` before users get it. Follow `develop`, not
`experimental`: on 2026-12-28 `experimental` conflicted with the patches in 121 places.

## Steps

1. Run `release-check` on `main` for all systems with the old driver. Without that baseline a failure cannot be put down
   to the driver.
2. In a scratch checkout of the driver, commit each patch in name order on the old pin, then
   `git rebase --onto <new commit> <old pin>`. Resolve each conflict by reading what upstream changed.
3. Find the patches that are no longer needed. For each one, check out the commit before it, take only its test files
   from the commit after it, and run them with the driver's Rust reader built:
   `git checkout <patch commit>^ && git checkout <patch commit> -- <its test files> && python -m pytest -o addopts= -o asyncio_mode=auto <them>`.
   - They fail: the patch is still needed.
   - They pass: upstream may have fixed it. Read the upstream change, then delete the patch or write a test that shows the
     need.
   - They fail to import or to compile: upstream has not added the same code. That does not prove that the problem is
     still there, so read the upstream change too.
   - Tests in C# need a Windows machine.
4. Write each patch out again below its note: `git diff <patch commit>^ <patch commit>`. Keep the text of a patch that still
   applies. Set the `Driver commit:` line to the new commit. Then apply all patches in name order to a clean checkout and
   compare the tree with the rebased branch.
5. Change `ref` in `scripts/computer-use.ref` and raise `SETUP_VERSION` in `scripts/start.sh`.
6. Update the table below, and the commit above it.
7. Read what upstream added for keys, clicks and menus, and check that nothing acts without the bridge's question. On
   2026-12-28 `develop` had two routes that ran a shortcut's command from a closed or an open menu, and it accepted
   a key for an app with one window when Windows reported no focus. Patch 0088 switches all three off.
8. Check what openSkydive reads from the driver's output: the bridge parses read results and captions as text
   (`point_check.parse`, `window_frames`, `app_selector`, `tree_lines`, `controls`, `live_brain.slim`). Read one page with the
   old and the new driver and compare the two texts. On 2026-12-28 the Linux driver had begun to write action names in quotes,
   and a link was no longer opened by its own action. The tests passed, because their examples still had the old text.
9. Replay the [desktop demos](../../qa/demo/README.md). They compare the model's input word for word, so a new tool
   description stops them. First replay them on `main` in the same environment, then compare the first request that
   differs, then record all five again. Replay each new recording eight times: on 2026-12-28 a reply that searched the
   window for "84" also matched the application's random ID in 2 of 8 replays.
10. The pull request runs `driver-patches`, `bridge-jiuwen`, `demo-replay`, `background-mode` and `slow-click`.
   Also start `instant-browser` and `Build installers` by hand on the branch, for all three systems.
11. Compare the release check's task runs step by step with the old driver, and not only how many were right. On 2026-12-28
    all calculator runs were right, but on Linux the first read failed in each task after the first, and the model spent more
    steps to recover (patch 0096). A system that gets a patch for the first time needs this most: 0057 was new there.
12. After the merge and before a tag, run `release-check` on `main` for all systems and compare it with step 1. If it is
    worse, revert the pull request.

## Is each patch still needed?

Checked at `0f3daaae03bba12aac3d78c89679f51e3bdda9b2` (`develop`, 2026-12-28). Systems: where the change has an effect; every patch is applied on all three.
Issue: the upstream issue that reports the problem.

| Patch | Systems | Test that shows it | Verdict | Issue |
| --- | --- | --- | --- | --- |
| `0002-click-and-read-without-waits` | all | `test_capture_settle_scope.py` | Keep: its tests need code that develop does not have | TODO |
| `0003-end-what-a-call-leaves-running` | all | `test_mcp_worker_failures.py` | Keep: its tests need code that develop does not have | TODO |
| `0004-start-the-helper-outside-the-worker` | all | `test_helper_broker.py` | Keep: its tests need code that develop does not have | TODO |
| `0005-pass-the-desktops-application-directories` | all | `test_connection_desktop_env.py` | Keep: its tests fail without it | TODO |
| `0006-use-pillow-13` | all | `pyproject.toml` (no test) | Keep: develop still allows Pillow 12 only, and pins 11.3 on Linux | TODO |
| `0007-list-installed-apps-by-their-localized-name` | macOS | `ApplicationCatalogLocalizedNameTests.swift` | Keep: develop did not change these Swift files; the test was not run without the patch | TODO |
| `0008-prestart-a-clean-worker-after-reset` | all | `test_worker_prepare_native.py` | Keep: its tests fail without it | TODO |
| `0009-check-an-element-before-acting-on-it-by-number` | all | `test_element_baseline.py` | Keep: its tests need code that develop does not have | TODO |
| `0010-name-running-linux-apps-as-the-desktop-does` | Linux | `test_linux_running_app_names.py` | Keep: its tests fail without it | TODO |
| `0011-find-a-closed-app-by-name` | all | `test_closed_apps_by_name.py` | Keep: its tests need code that develop does not have | TODO |
| `0012-wait-for-a-linux-app-s-elements-after-opening-it` | Linux | `test_linux_startup_elements.py` | Keep: its tests fail without it | TODO |
| `0013-let-a-click-end-the-wait-on-the-windows-report-on-windows` | Windows | `test_element_click_settle.py` | Keep: its tests need code that develop does not have | TODO |
| `0015-prestart-only-the-python-worker-on-windows` | Windows | `test_prestart_python_worker.py` | Keep: its tests fail without it | TODO |
| `0016-read-many-unread-nodes-in-one-request` | all | `test_fill_reads_in_batches.py` | Keep: its tests fail without it | TODO |
| `0017-wait-in-a-read-until-text-appears` | all | `test_read_until_text.py` | Keep: its tests need code that develop does not have | TODO |
| `0020-say-why-the-keyboard-cannot-type-a-text-on-linux` | Linux | `test_linux_unmapped_text_reason.py` | Keep: its tests fail without it | TODO |
| `0021-find-and-place-the-controls-of-gtk4-windows` | Linux | `test_linux_click_hit_geometry.py` | Keep: its tests fail without it | https://github.com/openJiuwen-ai/computer-use/issues/179 |
| `0023-compare-the-name-again-when-a-search-ends` | all | `test_main_read_transport_compat.py` | Keep: 28 more tests fail without it | TODO |
| `0025-open-a-folder-window-when-only-the-desktop-is-there-on-windows` | Windows | `test_compat_window_catalogue.py` | Keep: its tests fail without it | TODO |
| `0026-handle-repeated-records-once-on-windows` | Windows | none (a speed change with the same output) | Unsure: develop did not change this file; measure again whether the time it saves still matters | TODO |
| `0027-click-an-element-without-the-picture-after-it-on-windows` | Windows | `test_element_click_observe.py` | Keep: its tests fail without it | TODO |
| `0030-ask-for-a-linux-window-in-one-go` | Linux | `test_linux_read_ahead.py` | Keep: its tests fail without it | TODO |
| `0032-wait-for-the-answer-to-an-action-by-number` | Linux | `test_linux_click_continuation.py` | Keep: its tests fail without it | TODO |
| `0033-type-text-through-the-queue-of-a-window-without-a-text-field-on-windows` | Windows | `WindowKeyboardTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0034-leave-out-the-read-after-a-click-nobody-judges-on-linux` | Linux | `test_linux_click_continuation.py` | Keep: its tests fail without it | TODO |
| `0035-ask-about-the-mouse-only-when-it-is-needed-on-linux` | Linux | `test_linux_click_leaves_out_pointer.py` | Keep: its tests fail without it | TODO |
| `0037-write-repeated-read-records-once-on-linux` | Linux | `test_linux_read_records.py` | Keep: its tests fail without it | TODO |
| `0038-open-list-items-that-can-only-be-opened-on-windows` | Windows | `DirectedInputTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0039-double-click-in-a-list-view-behind-another-window-on-windows` | Windows | `IntentTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0040-say-what-opening-or-selecting-an-item-did-on-windows` | Windows | `test_windows_open_receipts.py` | Keep: its tests fail without it | TODO |
| `0041-keep-pasted-text-until-the-control-has-it-on-linux` | Linux | `test_linux_paste_keeps_newer_copy.py` | Keep: its tests fail without it | TODO |
| `0042-read-a-windows-tree-with-fewer-questions-on-windows` | Windows | `test_main_read_transport_compat.py` (does not show the need) | Unsure: a speed change; its test passes without it | TODO |
| `0044-do-not-take-a-clock-for-the-answer-to-an-action-on-linux` | Linux | `test_linux_action_reaction.py` | Keep: its tests fail without it | TODO |
| `0045-keep-a-click-in-the-window-in-front-from-becoming-a-drag-on-windows` | Windows | `DirectedInputTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0046-show-the-folder-window-or-the-desktop-at-once-on-windows` | Windows | `test_compat_d34_read_contracts.py` | Keep: its tests fail without it | TODO |
| `0047-paste-into-a-terminal-on-linux` | Linux | `test_linux_paste_into_a_terminal.py` | Keep: its tests need code that develop does not have | TODO |
| `0048-select-the-old-text-of-an-address-bar-before-replacing-it-on-windows` | Windows | `WindowKeyboardTests.cs` | Keep: its tests fail without it | TODO |
| `0049-list-the-shells-own-windows-without-ui-automation-on-windows` | Windows | `WindowWalkTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0050-tell-a-closed-store-app-that-windows-keeps-suspended` | Windows | `test_closed_apps_by_name.py` | Keep: its tests need code that develop does not have. Goes together with 0011 | TODO |
| `0051-open-a-desktop-icon-that-another-window-covers-on-windows` | Windows | `DirectedInputTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0052-take-window-pictures-from-the-compositor-on-windows` | Windows | `CaptureSourceTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0055-take-the-place-of-an-app-click-first` | all | `test_background_interface_parity.py` | Keep: 10 more tests fail without it | TODO |
| `0056-read-the-names-of-installed-apps-in-one-pass-on-windows` | Windows | `LaunchNameTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0057-forget-between-calls-without-ending-the-worker` | all | `test_forget_between_calls.py` | Keep: its tests need code that develop does not have | TODO |
| `0058-build-without-downloading-the-unicode-tables` | all | `test_read_engine_unicode.py` | Keep: its tests fail without it | TODO |
| `0059-open-a-closed-app-again-by-its-name-on-windows` | Windows | `test_windows_closed_apps.py` | Keep: its tests fail without it | TODO |
| `0060-give-long-changes-as-the-window` | all | `test_text_after_an_action.py` | Keep: its tests fail without it | TODO |
| `0060-read-what-changed-after-an-action` | all | `test_instructions.py` | Keep: its tests fail without it | TODO |
| `0061-read-a-list-of-icons-without-the-fallback` | all | `patterns/tests.rs` in the Rust reader | Keep: develop did not change the reader; the test was not run without the patch | TODO |
| `0062-say-when-a-key-changed-nothing-in-a-uwp-window` | Windows | `WindowKeyboardTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0063-let-a-host-allow-one-shortcut-on-the-real-keyboard-on-windows` | Windows | `test_real_keys.py` | Keep: its tests need code that develop does not have | TODO |
| `0065-press-a-shortcut-in-the-app-in-front-on-windows` | Windows | `qa/live/browser_keys.py` (pastes) | Keep: since 0088 only the driver's own Ctrl+V needs it; look at this one first at the next upgrade | TODO |
| `0066-refuse-a-shortcut-that-would-arrive-as-its-plain-key-on-windows` | Windows | `WindowKeyboardTests.cs` | Keep: develop now runs some shortcuts through the app's menu, but still sends the others without checking | TODO |
| `0067-send-a-browser-window-no-keys-that-another-takes-on-windows` | Windows | `IntentTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0068-keep-the-text-of-a-paste-out-of-the-clipboard-history-on-windows` | Windows | `qa/live/browser_keys.py` | Keep: develop does not mark its temporary clipboard text | TODO |
| `0069-press-keys-in-a-windows-app-in-front-on-windows` | Windows | `test_real_keys.py` | Keep: develop sends such a window only messages, which it ignores | TODO |
| `0070-find-an-app-at-once-on-windows` | Windows | `LaunchNameTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0071-check-shortcuts-before-dispatch` | all | `test_ask_first.py` | Keep: its tests need code that develop does not have | TODO |
| `0072-open-a-folder-or-settings-page-by-a-fixed-name-on-windows` | Windows | `test_opening_reads_a_window_once.py` | Keep: its tests need code that develop does not have | TODO |
| `0073-wait-for-a-paste-from-an-empty-clipboard-on-windows` | Windows | `qa/live/browser_keys.py` | Keep: develop did not change the wait for a paste | TODO |
| `0074-find-an-app-by-its-name-in-another-language-on-windows` | Windows | `LaunchNameTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0075-bring-a-window-forward-without-a-key-on-windows` | Windows | `ForegroundActivationTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0076-make-each-repeated-record-of-a-read-once-on-windows` | Windows | `ObservationSizeTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0077-identify-an-unread-window-parent-on-linux` | Linux | `test_linux_read_ahead.py` | Keep: its tests fail without it | TODO |
| `0078-do-not-bring-back-the-old-clipboard-after-an-untaken-paste-on-linux` | Linux | `test_linux_paste_not_taken.py` | Keep: its tests fail without it | TODO |
| `0079-apply-a-number-typed-into-a-number-field` | Linux | `test_linux_number_field.py` | Keep: its tests fail without it | TODO |
| `0080-choose-a-list-item-by-its-number` | Linux | `test_linux_choose_a_list_item.py` | Keep: its tests fail without it | TODO |
| `0081-close-the-shell-overview-before-input-to-a-program` | Linux | `test_linux_shell_overview.py` | Keep: its tests fail without it | TODO |
| `0082-keep-the-number-of-a-spreadsheet-cell` | Linux | `test_linux_cell_numbers.py` | Keep: its tests fail without it | TODO |
| `0083-click-spreadsheet-cells-and-past-tooltips` | Linux | `test_linux_click_under_a_tooltip.py` | Keep: its tests fail without it | TODO |
| `0084-leave-closed-menus-out-of-a-window-read` | Linux | `test_linux_closed_menus.py` | Keep: its tests fail without it | TODO |
| `0085-act-on-controls-under-a-windows-second-root` | Linux | `test_linux_split_window_scope.py` | Keep: its tests fail without it | TODO |
| `0086-aim-again-when-a-control-moves-before-the-click` | Linux | `test_linux_click_hit_geometry.py` | Keep: its tests fail without it | TODO |
| `0087-bind-a-windows-shortcut-to-its-approved-window` | Windows | `test_real_keys.py` | Keep: its tests fail without it | TODO |
| `0088-refuse-unsafe-windows-shortcuts` | Windows | `test_real_keys.py` | Keep: it also switches off develop's menu route (`1545db3`), which runs a shortcut's command without asking the host | TODO |
| `0089-leave-empty-store-app-frames-out-of-the-windows` | Windows | `EmptyFrameTests.cs` | Keep: its tests do not build without it, and develop has no such code | TODO |
| `0090-close-a-window-after-its-menu-or-a-title-bar-click` | Windows | `test_windows_close_window.py` | Keep: develop did not change the menu and title bar code that it corrects | TODO |
| `0091-type-each-character-with-a-key-press-on-windows` | Windows | `WindowKeyboardTests.cs` (`CharactersComeWithAKey`) | Keep: develop still sends the characters alone | TODO |
| `0092-say-whether-the-field-took-the-text-on-windows` | Windows | `WindowKeyboardTests.cs` (`TextWithoutEffect`) | Keep: develop's receipt still says only that the keys were sent | TODO |
| `0093-focus-the-named-field-before-typing-on-windows` | Windows | `FocusFirstTests.cs` | Keep: develop still refuses a named field that has no focus | TODO |
| `0094-send-an-approved-shortcut-to-ordinary-programs-in-front-on-windows` | Windows | `ForegroundChordTests.cs` (`OrdinaryWindow`), `bridge/tests/live_notepad_keys.py` | Keep: develop has no approval of a shortcut by the host | TODO |
| `0095-ask-before-a-published-command-in-front-on-windows` | Windows | `ForegroundChordTests.cs` (`MenuCommands`), `bridge/tests/live_menu_command.py` | Keep: develop still runs a published command in front without asking. Its menu route uses the same check, and 0088 switches it off | TODO |
| `0096-report-closed-apps-on-linux` | Linux | `test_linux_ended_apps.py` | Keep: develop reports closed apps on macOS only, and 0059 adds Windows | TODO |
| `0097-open-and-read-menus-and-close-a-window-on-linux` | Linux; the menu read also on Windows | `test_linux_explicit_actions.py` | Keep: its tests fail without it | TODO |
| `0098-read-a-window-in-one-visit-on-windows` | Windows | `TreeBudgetTests.cs` for its time limits; compare the text of reads by hand | Keep: develop asks each element for its children, parent and handle | TODO |
| `0100-start-the-picture-helper-ahead-on-windows` | Windows | `CaptureWorkerTests.cs` | Keep: develop starts the helper with the first picture | TODO |
| `0101-keep-the-driver-at-full-speed-on-windows` | Windows | `FullSpeedTests.cs` | Keep: develop leaves the choice to Windows | TODO |
| `0102-keep-the-line-breaks-of-typed-text-on-windows` | Windows | `WindowKeyboardTests.cs` (`RichEditorLineBreaks`) | Keep: develop sends a break to Notepad in a message that Notepad drops | TODO |
| `0103-say-whether-a-password-field-took-every-character-on-windows` | Windows | `WindowKeyboardTests.cs` (`SecretTextTaken`) | Keep: develop's receipt does not say it | TODO |
| `0104-refuse-keys-that-an-open-menu-would-take` | Linux | `test_linux_keys_with_an_open_menu.py` | Keep: its tests fail without it | TODO |
| `0105-click-in-open-menus-and-lists-on-linux` | Linux | `test_linux_popup_windows.py` | Keep: its tests fail without it | TODO |
| `0106-go-on-typing-in-the-editor-that-opens` | Linux | `test_linux_typing_opens_an_editor.py` | Keep: its tests fail without it | TODO |
| `0107-type-into-the-fields-of-gecko` | Linux | `test_linux_text_for_gecko.py` | Keep: its tests fail without it | TODO |
| `0108-paste-without-a-clipboard-manager-and-keep-what-was-copied-on-linux` | Linux | `test_linux_keep_the_clipboard.py` | Keep: its tests need code that develop does not have | TODO |
| `0109-wait-for-the-window-of-a-started-program` | all | `test_linux_program_start.py` | Keep: its tests fail without it | TODO |
| `0110-wait-for-the-window-of-another-process` | Linux | `test_linux_window_of_another_process.py` | Keep: its tests fail without it | TODO |
| `0111-give-a-new-program-longer-for-its-first-answer` | Linux | `test_linux_first_answer.py` | Keep: its tests fail without it | TODO |
| `0112-open-every-installed-application` | Linux | `test_linux_open_bus_applications.py` | Keep: its tests fail without it | TODO |
| `0113-keep-the-name-of-a-program-that-hangs` | Linux | `test_linux_hung_program.py` | Keep: its tests fail without it | TODO |
| `0114-refuse-a-closed-program-by-its-number-too` | Linux | `test_linux_reopen_a_closed_program.py` | Keep: its tests fail without it | TODO |
| `0115-read-the-window-of-the-program-that-was-named` | Linux | `test_linux_window_of_a_name.py` | Keep: its tests need code that develop does not have | TODO |
| `0116-keep-a-page-of-the-wheel-within-the-window-on-linux` | Linux | `test_linux_page_scroll.py` | Keep: its tests fail without it | TODO |
| `0117-type-into-a-word-document-through-its-queue-on-windows` | Windows | `WindowKeyboardTests.cs` (`TextInADocument`, `LinesInAList`, `OnlyALineBreak`, `PasteInADocument`); type into Word by hand | Keep: develop sends the text past Word's message loop | TODO |
| `0118-fail-a-call-whose-shortcut-was-not-sent` | all; the refusal in Word on Windows | `test_unsent_keys.py`, `WindowKeyboardTests.cs` (`ShortcutsInADocument`) | Keep: its tests fail without it | TODO |
| `0119-read-a-chromium-window-with-a-label-on-linux` | Linux | `test_linux_gtk4_windows.py` | Keep: its tests fail without it | TODO |
| `0120-open-a-browser-tab-by-its-number` | Linux | `test_linux_choose_a_list_item.py` | Keep: its tests fail without it | TODO |
| `0121-choose-an-item-of-a-context-menu-on-windows` | Windows | `test_windows_context_menu.py` | Keep: its tests fail without it | TODO |
| `0123-right-click-a-row-of-a-list-on-its-name-on-windows` | Windows | `test_windows_row_name.py` (the `whole` tests need `COMPUTER_USE_TEST_SEEN_DESKTOP=1`) | Keep: its tests fail without it | TODO |
| `0125-open-the-menu-of-a-classic-list-on-windows` | Windows | `test_windows_list_right_click.py`, `DirectedInputTests.cs` | Keep: its tests fail without it | TODO |
| `0126-choose-in-a-windows-forms-window` | Windows | `test_windows_form_choices.py`, `IntentTests.cs`, `DropdownRowsTests.cs` | Keep: its tests fail without it | TODO |
| `0127-type-into-the-parts-of-a-web-date-on-windows` | Windows | `test_windows_form_choices.py` (`test_each_part_of_a_web_date_takes_its_digits`) | Keep: its test fails without it | TODO |
| `0128-select-all-in-a-multi-line-text-box-on-windows` | Windows | `WindowKeyboardTests.cs` | Keep: its test fails without it | TODO |
| `0129-report-typing-that-stopped-before-its-first-character-on-windows` | Windows | `WindowKeyboardTests.cs` (`CharactersComeWithAKey`) | Keep: its test fails without it | TODO |
