// Draws the AgentRoom icon (white rounded square, three agent dots) to a 1024px PNG.
import Cocoa

let size: CGFloat = 1024
let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon_1024.png"
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                           bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

let inset: CGFloat = 100
let card = NSRect(x: inset, y: inset, width: size - inset * 2, height: size - inset * 2)
let shadow = NSShadow()
shadow.shadowColor = NSColor.black.withAlphaComponent(0.18)
shadow.shadowBlurRadius = 30
shadow.shadowOffset = NSSize(width: 0, height: -12)
shadow.set()
NSColor.white.setFill()
NSBezierPath(roundedRect: card, xRadius: 185, yRadius: 185).fill()
NSShadow().set()

func hex(_ v: UInt32) -> NSColor {
    NSColor(red: CGFloat((v >> 16) & 0xff) / 255, green: CGFloat((v >> 8) & 0xff) / 255, blue: CGFloat(v & 0xff) / 255, alpha: 1)
}
let colors: [UInt32] = [0xD97757, 0x7C5CFF, 0x1A73E8]
let r: CGFloat = 92
let gap: CGFloat = 52
let total = r * 2 * 3 + gap * 2
var x = (size - total) / 2
for c in colors {
    hex(c).setFill()
    NSBezierPath(ovalIn: NSRect(x: x, y: size / 2 - r, width: r * 2, height: r * 2)).fill()
    x += r * 2 + gap
}
NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
