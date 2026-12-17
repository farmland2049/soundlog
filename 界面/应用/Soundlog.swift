import Cocoa
import WebKit

let appName = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Farm One Day"

let isDebug = Bundle.main.object(forInfoDictionaryKey: "SoundlogWorkspaceRole") as? String == "debug"
let bundleFolder = Bundle.main.bundleURL.deletingLastPathComponent()

func iconImage() -> NSImage {
    let image = NSImage(size: NSSize(width: 1024, height: 1024))
    image.lockFocus()
    NSColor(calibratedRed: 0.93, green: 0.95, blue: 0.90, alpha: 1).setFill()
    NSBezierPath(roundedRect: NSRect(x: 32, y: 32, width: 960, height: 960), xRadius: 220, yRadius: 220).fill()
    NSColor(calibratedRed: 0.17, green: 0.34, blue: 0.26, alpha: 1).setStroke()
    if isDebug {
        NSColor(calibratedRed: 0.17, green: 0.27, blue: 0.34, alpha: 1).setFill()
        NSBezierPath(roundedRect: NSRect(x: 32, y: 32, width: 960, height: 960), xRadius: 220, yRadius: 220).fill()
        let symbols = ">_"
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedSystemFont(ofSize: 350, weight: .semibold),
            .foregroundColor: NSColor(calibratedRed: 0.70, green: 0.86, blue: 0.80, alpha: 1)
        ]
        let size = symbols.size(withAttributes: attributes)
        symbols.draw(at: NSPoint(x: (1024 - size.width) / 2, y: (1024 - size.height) / 2), withAttributes: attributes)
        image.unlockFocus()
        return image
    }
    let heights: [CGFloat] = appName == "Soundlog" ? [150, 280, 420, 560, 350, 220, 110] : [200, 324, 458]
    for (i, height) in heights.enumerated() {
        let path = NSBezierPath()
        path.lineWidth = appName == "Soundlog" ? 44 : 94; path.lineCapStyle = .round
        let x = CGFloat(appName == "Soundlog" ? (278 + i * 78) : (340 + i * 172))
        let bottom = appName == "Soundlog" ? 512 - height / 2 : 320
        path.move(to: NSPoint(x: x, y: bottom))
        path.line(to: NSPoint(x: x, y: bottom + height)); path.stroke()
    }
    image.unlockFocus()
    return image
}

// Render the supplied square artwork as a macOS icon. Only the light scanline
// margins of this source image are outside the icon silhouette.
func packageIcon(source: URL, output: URL) throws {
    let failure = CocoaError(.fileReadCorruptFile)
    guard let bitmap = NSBitmapImageRep(data: try Data(contentsOf: source)), let artwork = bitmap.cgImage else {
        throw failure
    }
    let width = artwork.width
    let height = artwork.height
    let rgb = CGColorSpace(name: CGColorSpace.sRGB)!
    let rgba = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
    guard let shape = CGContext(data: nil, width: width, height: height,
                                bitsPerComponent: 8, bytesPerRow: width * 4, space: rgb, bitmapInfo: rgba),
          let buffer = shape.data else { throw failure }
    shape.draw(artwork, in: CGRect(x: 0, y: 0, width: width, height: height))
    let pixels = buffer.assumingMemoryBound(to: UInt8.self)
    func isBorder(_ index: Int) -> Bool {
        min(pixels[index], pixels[index + 1], pixels[index + 2]) >= 185
    }
    var left = width, right = 0, top = height, bottom = 0
    for row in 0..<height {
        let offset = row * width * 4
        var first = 0, last = width - 1
        while first < width && isBorder(offset + first * 4) { first += 1 }
        if first < width {
            while last > first && isBorder(offset + last * 4) { last -= 1 }
            pixels.advanced(by: offset + (last + 1) * 4)
                .update(repeating: 0, count: (width - last - 1) * 4)
            left = min(left, first); right = max(right, last + 1)
            top = min(top, row); bottom = max(bottom, row + 1)
        }
        pixels.advanced(by: offset).update(repeating: 0, count: first * 4)
    }

    guard right > left, bottom > top,
          let cropped = shape.makeImage()?.cropping(to: CGRect(x: left, y: top, width: right - left,
                                                                 height: bottom - top)),
          let canvas = CGContext(data: nil, width: 1024, height: 1024, bitsPerComponent: 8,
                                 bytesPerRow: 4096, space: rgb, bitmapInfo: rgba) else { throw failure }
    let scale = 900.0 / Double(max(cropped.width, cropped.height))
    let size = CGSize(width: Double(cropped.width) * scale, height: Double(cropped.height) * scale)
    canvas.interpolationQuality = .high
    canvas.draw(cropped, in: CGRect(x: (1024 - size.width) / 2, y: (1024 - size.height) / 2,
                                    width: size.width, height: size.height))
    guard let image = canvas.makeImage(),
          let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else {
        throw failure
    }
    try png.write(to: output)
}

