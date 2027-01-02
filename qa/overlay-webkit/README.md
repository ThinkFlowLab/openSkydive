# The pages in WebKit: when a picture question offers Allow, and whether every language fits

Checks, in Apple's WebKit (the engine Tauri uses on macOS), that a picture question's Allow button appears
only once the picture, the question and the screen-text block have each been inside the panel body's visible
area (the question's buttons are under it, outside what scrolls), and that collapsing to the pill drops it.

CI runs it in the `overlay-macos` job. `npx tsc --noEmit` type-checks `page/harness.ts` with the app, so a change
to `createView` or the controller that the harness does not follow fails there, not only here.

It runs the product's own view, controller, reducer and bridge-line parser (`page/harness.ts` wires them as
`src/main.ts` does in a browser, with a transport the driver feeds). `main.swift` loads the built page in a
`WKWebView` that is never on screen: its `NSWindow` is never ordered front (`--no-window`: no window at all),
and the process runs with activation policy `.prohibited`, so it takes no focus, keyboard or mouse. The page
is served from memory under `qa://app/`; no server runs.

```sh
npm ci                                   # once
qa/overlay-webkit/run.sh                 # builds page + driver into dist/qa-overlay-webkit-run, runs, exit 0 = all pass
qa/overlay-webkit/run.sh /tmp/out --no-window
```

What it does: sets `--body-max` (the panel body's max height, which the app itself sets at start-up) to make
the content fit or overflow, sends `confirm` lines with a 360x220 PNG, 2 or 8 lines of `screen_text` and a
`target`, scrolls the panel body with `scrollTop`, collapses with the `close` intent, expands with the
toggle shortcut's route, and tries Cmd+Enter through the shortcut router. After each step it prints whether
Allow is drawn, the reducer's `picture`/`seen`, the parts' rectangles and frame/scroll/resize counts.

Steps: 0a-0b a hidden page, then the same page made visible; 1 fits; 2a-2c taller than the panel (top, picture
in view with the text under the buttons, end); 2d-2g jump straight to the bottom past the picture, then
wheel-sized steps back up; 3a-3d collapse with Cmd+Enter and a direct allow, expand, scroll through again;
3e-3g collapse and expand when it all fits; 4a-4b taller than the panel, answered with "Show the rest" only:
the scroll hint is shown while Allow is withheld, each press scrolls a page, and once Allow comes no rectangle
Show the rest had overlaps Allow's and what is drawn at the last one's centre is not Allow; 5a-5b a jump
straight to the bottom past the picture: the hint says to scroll up, and each press of Show the rest scrolls up
until Allow comes, with the same checks; 6a-6h words being said on the pill in English, Chinese, Arabic, Hebrew and
mixed: the newest show whole after each update; 7a-7d questions and a failure on a 700 px pill, and 8a-8c in the panel
after a long answer: the whole text and every button are in view, and Cmd+Enter allows the question only after half a
second there; 9a-9c setup pages taller than their window (`page/setup.ts`): after wheel events sent to the page inside
the driver's own process, the buttons that lead on are whole inside the window; 10 every screen of `tests/screens.ts`
(`page/screens.ts`), see below; 11 the dates of History in English on computers set to other systems, against the table in
`tests/historyDates.ts` that `tests/format.test.ts` checks in Node. Steps 0a to 5b also fail if the scroll
hint is shown together with Allow.

Step 10 draws each screen of the bar, Settings and setup at its window's width, in each language of
`src/i18n/locales.json` and in `long`: English with every vowel doubled, about 40 % longer, as many languages are. It fails

- when words are cut off with no tooltip that has them, or only a sliver of them is left. A button's own words are cut only
  where its tooltip is exactly those words, as for a long answer;
- when words or buttons lie on each other, or something covers the middle of a button;
- when a button or words cannot be seen (hidden, almost transparent or without size), and when a task runs on the bar with no Stop on it;
- when Stop is elsewhere on the bar than on the other screens of a running task;
- when something stands between Stop and the words for its key;
- when a row with a button that lets the agent act has no box: its half second does not start over when it moves then;
- when a button or words leave the window. For the bar, that is the bar itself, on all four sides;
- when a button breaks into two lines, when the hint in a box does not fit, and when a picture is missing;
- when the page reports an error.

It does not see words in the colour of what is under them, or a layer that lets clicks through. It judges only what can be
measured, on the screens there are: long words being said, which the box cuts at their end, are on
none. For the rest, `--gallery` as the third argument saves a picture of every screen in each
language to `shots/`, for a person to look at. No picture is ever compared: fonts differ between systems. They are printed to
PDF first, which shows half-transparent areas as solid.

An offscreen page is hidden (`document.visibilityState` is `hidden`, as for a minimised or covered window or one
on another Space), and a hidden page sees nothing: the view counts no part as seen and does not look on its
timer until a `visibilitychange` says the page is visible. Step 0a checks that with the page as WebKit has it:
Allow stays away however long it waits. From 0b on, `page/harness.ts` makes `document.hidden` and
`document.visibilityState` say the page is visible and sends `visibilitychange`, as a window brought on screen
does, so the layout rules can be checked offscreen. A hidden WebKit page also runs no `requestAnimationFrame`
callbacks (`counts.raf` stays 0) while scroll events and `ResizeObserver` still arrive; the view's look after
the picture is drawn falls back to a timer (`LOOK_AGAIN_MS`) when no frame comes, so the fits steps (1b, 3e,
3g) are judged directly. `takeSnapshot` of a hidden page returns the page as first painted (background only),
so the PNGs of steps 0a to 5b show no panel; the printed rectangles are the evidence of what was in view.

Known limits of what the view can tell: only a hidden page and the panel's own scroll area count. A page that
is visible but drawn at opacity 0, or a window partly off the screen or partly covered by another window, is
not detected: parts there count as seen.

Not covered: the real Tauri window (its chrome, always-on-top, `place_bar` sizing), the real bridge,
wheel or trackpad input from the system, and a visible window's frame timing.
