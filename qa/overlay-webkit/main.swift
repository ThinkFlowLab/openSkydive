// Drives the overlay's panel in an offscreen WKWebView (the engine Tauri uses on macOS) and checks when a picture
// question's Allow button appears. No window is ever ordered on screen, and the program never becomes active:
// it runs with activation policy .prohibited, so it takes no focus, no keyboard and no mouse.
//
// Usage: overlay-webkit <built page dir> <snapshot dir> [--window | --no-window]
import AppKit
import WebKit

setvbuf(stdout, nil, _IOLBF, 0)

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: overlay-webkit <page dir> <snapshot dir> [--window|--no-window]\n".data(using: .utf8)!)
    exit(2)
}
let pageDir = URL(fileURLWithPath: args[1], isDirectory: true)
let shotDir = URL(fileURLWithPath: args[2], isDirectory: true)
let useWindow = !args.contains("--no-window")
let gallery = args.contains("--gallery")
try? FileManager.default.createDirectory(at: shotDir, withIntermediateDirectories: true)

/// Serves the built page from disk under qa://app/, so no server runs and the page has one origin.
final class PageScheme: NSObject, WKURLSchemeHandler {
    let dir: URL
    init(dir: URL) { self.dir = dir }
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let path = task.request.url?.path ?? "/"
        let file = dir.appendingPathComponent(path == "/" ? "index.html" : String(path.dropFirst()))
        guard file.standardizedFileURL.path.hasPrefix(dir.standardizedFileURL.path),
              let data = try? Data(contentsOf: file) else {
            task.didFailWithError(NSError(domain: "qa", code: 404))
            return
        }
        let mime = ["html": "text/html", "js": "text/javascript", "css": "text/css", "png": "image/png", "svg": "image/svg+xml"][file.pathExtension] ?? "application/octet-stream"
        task.didReceive(HTTPURLResponse(url: task.request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                        headerFields: ["Content-Type": mime, "Content-Length": "\(data.count)"])!)
        task.didReceive(data)
        task.didFinish()
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}
}

final class Loaded: NSObject, WKNavigationDelegate {
    var done: CheckedContinuation<Void, Never>?
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { done?.resume(); done = nil }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        print("navigation failed: \(error)"); exit(1)
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        print("navigation failed: \(error)"); exit(1)
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)

// The panel is 680 CSS px wide and the page a little wider, so every button is inside it (elementFromPoint finds
// it); the page is tall enough that only the panel body's own max-height limits it.
let size = NSRect(x: 0, y: 0, width: 720, height: 900)
let config = WKWebViewConfiguration()
config.setURLSchemeHandler(PageScheme(dir: pageDir), forURLScheme: "qa")
let web = WKWebView(frame: size, configuration: config)
let loaded = Loaded()
web.navigationDelegate = loaded
var window: NSWindow? = nil
if useWindow {
    // Never ordered front: not on screen, not key, not main.
    let w = NSWindow(contentRect: size, styleMask: [.borderless], backing: .buffered, defer: false)
    w.isReleasedWhenClosed = false
    w.contentView = web
    window = w
}

@MainActor func js(_ body: String) async -> Any? {
    do {
        return try await web.callAsyncJavaScript(body, arguments: [:], in: nil, contentWorld: .page)
    } catch {
        print("JS error: \(error)")
        return nil
    }
}

@MainActor func json(_ body: String) async -> String {
    (await js("return JSON.stringify(await (async () => { \(body) })());") as? String) ?? "null"
}

@MainActor func snapshot(_ name: String) async -> String {
    let file = shotDir.appendingPathComponent("\(name).png")
    let image: NSImage? = await withCheckedContinuation { cont in
        web.takeSnapshot(with: nil) { image, error in
            if let error { print("snapshot \(name) failed: \(error)") }
            cont.resume(returning: image)
        }
    }
    guard let image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
          let png = rep.representation(using: .png, properties: [:]) else { return "(no snapshot)" }
    try? png.write(to: file)
    return file.path
}

var failures = 0

