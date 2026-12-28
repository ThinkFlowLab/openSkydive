import Carbon
import Foundation

func current() -> String {
    let source = TISCopyCurrentKeyboardLayoutInputSource().takeRetainedValue()
    let identifier = TISGetInputSourceProperty(source, kTISPropertyInputSourceID)!
    return Unmanaged<CFString>.fromOpaque(identifier).takeUnretainedValue() as String
}

let environment = ProcessInfo.processInfo.environment
guard environment["GITHUB_ACTIONS"] == "true", environment["RUNNER_ENVIRONMENT"] == "github-hosted" else {
    fatalError("Layout tests require a hosted Mac")
}
if CommandLine.arguments.count == 2 {
    let identifier = CommandLine.arguments[1]
    let filter = [kTISPropertyInputSourceID as String: identifier] as CFDictionary
    let sources = TISCreateInputSourceList(filter, true).takeRetainedValue() as? [TISInputSource]
    guard let source = sources?.first, TISEnableInputSource(source) == noErr,
          TISSelectInputSource(source) == noErr, current() == identifier else {
        fatalError("Could not select " + identifier)
    }
}
print(current())