if CommandLine.arguments.count == 4 && CommandLine.arguments[1] == "--package-icon" {
    try packageIcon(source: URL(fileURLWithPath: CommandLine.arguments[2]),
                    output: URL(fileURLWithPath: CommandLine.arguments[3]))
    exit(0)
}

if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--icon" {
    let image = iconImage()
    let rep = NSBitmapImageRep(data: image.tiffRepresentation!)!
    try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
    exit(0)
}

final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var loadingWorkbench = false
    var serviceURL: URL?
    var pendingURL: URL?
    var workbenchPath: String? {
        guard let serviceURL = serviceURL else { return nil }
        return isDebug ? serviceURL.appendingPathComponent("debug", isDirectory: true).path : serviceURL.path
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let icon = Bundle.main.url(forResource: "icon", withExtension: "png").flatMap(NSImage.init(contentsOf:))
        NSApp.applicationIconImage = icon ?? iconImage()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 850), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = appName; window.center(); window.isReleasedWhenClosed = false
        window.delegate = self
        window.minSize = NSSize(width: 720, height: 540)
        web = WKWebView(frame: window.contentView!.bounds)
        web.autoresizingMask = [.width, .height]; web.navigationDelegate = self; web.uiDelegate = self
        window.contentView!.addSubview(web)
        web.loadHTMLString("<html><body style='background:#f7f8f5;color:#45624c;font:18px -apple-system;padding:80px'>正在打开记录…</body></html>", baseURL: nil)
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        loadWorkbench()
        let menu = NSMenu(); let app = NSMenuItem(); menu.addItem(app)
        let submenu = NSMenu(); submenu.addItem(withTitle: "退出 \(appName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"); app.submenu = submenu; NSApp.mainMenu = menu
    }

    func loadWorkbench() {
        guard !loadingWorkbench else { return }
        loadingWorkbench = true
        let root = bundleFolder.deletingLastPathComponent().deletingLastPathComponent()
        DispatchQueue.global().async {
            let process = Process(); process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = [root.appendingPathComponent("scripts/launch_soundlog.py").path, "--no-open"]
            process.currentDirectoryURL = root
            let output = Pipe(); let errors = Pipe(); process.standardOutput = output; process.standardError = errors
            do {
                try process.run()
                let bytes = output.fileHandleForReading.readDataToEndOfFile(); process.waitUntilExit()
                guard process.terminationStatus == 0, let text = String(data: bytes, encoding: .utf8),
                      let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
                      url.scheme == "http", url.host == "127.0.0.1" else {
                    throw NSError(domain: "Soundlog", code: 1)
                }
                DispatchQueue.main.async {
                    self.loadingWorkbench = false
                    self.serviceURL = url
                    self.showWorkbench()
                }
            } catch {
                DispatchQueue.main.async {
                    self.loadingWorkbench = false
                    guard self.window.isVisible else { return }
                    let alert = NSAlert(); alert.messageText = "暂时无法打开 \(appName)"
                    alert.informativeText = "请重新打开应用。详细日志可在项目的调试目录查看。"; alert.runModal()
                }
            }
        }
    }
    private func showWorkbench() {
        guard let serviceURL = serviceURL, window.isVisible else { return }
        let surface = isDebug ? serviceURL.appendingPathComponent("debug", isDirectory: true) : serviceURL
        guard var parts = URLComponents(url: surface, resolvingAgainstBaseURL: false) else { return }
        // Incoming links may select a date or view. Only accept this service's origin and surface.
        let incoming = pendingURL.flatMap { address in
            address.scheme == surface.scheme && address.host == surface.host &&
            address.port == surface.port && address.path == surface.path
                ? URLComponents(url: address, resolvingAgainstBaseURL: false) : nil
        }
        pendingURL = nil
        parts.queryItems = [URLQueryItem(name: "desktop", value: "1")]
        if let date = incoming?.queryItems?.first(where: { $0.name == "date" })?.value,
           date.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) != nil {
            parts.queryItems?.append(URLQueryItem(name: "date", value: date))
        }
        parts.fragment = incoming?.fragment
        guard let url = parts.url else { return }
        let current = web.url
        let hasDestination = parts.fragment != nil || parts.queryItems?.count == 2
        if current?.port != url.port || current?.path != url.path || hasDestination && current != url {
            web.load(URLRequest(url: url))
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        pendingURL = urls.first
        if window != nil {
            window.makeKeyAndOrderFront(nil)
            if serviceURL != nil { showWorkbench() }
            else { loadWorkbench() }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true); loadWorkbench(); return true
    }

    func windowWillClose(_ notification: Notification) {
        web.stopLoading()
        web.loadHTMLString("", baseURL: nil)
    }

    private func launchOtherSurface(_ url: URL) {
        let bundle = bundleFolder.appendingPathComponent(isDebug ? "Farm One Day.app" : "Soundlog 调试后台.app")
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = true
        let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        let hasDestination = parts?.fragment != nil || parts?.queryItems?.contains(where: { $0.name == "date" }) == true
        let onOpen: (NSRunningApplication?, Error?) -> Void = { _, error in
            guard error != nil else { return }
            DispatchQueue.main.async {
                let alert = NSAlert()
                alert.messageText = isDebug ? "无法打开 Farm One Day" : "无法打开 Soundlog 调试后台"
                alert.informativeText = "请确认两个应用都位于项目的「界面 / 应用」文件夹中。"
                alert.beginSheetModal(for: self.window)
            }
        }
        if hasDestination {
            NSWorkspace.shared.open([url], withApplicationAt: bundle, configuration: configuration, completionHandler: onOpen)
        } else {
            NSWorkspace.shared.openApplication(at: bundle, configuration: configuration, completionHandler: onOpen)
        }
    }

    private func isServiceAddress(_ url: URL) -> Bool {
        guard let serviceURL = serviceURL else { return false }
        let prefix = serviceURL.path.hasSuffix("/") ? serviceURL.path : serviceURL.path + "/"
        return url.scheme == serviceURL.scheme && url.host == serviceURL.host &&
            url.port == serviceURL.port && (url.path == serviceURL.path || url.path.hasPrefix(prefix))
    }

    private func isOtherSurface(_ url: URL) -> Bool {
        guard let serviceURL = serviceURL, isServiceAddress(url) else { return false }
        let other = isDebug ? serviceURL : serviceURL.appendingPathComponent("debug", isDirectory: true)
        return url.path == other.path
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if isOtherSurface(url), navigationAction.targetFrame?.isMainFrame == true {
            decisionHandler(.cancel)
            launchOtherSurface(url)
            return
        }
        let mainFrame = navigationAction.targetFrame?.isMainFrame == true
        decisionHandler(url.scheme == "about" || (isServiceAddress(url) && (!mainFrame || url.path == workbenchPath)) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url, isServiceAddress(url) else { return nil }
        if isOtherSurface(url) { launchOtherSurface(url) }
        else { NSWorkspace.shared.open(url) }
        return nil
    }

}
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = Delegate(); app.delegate = delegate; app.run()