/// The labels of `qa.buttons()`'s JSON, or nil when it is not a list of buttons, each with a label (the page threw,
/// or gave "null", or a button without its label).
func labels(_ json: String) -> [String]? {
    guard let data = json.data(using: .utf8),
          let list = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { return nil }
    let found = list.compactMap { $0["label"] as? String }
    return found.count == list.count ? found : nil
}
/// `expectAllow` nil: only recorded, not judged (a result that depends on timing offscreen).
/// `collapsed`: the panel is the pill, so no button is drawn and the read must be empty. Otherwise the question is
/// drawn, so a read without Allow passes only when it shows the question's Skip: an empty read says nothing.
/// `alsoOk`: what else the step needs, judged by the caller; it fails the step when false.
@MainActor func check(_ step: String, expectAllow: Bool?, collapsed: Bool = false, alsoOk: Bool = true, note: String = "") async {
    // Allow may come a little later than the step (a part's wait, or timers a hidden page runs late): give it 2 s.
    if expectAllow == true {
        for _ in 0..<20 where !(await json("return qa.buttons()")).contains("\"label\":\"Allow\"") { await settle(100) }
    }
    let buttons = await json("return qa.buttons()")
    let state = await json("return qa.state()")
    let rects = await json("return qa.rects()")
    let counts = await json("return window.qaCounts")
    let hint = await json("return qa.hint()")
    // A read that is not a list of buttons says nothing about Allow: it fails, whatever was expected.
    let read = labels(buttons)
    let hasAllow = read?.contains("Allow") ?? false
    // The scroll hint is never shown together with Allow.
    let hintWithAllow = hasAllow && hint.contains("\"shown\":true")
    let drawnAsExpected = collapsed ? read?.isEmpty == true : expectAllow == true || read?.contains("Skip") == true
    let ok = expectAllow.map { read != nil && hasAllow == $0 && !hintWithAllow && drawnAsExpected && alsoOk }
    if ok == false { failures += 1 }
    let shot = await snapshot(step)
    let verdict = ok.map { $0 ? "PASS" : "FAIL" } ?? "INFO"
    let expected = expectAllow.map { $0 ? "shown" : "absent" } ?? "either, see note"
    let drawn = collapsed ? (read?.isEmpty == true ? ", no buttons" : ", buttons DRAWN") : expectAllow == false ? (read?.contains("Skip") == true ? ", Skip shown" : ", Skip MISSING") : ""
    print("[\(verdict)] \(step): Allow \(read == nil ? "UNREADABLE" : hasAllow ? "shown" : "absent")\(drawn) (expected \(expected)) \(note)")
    print("    buttons=\(buttons)")
    print("    state=\(state)")
    print("    rects=\(rects)")
    print("    counts=\(counts)")
    print("    hint=\(hint)")
    print("    snapshot=\(shot)")
}

/// A step where the whole question fits, so nothing scrolls after the picture is drawn: the view's own look comes on
/// the next animation frame or, when no frame comes (a hidden WebKit page runs none), on its timer.
@MainActor func fitsCheck(_ step: String) async {
    await check(step, expectAllow: true)
}

/// Waits real time; the page's own timers, frames and observers run meanwhile (or do not: counts tell).
/// The default is longer than SEEN_AFTER_MS (500 ms in src/ui/view.ts): a part counts as seen only once it has
/// stayed in view that long, so a step that stops scrolling waits it out before it is judged.
@MainActor func settle(_ ms: Int = 800) async { _ = await js("await new Promise(r => setTimeout(r, \(ms))); return 0;") }

/// Stays until the view has counted what is in view, however late a hidden page runs its scroll events and timers.
@MainActor func dwell() async { _ = await js("await qa.dwell(); return 0;") }

/// Scrolls the panel body by setting scrollTop, as a wheel would end up; `to` is "max" or a JS number expression.
@MainActor func scroll(_ to: String) async {
    _ = await js("const b = qa.scroller(); b.scrollTop = (\(to)) === 'max' ? b.scrollHeight : (\(to)); return b.scrollTop;")
    await dwell()
}

/// Scrolls the panel body in wheel-sized steps of 40 px towards `to` ("max", or a JS number expression), stopping
/// after each step until what is in view was counted, as someone reading does.
@MainActor func scrollStepwise(_ to: String) async {
    let target = (await js("const b = qa.scroller(); return (\(to)) === 'max' ? b.scrollHeight - b.clientHeight : (\(to));") as? Double) ?? 0
    while true {
        let now = (await js("return qa.scroller().scrollTop;") as? Double) ?? 0
        if abs(now - target) < 1 { break }
        let next = now < target ? min(target, now + 40) : max(target, now - 40)
        let moved = (await js("const b = qa.scroller(); b.scrollTop = \(next); return b.scrollTop;") as? Double) ?? now
        await dwell()
        // The end can move up meanwhile (the scroll hint goes once Allow comes): stop where it cannot go further.
        if abs(moved - now) < 1 { break }
    }
}

