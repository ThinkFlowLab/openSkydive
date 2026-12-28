import CoreGraphics
import Foundation
let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as! [[String: Any]]
for row in rows where (row["kCGWindowLayer"] as? Int) == 0 {
    print(row["kCGWindowOwnerName"] ?? "", row["kCGWindowNumber"] ?? "", row["kCGWindowBounds"] ?? "")
}
