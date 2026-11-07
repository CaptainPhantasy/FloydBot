import AppKit
import CoreGraphics
for _ in 0..<1200 {
 let p = CGEvent(source:nil)?.location ?? .zero
 let item: [String:Any] = ["time":Date().timeIntervalSince1970,"app":NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "unknown","x":p.x,"y":p.y]
 if let b=try? JSONSerialization.data(withJSONObject:item),let s=String(data:b,encoding:.utf8){print(s);fflush(stdout)}
 Thread.sleep(forTimeInterval:0.1)
}