let picture = """
const c = document.createElement('canvas'); c.width = 360; c.height = 220;
const g = c.getContext('2d'); g.fillStyle = '#334'; g.fillRect(0, 0, 360, 220);
g.strokeStyle = '#ff0'; g.lineWidth = 6; g.strokeRect(60, 60, 240, 100);
g.fillStyle = '#fff'; g.font = '20px sans-serif'; g.fillText('area preview', 110, 118);
return c.toDataURL('image/png');
"""

/// Starts a task and asks one picture question through the product's own parser.
/// Sends a `confirm` line; returns the question's buttons as drawn in the same JavaScript task, before any image load,
/// frame or timer could run.
@discardableResult
@MainActor func ask(id: String, question: String, lines: Int) async -> String {
    (await js("""
    const s = qa.state();
    if (s.phase === 'idle') qa.toggle();
    if (qa.state().task === null || !['working','thinking','confirm'].includes(qa.state().phase)) qa.handle({ type: 'submit', text: 'click the cell in the area' });
    const task = qa.state().task;
    qa.line({ type: 'thinking', task });
    const preview = (() => { \(picture) })();
    const screen_text = Array.from({ length: \(lines) }, (_, i) => `Row ${i + 1} · Paid · 2026-12-${String(i + 1).padStart(2, '0')}`);
    qa.stamp('confirm \(id) sent');
    qa.line({ type: 'confirm', task, id: '\(id)', question: \(question), allow: 'Allow', preview, screen_text, target: 'the lit cell in row 3' });
    if (qa.state().view === 'pill') qa.toggle(); // the person opens the bar for it
    return JSON.stringify(qa.buttons());
    """) as? String) ?? "null"
}

/// Presses "Show the rest" until the hint goes (20 at most), checking each press scrolls the `way` asked ("up" or
/// "down"); then judges that Allow came and that no rectangle Show the rest had overlaps Allow's, nor is Allow drawn
/// at the centre of the last one.
@MainActor func pressShowTheRest(_ step: String, way: String) async {
    var restRects: [String] = []
    var presses = 0
    var wrongWay = 0
    // Pressed as from the keyboard: focus on Show the rest, which must still have it at each press.
    var focusLost = 0
    _ = await js("document.querySelector('[data-part=\"show-rest\"]')?.focus(); return 0;")
    while presses < 20 {
        let before = await json("return qa.hint()")
        if !before.contains("\"shown\":true") { break }
        // Read before the click: its scroll can end the hint, and move the focus to the question, before a later read.
        if await json("return qa.focused()") != "\"show-rest\"" { focusLost += 1 }
        let top0 = (await js("return qa.scroller().scrollTop;") as? Double) ?? 0
        let pressed = (await js("return qa.showRest();") as? Bool) ?? false
        if !pressed { print("    Show the rest cannot be pressed: \(before)"); break }
        restRects.append(before)
        presses += 1
        await dwell()
        let top1 = (await js("return qa.scroller().scrollTop;") as? Double) ?? 0
        if (way == "up" && top1 >= top0) || (way == "down" && top1 <= top0) { wrongWay += 1 }
        print("    press \(presses): scrollTop \(top0) -> \(top1) state=\(await json("return qa.state()"))")
    }
    // Allow can come a little after the hint goes: the hint goes once every part left is in view, only waiting.
    for _ in 0..<20 where (await json("return qa.hint()")).contains("\"allow\":null") { await settle(100) }
    let verdict = await json("""
    const h = qa.hint(); const rests = \(restRects.isEmpty ? "[]" : "[" + restRects.joined(separator: ",") + "]").map(r => r.rest).filter(r => r);
    if (h.shown || h.allow === null || rests.length === 0) return { ok: false, why: 'hint still shown, no Allow, or never pressed', h, rests };
    const a = h.allow;
    const overlaps = rests.filter(r => r.left < a.right && a.left < r.right && r.top < a.bottom && a.top < r.bottom);
    const last = rests[rests.length - 1];
    const under = qa.at((last.left + last.right) / 2, (last.top + last.bottom) / 2);
    return { ok: overlaps.length === 0 && !String(under).includes('Allow'), allow: a, lastRest: last, under, overlaps: overlaps.length };
    """)
    let apart = verdict.contains("\"ok\":true")
    // Once Allow comes, focus is on the question: not left on the page, and not on Allow.
    let endFocus = await json("return qa.focused()")
    let focusOk = focusLost == 0 && endFocus == "\"question\""
    await check(step, expectAllow: true, alsoOk: apart && wrongWay == 0 && focusOk, note: "(\(presses) presses, \(wrongWay) not \(way); Show the rest apart from Allow: \(apart ? "yes" : "NO"); focus lost before \(focusLost) presses, then on \(endFocus)\(focusOk ? "" : " FOCUS WRONG"))")
    print("    \(verdict)")
}

