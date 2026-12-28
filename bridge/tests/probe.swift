import AppKit
import ApplicationServices

let pid = Int32(CommandLine.arguments[1])!
guard let editor = NSRunningApplication(processIdentifier: pid), editor.bundleIdentifier == "com.apple.TextEdit", editor.isActive else {
    print("wrong target")
    exit(2)
}
print("active",editor.isActive, "hidden",editor.isHidden, "terminated",editor.isTerminated)
print("appkit sent",editor.hide())
func check(_ app: NSRunningApplication) {
    let deadline = Date().addingTimeInterval(0.5)
    while !app.isHidden && Date() < deadline {
        RunLoop.current.run(until: Date().addingTimeInterval(0.025))
    }
    print("hidden",app.isHidden, "active",app.isActive, "terminated",app.isTerminated)
}
check(editor)
if !editor.isHidden && editor.isActive && AXIsProcessTrusted() {
    let app = AXUIElementCreateApplication(pid)
    print("accessibility",AXUIElementSetAttributeValue(app, kAXHiddenAttribute as CFString, kCFBooleanTrue).rawValue)
    check(editor)
}
print("accessibility trusted",AXIsProcessTrusted())
exit(editor.isHidden && !editor.isTerminated ? 0 : 1)
