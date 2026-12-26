// Prints the app and the title of each window on the screen, one per line. A title needs the Screen Recording permission.
import CoreGraphics
let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
for window in windows {
  if let title = window[kCGWindowName as String] as? String, !title.isEmpty {
    print("\(window[kCGWindowOwnerName as String] ?? ""): \(title)")
  }
}