/// Opens a page of setup in a window of its real size and turns the wheel over it, as a person does: a page whose root
/// is `overflow: hidden` still moves by script, never by wheel. The buttons that lead on must then be whole inside it.
@MainActor func setupPage(_ step: String, platform: String, height: Int, open: String) async {
    let frame = NSRect(x: 0, y: 0, width: 520, height: height)
    let page = WKWebView(frame: frame, configuration: config)
    page.navigationDelegate = loaded
    let holder = useWindow ? NSWindow(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false) : nil
    holder?.isReleasedWhenClosed = false
    holder?.contentView = page
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
        loaded.done = cont
        page.load(URLRequest(url: URL(string: "qa://app/setup.html?platform=\(platform)")!))
    }
    func ask(_ body: String) async -> String {
        let answer = try? await page.callAsyncJavaScript(body, arguments: [:], in: nil, contentWorld: .page)
        return (answer as? String) ?? "null"
    }
    let before = await ask("for (let i = 0; i < 100 && !window.setup; i++) await new Promise(r => setTimeout(r, 20)); await setup.\(open)(); return JSON.stringify({ ...setup.size(), taller: setup.size().page > innerHeight });")
    // Turned until the buttons are there, for 2 s: WebKit drops a turn that comes before the page is laid out.
    var after = "null"
    var inside = false
    for _ in 0..<20 where !inside {
        if let turn = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1, wheel1: -100, wheel2: 0, wheel3: 0) {
            turn.location = CGPoint(x: 260, y: 200)
            if let event = NSEvent(cgEvent: turn) { page.scrollWheel(with: event) }
        }
        try? await Task.sleep(nanoseconds: 100_000_000)
        after = await ask("return JSON.stringify([setup.size(), setup.buttons()]);")
        inside = after.contains("\"Try again\"") && !after.contains("\"inside\":false")
    }
    // Without a page taller than its window, the wheel would prove nothing.
    let ok = before.contains("\"taller\":true") && inside
    if !ok { failures += 1 }
    print("[\(ok ? "PASS" : "FAIL")] \(step): its buttons inside the window after the wheel (before \(before), after \(after))")
}

/// Draws every screen of one part of the app in a window of its real width, and judges that all its words can be read.
/// `language`: a tag of src/i18n/locales.json, or "long" for English stretched by about 40 %.
@MainActor func everyScreen(_ part: String, language: String, width: Int, height: Int) async {
    let page = WKWebView(frame: NSRect(x: 0, y: 0, width: width, height: height), configuration: config)
    page.navigationDelegate = loaded
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
        loaded.done = cont
        page.load(URLRequest(url: URL(string: "qa://app/screens.html?part=\(part)&language=\(language)")!))
    }
    let step = "10-\(part)-\(language)"
    let answer = try? await page.callAsyncJavaScript("""
    for (let i = 0; i < 100 && !window.screens; i++) await new Promise(r => setTimeout(r, 20));
    const wrong = []; let looked = 0;
    for (const name of screens.names()) {
      await screens.draw(name);
      looked += screens.looked();
      wrong.push(...screens.misfits().map((what) => `${name} | ${what}`));
    }
    return [screens.names().length, looked, ...wrong];
    """, arguments: [:], in: nil, contentWorld: .page)
    let found = answer as? [Any] ?? []
    let wrong = found.dropFirst(2).compactMap { $0 as? String }
    let ok = found.count == 2 && (found[0] as? Int ?? 0) > 20 && (found[1] as? Int ?? 0) > 200
    if !ok { failures += 1 }
    print("[\(ok ? "PASS" : "FAIL")] \(step): \(found.prefix(2)) screens and boxes with words, \(wrong.count) not whole")
    for each in wrong { print("    \(each)") }
    if gallery && !(part == "settings" && width < 860) { await pictures(of: page, part: part, language: language) }
}

