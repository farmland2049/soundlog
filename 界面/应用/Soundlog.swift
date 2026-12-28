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
    private var serviceProbeRunning = false
    private var connectionTimer: Timer?
    private lazy var connectionSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 4
        config.timeoutIntervalForResource = 5
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.connectionProxyDictionary = [:]
        return URLSession(configuration: config)
    }()
    var pendingURL: URL?
    var workbenchPath: String? {
        guard let serviceURL = serviceURL else { return nil }
        return isDebug ? serviceURL.appendingPathComponent("debug", isDirectory: true).path : serviceURL.path
    }

    private func launchSplashHTML(retrying: Bool = false) -> String {
        if isDebug {
            return "<html><body style='margin:0;height:100vh;display:grid;place-items:center;background:#1a2733;color:#b2dcd0;font:16px -apple-system'>正在打开调试后台…</body></html>"
        }
        return """
        <!doctype html>
        <html lang="zh-CN">
        <head><meta charset="utf-8"><style>
        *{box-sizing:border-box;margin:0;padding:0}
        html,body{height:100%;background:#1b233a;color:#f5efe4;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;overflow:hidden}
        body{display:grid;place-items:center;background:radial-gradient(circle at 50% 38%,#273356 0%,#1b233a 58%,#141b2d 100%)}
        .splash{display:flex;flex-direction:column;align-items:center;gap:18px;animation:fadeIn .55s ease both}
        svg{width:136px;height:136px;border-radius:30px;box-shadow:0 22px 54px rgba(8,12,24,.5),0 0 0 1px rgba(241,199,101,.22)}
        .star{transform-box:fill-box;transform-origin:center;animation:twinkle 2.8s ease-in-out infinite}
        .star.d2{animation-delay:.7s}.star.d3{animation-delay:1.4s}
        .sprout{transform-box:fill-box;transform-origin:50% 100%;animation:sway 3.2s ease-in-out infinite}
        h1{font-family:"Songti SC","STSong",Georgia,serif;font-size:24px;font-weight:600;letter-spacing:.04em;color:#f8f2e6}
        p{font-size:13px;letter-spacing:.14em;color:rgba(241,199,101,.78)}
        @keyframes twinkle{0%,100%{opacity:.65;transform:scale(.9)}50%{opacity:1;transform:scale(1.12)}}
        @keyframes sway{0%,100%{transform:rotate(-2deg)}50%{transform:rotate(2.5deg)}}
        @keyframes fadeIn{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
        </style></head>
        <body><div class="splash">
          <svg viewBox="0 0 256 256" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
            <rect width="256" height="256" rx="54" fill="#1b233a"/>
            <path d="M58 76 L84 54 M58 76 L103 72 L155 57 L191 64 L206 98 L196 116 L165 125 L132 120 M191 64 L151 93 L165 125" stroke="#d8ad56" stroke-width="1.6" stroke-linecap="round" fill="none" opacity=".72"/>
            <path class="star" d="M58 64 L61 73 L70 76 L61 79 L58 88 L55 79 L46 76 L55 73 Z" fill="#f2c96b"/>
            <path class="star d2" d="M191 50 L195 60 L205 64 L195 68 L191 78 L187 68 L177 64 L187 60 Z" fill="#f2c96b"/>
            <path class="star d3" d="M165 113 L168 121 L176 125 L168 129 L165 137 L162 129 L154 125 L162 121 Z" fill="#f2c96b"/>
            <path d="M0 176 Q74 164 136 188 L136 256 L0 256 Z" fill="#b06144"/>
            <path d="M90 186 Q172 152 256 164 L256 256 L90 256 Z" fill="#7d4635"/>
            <path d="M0 206 L256 206 L256 256 L0 256 Z" fill="#4c2d22"/>
            <g class="sprout">
              <path d="M166 208 C166 194 166 188 166 182" stroke="#f2c96b" stroke-width="4" stroke-linecap="round"/>
              <path d="M166 196 C152 192 146 182 147 174 C157 175 164 182 166 192 Z" fill="#f2c96b"/>
              <path d="M166 192 C178 186 187 177 186 168 C175 170 168 178 166 188 Z" fill="#f2c96b"/>
            </g>
            <path class="star d2" d="M166 149 L169 157 L177 160 L169 163 L166 171 L163 163 L155 160 L163 157 Z" fill="#f8d884"/>
          </svg>
          <h1>Farm One Day</h1>
          <p>\(retrying ? "本机后台暂时无法启动，正在自动重试…" : "锄禾一日 · 正在打开每日简报…")</p>
        </div></body></html>
        """
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let icon = Bundle.main.url(forResource: "icon", withExtension: "png").flatMap(NSImage.init(contentsOf:))
        NSApp.applicationIconImage = icon ?? iconImage()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 850), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = appName; window.center(); window.isReleasedWhenClosed = false
        window.backgroundColor = isDebug
            ? NSColor(calibratedRed: 0.10, green: 0.15, blue: 0.20, alpha: 1)
            : NSColor(calibratedRed: 0.106, green: 0.137, blue: 0.227, alpha: 1)
        window.delegate = self
        window.minSize = NSSize(width: 720, height: 540)
        web = WKWebView(frame: window.contentView!.bounds)
        web.setValue(false, forKey: "drawsBackground")
        web.autoresizingMask = [.width, .height]; web.navigationDelegate = self; web.uiDelegate = self
        window.contentView!.addSubview(web)
        web.loadHTMLString(launchSplashHTML(), baseURL: nil)
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        loadWorkbench()
        buildMainMenu()
        connectionTimer = Timer.scheduledTimer(withTimeInterval: 25, repeats: true) { [weak self] _ in
            self?.checkWorkbenchConnection()
        }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        checkWorkbenchConnection()
    }

    private func checkWorkbenchConnection(onHealthy: (() -> Void)? = nil) {
        guard window?.isVisible == true, !loadingWorkbench else { return }
        guard let address = serviceURL else { loadWorkbench(); return }
        guard !serviceProbeRunning else { return }
        serviceProbeRunning = true
        let health = address.appendingPathComponent("api/health")
        connectionSession.dataTask(with: health) { [weak self] _, response, error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.serviceProbeRunning = false
                guard self.window.isVisible, self.serviceURL == address else { return }
                if error == nil, (response as? HTTPURLResponse)?.statusCode == 200 {
                    onHealthy?()
                } else {
                    self.loadWorkbench()
                }
            }
        }.resume()
    }

    private func buildMainMenu() {
        let menu = NSMenu()

        let appItem = NSMenuItem()
        menu.addItem(appItem)
        let appSubmenu = NSMenu()
        if !isDebug {
            let settingsItem = NSMenuItem(title: "设置…", action: #selector(openSettings(_:)), keyEquivalent: ",")
            settingsItem.target = self
            appSubmenu.addItem(settingsItem)
            appSubmenu.addItem(.separator())
        }
        appSubmenu.addItem(withTitle: "退出 \(appName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appSubmenu

        let editItem = NSMenuItem()
        menu.addItem(editItem)
        let editSubmenu = NSMenu(title: "编辑")
        editSubmenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editSubmenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editSubmenu.addItem(.separator())
        editSubmenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editSubmenu.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editSubmenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editSubmenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editSubmenu

        let viewItem = NSMenuItem()
        menu.addItem(viewItem)
        let viewSubmenu = NSMenu(title: "视图")
        let refreshItem = NSMenuItem(title: "刷新", action: #selector(refreshWorkbench(_:)), keyEquivalent: "r")
        refreshItem.target = self
        viewSubmenu.addItem(refreshItem)
        if !isDebug {
            let sidebarItem = NSMenuItem(title: "切换左侧导航栏", action: #selector(toggleSidebar(_:)), keyEquivalent: "\\")
            sidebarItem.target = self
            viewSubmenu.addItem(sidebarItem)
        }
        viewItem.submenu = viewSubmenu

        NSApp.mainMenu = menu
    }

    @objc func openSettings(_ sender: Any?) {
        guard !isDebug else { return }
        window.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("window.fod?.settings?.('soundlog')", completionHandler: nil)
    }

    @objc func refreshWorkbench(_ sender: Any?) {
        window.makeKeyAndOrderFront(nil)
        checkWorkbenchConnection { [weak self] in
            self?.web.evaluateJavaScript("window.fod?.refresh ? window.fod.refresh() : location.reload()", completionHandler: nil)
        }
    }

    @objc func toggleSidebar(_ sender: Any?) {
        guard !isDebug else { return }
        window.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("window.fod?.toggleSidebar?.()", completionHandler: nil)
    }

    func loadWorkbench() {
        guard !loadingWorkbench else { return }
        loadingWorkbench = true
        let root = bundleFolder.deletingLastPathComponent().deletingLastPathComponent()
        DispatchQueue.global().async {
            let process = Process(); process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = [root.appendingPathComponent("scripts/launch_soundlog.py").path, "--no-open"]
            process.currentDirectoryURL = root
            let output = Pipe()
            process.standardOutput = output
            process.standardError = output
            do {
                try process.run()
                let bytes = output.fileHandleForReading.readDataToEndOfFile(); process.waitUntilExit()
                let text = String(decoding: bytes, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                guard process.terminationStatus == 0 else {
                    let detail = text.replacingOccurrences(of: #"http://127\.0\.0\.1:[0-9]+/[^\s]*"#,
                                                           with: "[本机服务地址]", options: .regularExpression)
                    throw NSError(domain: "Soundlog", code: Int(process.terminationStatus),
                                  userInfo: [NSLocalizedDescriptionKey: String(detail.suffix(1200))])
                }
                guard let address = text.components(separatedBy: .newlines).last,
                      let url = URL(string: address), url.scheme == "http", url.host == "127.0.0.1" else {
                    throw NSError(domain: "Soundlog", code: 1,
                                  userInfo: [NSLocalizedDescriptionKey: "后台未返回有效的本机地址"])
                }
                DispatchQueue.main.async {
                    self.loadingWorkbench = false
                    self.serviceURL = url
                    self.showWorkbench(forceReload: true)
                }
            } catch {
                NSLog("FOD 本机后台启动失败。%@", error.localizedDescription)
                DispatchQueue.main.async {
                    self.loadingWorkbench = false
                    self.serviceURL = nil
                    guard self.window.isVisible else { return }
                    self.web.loadHTMLString(self.launchSplashHTML(retrying: true), baseURL: nil)
                }
            }
        }
    }
    private func showWorkbench(forceReload: Bool = false) {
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
        if forceReload || current?.port != url.port || current?.path != url.path || hasDestination && current != url {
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

    private func openInspectInApp(_ url: URL) {
        let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        let rawRoute = parts?.fragment ?? "home"
        let route = rawRoute.range(of: #"^[a-z]+$"#, options: .regularExpression) != nil ? rawRoute : "home"
        let rawDate = parts?.queryItems?.first(where: { $0.name == "date" })?.value ?? ""
        let date = rawDate.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) != nil ? rawDate : ""
        window.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("window.fod?.openInspect?.({route:'\(route)',date:'\(date)'})", completionHandler: nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if isOtherSurface(url), navigationAction.targetFrame?.isMainFrame == true {
            decisionHandler(.cancel)
            if isDebug { launchOtherSurface(url) }
            else { openInspectInApp(url) }
            return
        }
        let mainFrame = navigationAction.targetFrame?.isMainFrame == true
        decisionHandler(url.scheme == "about" || (isServiceAddress(url) && (!mainFrame || url.path == workbenchPath)) ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url, isServiceAddress(url) else { return nil }
        if isOtherSurface(url) {
            if isDebug { launchOtherSurface(url) }
            else { openInspectInApp(url) }
        }
        else { NSWorkspace.shared.open(url) }
        return nil
    }

}
let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = Delegate(); app.delegate = delegate; app.run()
