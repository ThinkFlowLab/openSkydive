import AppKit

func hideApp(_ args: [String]) -> Bool {
    guard args.count == 5, let pid = pid_t(args[2]), pid > 0,
          let app = NSRunningApplication(processIdentifier: pid),
          app.bundleIdentifier == args[3], app.bundleURL?.path == args[4], !app.isTerminated
    else { return false }
    if app.isHidden { return true }
    // AppKit can return false even when the app becomes hidden on the next run loop.
    _ = app.hide()
    let deadline = ProcessInfo.processInfo.systemUptime + 0.5
    while !app.isHidden && !app.isTerminated && ProcessInfo.processInfo.systemUptime < deadline {
        RunLoop.current.run(until: Date().addingTimeInterval(0.025))
    }
    return app.isHidden && !app.isTerminated
}