/// Pictures of every screen for a person to look at, with `--gallery`. They are never compared: fonts differ between systems.
/// Printed, because a snapshot of a page that is not on screen shows only its background.
@MainActor func pictures(of page: WKWebView, part: String, language: String) async {
    let names = (try? await page.callAsyncJavaScript("return screens.names();", arguments: [:], in: nil, contentWorld: .page)) as? [String] ?? []
    for (at, name) in names.enumerated() {
        let extent = (try? await page.callAsyncJavaScript("await screens.draw(name); return screens.extent();", arguments: ["name": name], in: nil, contentWorld: .page)) as? [Double] ?? []
        let area = WKPDFConfiguration()
        guard extent.count == 4 else { print("    no size for \(name)"); continue }
        area.rect = CGRect(x: extent[0], y: extent[1], width: extent[2], height: extent[3])
        guard let pdf = try? await page.pdf(configuration: area), let image = NSImage(data: pdf), let tiff = image.tiffRepresentation,
              let picture = NSBitmapImageRep(data: tiff)?.representation(using: .jpeg, properties: [.compressionFactor: 0.7]) else { print("    no picture of \(name)"); continue }
        try? picture.write(to: shotDir.appendingPathComponent("\(part)-\(String(format: "%03d", at))-\(language).jpg"))
    }
    try? JSONSerialization.data(withJSONObject: names).write(to: shotDir.appendingPathComponent("\(part).json"))
}

/// Judges that nothing of the question or the failure on screen is out of view in a window 700 px wide.
@MainActor func inView(_ step: String, alsoOk: Bool = true, note: String = "") async {
    let out = await json("return qa.outOfView(700)")
    let ok = out == "[]" && alsoOk
    if !ok { failures += 1 }
    print("[\(ok ? "PASS" : "FAIL")] \(step): out of view \(out) \(note)")
    print("    state=\(await json("return qa.state()"))")
}

@MainActor func run() async {
    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
        loaded.done = cont
        web.load(URLRequest(url: URL(string: "qa://app/index.html")!))
    }
    let version = await json("return navigator.userAgent")
    print("mode: \(useWindow ? "in an NSWindow never ordered front" : "no window")")
    print("window visible: \(window?.isVisible ?? false), occlusion visible: \(window.map { $0.occlusionState.contains(.visible) } ?? false), app active: \(app.isActive)")
    print("userAgent: \(version)")
    print("visibilityState: \(await json("return [document.visibilityState, document.hidden]"))")
    await settle(1000)
    print("after 1 s idle: counts=\(await json("return window.qaCounts"))")

    // 0. The page as WebKit has it offscreen, hidden: nothing counts as seen, however long it waits, until the page
    // can be seen. Then the page says it is visible for the rest of the run.
    _ = await js("document.documentElement.style.setProperty('--body-max', '820px'); return 0;")
    await ask(id: "c0", question: "'Allow clicks inside the outlined area of Ledger? At most 1 click, for 60 s.'", lines: 2)
    await settle(1500)
    let hiddenNow = await json("return [document.visibilityState, document.hidden]")
    await check("0a-hidden-page-waits", expectAllow: hiddenNow.contains("true") ? false : nil, note: "(visibility \(hiddenNow); judged only while hidden)")
    print("    made visible: \(await json("return qa.pretendVisible(true)"))")
    await settle(800)
    await check("0b-visible-again-looks", expectAllow: true)
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)

    // 1. Content fits: the panel body may be as tall as the page.
    _ = await js("document.documentElement.style.setProperty('--body-max', '820px'); return 0;")
    // Judged on the buttons read in the same task as the event: by the time `check` reads them, the picture may have
    // loaded and the view's timer looked (100 ms), so that is only recorded.
    let atOnce = await ask(id: "c1", question: "'Allow clicks inside the outlined area of Ledger? At most 1 click, for 60 s.'", lines: 2)
    // Passes only on a read that shows the question drawn (its Skip) and no Allow.
    let atOnceRead = labels(atOnce)
    let okAtOnce = atOnceRead.map { $0.contains("Skip") && !$0.contains("Allow") } ?? false
    if !okAtOnce { failures += 1 }
    let atOnceSaid = atOnceRead == nil ? "UNREADABLE" : atOnceRead!.contains("Allow") ? "shown" : "absent"
    print("[\(okAtOnce ? "PASS" : "FAIL")] 1a-fits-right-after-confirm: Allow \(atOnceSaid) (expected absent, Skip shown) (buttons in the same task as the event: \(atOnce))")
    await check("1a-fits-right-after-confirm-later", expectAllow: nil, note: "(read after the event's task; timing offscreen)")
    await settle(800)
    await fitsCheck("1b-fits-after-load")

    // 2. Content taller than the panel: a short body, 8 lines of screen text and a question of several lines.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '300px'); return 0;")
    await ask(id: "c2", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.'", lines: 8)
    await settle(800)
    await dwell()
    await check("2a-tall-at-top", expectAllow: false)
    // Picture wholly above the button bar, screen text still under it.
    _ = await js("""
    const b = qa.scroller(); const r = qa.rects();
    b.scrollTop += Math.max(0, r.picture.bottom - r.foot.top + 4); return 0;
    """)
    await dwell()
    await check("2b-tall-picture-in-view-text-under-bar", expectAllow: false)
    await scroll("'max'")
    await check("2c-tall-scrolled-to-end", expectAllow: true)

    // 2d. Jump straight to the bottom, skipping the picture: no Allow until it has been in view.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '120px'); return 0;") // too low for the whole question
    await ask(id: "c3", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.\\nOnly inside the outline.\\nNothing outside it.\\nIt stops after one click.'", lines: 8)
    await settle(800)
    await dwell()
    await check("2d-jump-at-top", expectAllow: false)
    await scroll("'max'")
    await check("2e-jump-straight-to-bottom", expectAllow: false, note: "(picture skipped)")
    // Back up, wheel-sized steps, until the picture's top is at the top of the area: the question's bottom stays above.
    await scrollStepwise("qa.scroller().scrollTop + qa.rects().picture.top - qa.rects().body.top - 2")
    await check("2f-back-up-to-picture", expectAllow: false, note: "(question's bottom edge not yet in view)")
    await scrollStepwise("0")
    await check("2g-back-to-top-all-seen", expectAllow: true)

    // 3. Collapse to the pill and expand again.
    _ = await js("qa.handle({ type: 'close' }); return 0;")
    await settle()
    let keyIntent = await json("return qa.allowKey()")
    let direct = await json("qa.handle({ type: 'answer', allow: true }); return qa.sent.filter(l => l.includes('\"answer\"') && l.includes('\"allow\":true'));")
    await check("3a-collapsed", expectAllow: false, collapsed: true, note: "(Cmd+Enter route gave \(keyIntent); allow answers sent so far: \(direct))")
    _ = await js("qa.toggle(); return 0;")
    await check("3b-expanded-before-frame", expectAllow: false)
    await settle(800)
    await check("3c-expanded-after-load", expectAllow: false, note: "(scroll position after expand shown in rects)")
    await scrollStepwise("0")
    await scrollStepwise("'max'")
    await scrollStepwise("0")
    await check("3d-expanded-scrolled-through", expectAllow: true)
    let allowKey2 = await json("return qa.allowKey()")
    print("    Cmd+Enter route after re-seeing: \(allowKey2); last sent: \(await json("return qa.sent.slice(-1)"))")

    // 3e. Collapse and expand when the whole question fits: Allow comes back only after the picture is drawn again.
    _ = await js("document.documentElement.style.setProperty('--body-max', '820px'); return 0;")
    await ask(id: "c4", question: "'Allow clicks inside the outlined area of Ledger?'", lines: 2)
    await settle(800)
    await fitsCheck("3e-fits-before-collapse")
    _ = await js("qa.handle({ type: 'close' }); return 0;")
    await settle()
    await check("3f-fits-collapsed", expectAllow: false, collapsed: true, note: "(Cmd+Enter route gave \(await json("return qa.allowKey()")))")
    let reopened = await json("qa.toggle(); return [qa.state(), qa.buttons()];")
    print("    right after expand, same JS turn: \(reopened)")
    await settle(800)
    await fitsCheck("3g-fits-expanded-after-load")

    // 4. Taller than the panel, answered with "Show the rest" only: the hint says to scroll while Allow is withheld,
    // each press scrolls a page, and once Allow comes, where Show the rest was is not Allow.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '300px'); return 0;")
    await ask(id: "c5", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.'", lines: 8)
    await settle(800)
    await dwell()
    let hint0 = await json("return qa.hint()")
    let hintOk = hint0.contains("\"shown\":true") && hint0.contains("Scroll down to see the whole question")
    if !hintOk { failures += 1 }
    await check("4a-tall-hint-shown", expectAllow: false, note: "(hint \(hintOk ? "shown" : "MISSING"))")
    print("    hint=\(hint0)")
    await pressShowTheRest("4b-show-the-rest-to-the-end", way: "down")

    // 5. Jump straight to the bottom past the picture and the question's end: the hint says to scroll up, and
    // "Show the rest" scrolls up to them, until Allow comes.
    _ = await js("qa.handle({ type: 'answer', allow: false }); return 0;")
    await settle(200)
    _ = await js("document.documentElement.style.setProperty('--body-max', '160px'); return 0;")
    await ask(id: "c6", question: "'Allow clicks inside the outlined area of Ledger?\\nAt most 1 click, for 60 s.\\nOnly inside the outline.\\nNothing outside it.\\nIt stops after one click.'", lines: 8)
    await settle(800)
    await dwell()
    await scroll("'max'")
    let hint5 = await json("return qa.hint()")
    let upOk = hint5.contains("\"shown\":true") && hint5.contains("Scroll up to see the whole question") && hint5.contains("\"restDisabled\":false")
    if !upOk { failures += 1 }
    await check("5a-jumped-to-bottom-hint-says-up", expectAllow: false, note: "(hint says up, button enabled: \(upOk ? "yes" : "NO"))")
    await pressShowTheRest("5b-show-the-rest-scrolls-up", way: "up")

    // 6. Words being said on the pill, update by update, in a row with every button: the newest always show whole.
    _ = await js("""
    qa.handle({ type: 'stop' }); qa.handle({ type: 'dismiss' }); document.documentElement.style.setProperty('--bar-max', '700px');
    qa.toggle(); qa.handle({ type: 'submit', text: 'send the totals' });
    qa.line({ type: 'live_voice', on: true, connected: true, spent_usd: 0, reason: '', voice_provider: 'gemini' }); qa.line({ type: 'voice_listening' });
    qa.line({ type: 'paused', task: qa.state().task, reason: 'Holding…', resumable: true,
      say: { reason: { code: 'paused.speaking', values: {} } } }); return 0;
    """)
    func words(_ said: String) -> [String] { said.split(separator: " ").map { $0 + " " } }
    let sentences: [(String, [String])] = [
        ("6a-english", words("please send it to Anna and not to Peter this time and tell her that we will be late")),
        ("6b-chinese", "这次请把它发给小王不要发给小李明天早上再说好不好我还要再看一遍最后的数字".map { String($0) }),
        ("6c-mixed", ["把 ", "Q3 report ", "发给 ", "Anna ", "不要发给 ", "Peter ", "明天早上 ", "before 9:30 ", "再说"]),
        ("6d-arabic", words("من فضلك أرسلها إلى آنا وليس إلى بيتر هذه المرة وأخبرها أننا سنتأخر قليلا")),
        ("6e-hebrew", words("בבקשה תשלח את זה לאנה ולא לפיטר הפעם ותגיד לה שאנחנו נאחר קצת היום")),
        ("6f-arabic-mixed", ["أرسل ", "Q3 report ", "إلى ", "Anna ", "وليس ", "Peter ", "غدا ", "قبل ", "9:30 ", "صباحا"]),
        ("6g-arabic-then-english", words("أرسل the new quarterly report for the finance team in Berlin to Anna today")),
        ("6h-english-then-arabic", words("Anna please أرسل لها التقرير الجديد عن الربع الثالث قبل نهاية اليوم من فضلك")),
    ]
    for (step, parts) in sentences {
        var said = ""
        var lost: [String] = []
        var cut = false
        for part in parts {
            said += part
            let shown = await json("return qa.say('\(said.trimmingCharacters(in: .whitespaces))');")
            if !shown.contains("\"end\":true") || !shown.contains("\"whole\":true") { lost.append(part) }
            cut = shown.contains("\"cut\":true")
        }
        if !lost.isEmpty || !cut { failures += 1 }
        print("[\(lost.isEmpty && cut ? "PASS" : "FAIL")] \(step): newest words out of view after \(lost) of \(parts.count) updates (start cut at the end: \(cut))")
    }

    // 7. A question with a voice notice, a long one, and a failure with a long detail, on the pill: all of each and its buttons.
    _ = await js("""
    qa.handle({ type: 'stop' }); qa.handle({ type: 'dismiss' });
    document.documentElement.style.setProperty('--bar-max', '700px');
    qa.line({ type: 'live_voice', on: false, connected: false, spent_usd: 0, reason: '' }); // stopping the task before asked for it
    qa.toggle(); qa.handle({ type: 'toggleLiveVoice', provider: 'asr-chat' }); qa.handle({ type: 'submit', text: 'send the totals' });
    qa.line({ type: 'step', task: qa.state().task, n: 1, title: 'Opening Mail', dry: false }); return 0;
    """)
    let long = "Take over your mouse and keyboard to click the Export button in the toolbar of Numbers? The keys go to TextEdit, the app in front now."
    let chinese = "把第三季度的销售报告和所有附件一起发送给财务部的全体同事并且抄送给上海和北京两个分公司的负责人以及外部审计师?"
    // The bridge names the button by the title's first word, which is all of a Chinese title.
    for (step, text, allow) in [("7a-pill-long-question", long, "Take over"), ("7b-pill-chinese-question", chinese, String(chinese.dropLast()))] {
        _ = await js("qa.line({ type: 'confirm', task: qa.state().task, id: '\(step)', question: '\(text)', allow: '\(allow)' }); return 0;")
        await inView(step)
    }
    _ = await js("qa.line({ type: 'live_voice', on: true, connected: true, spent_usd: 0, reason: '', voice_provider: 'asr-chat' }); return 0;")
    for notice in ["Your chat server gave no usable answer (HTTP 500)", "Cloud voice could not take My language: it guesses your language until you turn it on again"] {
        let meta = await json("qa.line({ type: 'voice_alert', text: '\(notice)' }); return document.querySelector('[data-part=meta]')?.textContent ?? '';")
        await inView("7c-pill-question-with-notice", alsoOk: meta == "\"\(notice)\"", note: "(notice \(meta))")
    }
    _ = await js("qa.line({ type: 'failed', task: qa.state().task, reason: 'The model did not answer', detail: 'HTTP 401 from https://openrouter.ai/api/v1/chat/completions: '.repeat(3) }); return 0;")
    await inView("7d-pill-failure")

    // 8. In the panel after a long answer: a question and a failure are brought into view, and Cmd+Enter allows the
    // question only once it has been there for half a second.
    _ = await js("""
    qa.handle({ type: 'dismiss' }); document.documentElement.style.setProperty('--body-max', '300px');
    qa.toggle(); qa.handle({ type: 'submit', text: 'list the totals' });
    qa.line({ type: 'done', task: qa.state().task, summary: Array.from({ length: 30 }, (_, i) => `Row ${i + 1}: ${1000 + i}`).join('\\n'), steps: 1 });
    qa.toggle(); qa.handle({ type: 'submit', text: 'send them to Ana' }); qa.toggle(); return 0;
    """)
    let atOnceKey = await json("qa.line({ type: 'confirm', task: qa.state().task, id: 'c8', question: '\(long)', allow: 'Allow' }); return qa.allowKey();")
    await settle(300)
    await inView("8a-panel-question-after-a-long-answer", alsoOk: atOnceKey == "null", note: "(Cmd+Enter at once gave \(atOnceKey))")
    await settle(800)
    let laterKey = await json("return qa.allowKey();")
    await inView("8b-panel-question-allowed", alsoOk: laterKey.contains("\"allow\":true"), note: "(Cmd+Enter after it was in view gave \(laterKey))")
    _ = await js("qa.line({ type: 'failed', task: qa.state().task, reason: 'The model did not answer', detail: 'HTTP 500' }); return 0;")
    await settle(300)
    await inView("8c-panel-failure-after-a-long-answer")

    // 9. Setup at its window's height on each system (src-tauri/src/app.rs, `show_welcome`), on pages taller than it.
    await setupPage("9a-setup-windows-refused-key", platform: "windows", height: 680, open: "refused")
    await setupPage("9b-setup-mac-refused-key", platform: "mac", height: 680, open: "refused")

    // 10. Every screen in every interface language and in a long made-up one, at its window's width (src-tauri/src/app.rs).
    let listed = URL(fileURLWithPath: #filePath).appendingPathComponent("../../../src/i18n/locales.json").standardized
    let languages = (try? JSONSerialization.jsonObject(with: Data(contentsOf: listed)) as? [String: String])?.keys.sorted() ?? []
    if languages.isEmpty { failures += 1; print("[FAIL] 10: no languages in \(listed.path)") }
    for language in languages + ["long"] {
        await everyScreen("bar", language: language, width: 720, height: 900)
        await everyScreen("settings", language: language, width: 860, height: 620)
        await everyScreen("settings", language: language, width: 720, height: 520)
        await everyScreen("setup", language: language, width: 520, height: 680)
    }

    // 11. The dates in History in English, on computers set to other systems (tests/historyDates.ts).
    let wrongDates = await json("return qa.wrongDates()")
    if wrongDates != "[]" { failures += 1 }
    print("[\(wrongDates == "[]" ? "PASS" : "FAIL")] 11-history-dates: wrong \(wrongDates)")

    print("timing log:")
    for line in (await js("return qa.log") as? [String]) ?? [] { print("    \(line)") }
    print("final counts=\(await json("return window.qaCounts"))")
    print(failures == 0 ? "ALL PASS" : "\(failures) FAILED")
    exit(failures == 0 ? 0 : 1)
}

Task { @MainActor in await run() }
app.run()
