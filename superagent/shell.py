"""Thin native desktop shell around SuperAgent's local web UI.

The UI is a normal local HTTP/SSE app so the shell is completely replaceable:

* macOS: a tiny cached Swift ``WKWebView`` app compiled on first launch with
  the system toolchain (no Python dependencies);
* any platform with ``pywebview`` installed (optional extra);
* a standalone Chromium ``--app`` window if Chromium/Chrome is available;
* as a last resort the system browser is opened (``--server-only`` is the
  explicit server mode for development).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import webbrowser

from . import __version__


SWIFT_SOURCE = r'''
import Cocoa
import WebKit

class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var webView: WKWebView!
    let homeURL: URL
    let iconPath: String
    let version: String

    // Solar light --bg, used until the page reports the theme it resolved to.
    static let solarLight = NSColor(srgbRed: 0.969, green: 0.965, blue: 0.949, alpha: 1)
    static let solarDark = NSColor(srgbRed: 0.078, green: 0.047, blue: 0.043, alpha: 1)

    init(initialURL: URL, iconPath: String, version: String) {
        self.homeURL = initialURL
        self.iconPath = iconPath
        self.version = version
        super.init()
    }

    static func color(fromHex hex: String) -> NSColor? {
        var text = hex.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.hasPrefix("#") { text.removeFirst() }
        guard text.count == 6, let value = UInt32(text, radix: 16) else { return nil }
        return NSColor(srgbRed: CGFloat((value >> 16) & 0xFF) / 255.0,
                       green: CGFloat((value >> 8) & 0xFF) / 255.0,
                       blue: CGFloat(value & 0xFF) / 255.0,
                       alpha: 1)
    }

    // The web UI posts its resolved theme so the title bar matches the app.
    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.name == "theme", let body = message.body as? [String: Any] else { return }
        let theme = (body["theme"] as? String) ?? "light"
        let dark = theme == "dark"
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        if let hex = body["background"] as? String, let colour = AppDelegate.color(fromHex: hex) {
            window.backgroundColor = colour
        } else {
            window.backgroundColor = dark ? AppDelegate.solarDark : AppDelegate.solarLight
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1360, height: 880)
        let w = min(1380, screen.width * 0.94)
        let h = min(900, screen.height * 0.94)
        let rect = NSRect(x: screen.midX - w / 2, y: screen.midY - h / 2, width: w, height: h)
        window = NSWindow(contentRect: rect,
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "SuperAgent"
        window.minSize = NSSize(width: 860, height: 560)
        // Let the window background paint the title bar, so it carries the
        // Solar palette instead of the system grey.
        window.titlebarAppearsTransparent = true
        window.backgroundColor = AppDelegate.solarLight
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "theme")
        webView = WKWebView(frame: rect, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.navigationDelegate = self
        window.contentView = webView
        window.delegate = self
        window.makeKeyAndOrderFront(nil)
        webView.load(URLRequest(url: homeURL))
        if !iconPath.isEmpty, let icon = NSImage(contentsOfFile: iconPath) {
            NSApp.applicationIconImage = icon
        }
        NSApp.activate(ignoringOtherApps: true)
        setupMenu()
    }

    func setupMenu() {
        let menu = NSMenu()
        let appItem = NSMenuItem()
        menu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "About SuperAgent",
                                   action: #selector(showAbout),
                                   keyEquivalent: ""))
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(NSMenuItem(title: "Quit SuperAgent",
                                   action: #selector(NSApplication.terminate(_:)),
                                   keyEquivalent: "q"))
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        menu.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z"))
        editMenu.addItem(NSMenuItem(title: "Redo", action: Selector(("redo:")), keyEquivalent: "Z"))
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editItem.submenu = editMenu

        let viewItem = NSMenuItem()
        menu.addItem(viewItem)
        let viewMenu = NSMenu(title: "View")
        viewMenu.addItem(NSMenuItem(title: "Reload", action: #selector(WKWebView.reload(_:)), keyEquivalent: "r"))
        viewItem.submenu = viewMenu

        NSApp.mainMenu = menu
    }

    @objc func showAbout() {
        let credits = NSAttributedString(
            string: "A local-first desktop shell for mini-code.\nSolar theme · AGPL-3.0-only",
            attributes: [.font: NSFont.systemFont(ofSize: 11),
                         .foregroundColor: NSColor.secondaryLabelColor])
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationName: "SuperAgent",
            .applicationVersion: version,
            .credits: credits,
        ])
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.terminate(nil)
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url,
           navigationAction.navigationType == .linkActivated,
           let scheme = url.scheme, (scheme == "http" || scheme == "https"),
           url.host != homeURL.host || url.port != homeURL.port {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}

let arguments = CommandLine.arguments
let target = arguments.count > 1 ? arguments[1] : "about:blank"
let iconPath = arguments.count > 2 ? arguments[2] : ""
let version = arguments.count > 3 ? arguments[3] : ""
let url = URL(string: target) ?? URL(string: "about:blank")!
let app = NSApplication.shared
let delegate = AppDelegate(initialURL: url, iconPath: iconPath, version: version)
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
'''


def _cache_dir():
    override = os.environ.get("SUPERAGENT_CACHE")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), ".cache", "superagent")


def _swiftc():
    found = shutil.which("swiftc")
    if found:
        return found
    xcrun = shutil.which("xcrun")
    if xcrun:
        try:
            out = subprocess.run([xcrun, "--find", "swiftc"],
                                 capture_output=True, text=True, timeout=10)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except Exception:
            pass
    return None


_ACTIVE_WINDOW_PID = None


def active_window_pid():
    """PID of the native window subprocess, if SuperAgent owns one."""
    return _ACTIVE_WINDOW_PID


def _icon_file(name):
    roots = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(os.path.join(meipass, "superagent", "web"))
    for root in roots:
        candidate = os.path.join(root, name)
        if os.path.isfile(candidate):
            return candidate
    return ""


def _bundled_shell_binary():
    """Return a prebuilt WKWebView shell shipped inside the app bundle."""
    if sys.platform != "darwin":
        return None
    roots = [os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "_vendor", "bin")]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.extend([
            os.path.join(meipass, "superagent", "_vendor", "bin"),
            os.path.join(meipass, "_vendor", "bin"),
        ])
    for root in roots:
        candidate = os.path.join(root, "SuperAgentShell")
        if os.path.isfile(candidate):
            if not os.access(candidate, os.X_OK):
                try:
                    os.chmod(candidate, 0o755)
                except OSError:
                    continue
            if os.access(candidate, os.X_OK):
                return candidate
    return None


def _macos_webkit_binary():
    bundled = _bundled_shell_binary()
    if bundled:
        return bundled
    swiftc = _swiftc()
    if not swiftc:
        return None
    digest = hashlib.sha1(SWIFT_SOURCE.encode("utf-8")).hexdigest()[:10]
    cache = _cache_dir()
    os.makedirs(cache, exist_ok=True)
    binary = os.path.join(cache, f"SuperAgentShell-{digest}")
    if os.path.isfile(binary) and os.access(binary, os.X_OK):
        return binary
    source = os.path.join(cache, f"SuperAgentShell-{digest}.swift")
    try:
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(SWIFT_SOURCE)
        tmp_binary = binary + f".tmp-{os.getpid()}"
        result = subprocess.run(
            [swiftc, "-O", source,
             "-framework", "Cocoa", "-framework", "WebKit",
             "-o", tmp_binary],
            capture_output=True, text=True, timeout=180)
        if result.returncode != 0:
            sys.stderr.write(
                "SuperAgent: could not build WKWebView shell: "
                + (result.stderr or "").strip()[:400] + "\n")
            return None
        os.replace(tmp_binary, binary)
        return binary
    except Exception as exc:
        sys.stderr.write(f"SuperAgent: WKWebView shell build failed: {exc}\n")
        return None


def _launch_pywebview(url):
    try:
        import webview  # type: ignore
    except Exception:
        return None
    try:
        webview.create_window("SuperAgent", url, width=1380, height=900,
                              min_size=(860, 560))
        webview.start()
        return 0
    except Exception as exc:
        sys.stderr.write(f"SuperAgent: pywebview failed: {exc}\n")
        return None


def _chromium_binary():
    for name in ("chromium", "chromium-browser", "google-chrome",
                 "google-chrome-stable", "brave-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    mac_paths = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for candidate in mac_paths:
        if os.path.isfile(candidate):
            return candidate
    return None


def _launch_chromium_app(url):
    binary = _chromium_binary()
    if not binary:
        return None
    profile = os.path.join(_cache_dir(), "chromium-profile")
    os.makedirs(profile, exist_ok=True)
    global _ACTIVE_WINDOW_PID
    try:
        process = subprocess.Popen([
            binary,
            f"--app={url}",
            "--window-size=1380,900",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
        ])
        _ACTIVE_WINDOW_PID = process.pid
        try:
            return process.wait()
        except KeyboardInterrupt:
            process.terminate()
            return 0
        finally:
            _ACTIVE_WINDOW_PID = None
    except Exception:
        return None


def launch_window(url, mode=None):
    """Open *url* in a native window; returns a process exit code."""
    mode = (mode or os.environ.get("SUPERAGENT_SHELL") or "auto").lower()
    if mode == "none":
        return None
    if mode in ("auto", "webkit") and sys.platform == "darwin":
        binary = _macos_webkit_binary()
        if binary:
            global _ACTIVE_WINDOW_PID
            icon_path = _icon_file("icon.png")
            # Positional: url, icon path, version. The icon argument is always
            # present (possibly empty) so the version cannot shift into it.
            command = [binary, url, icon_path or "", __version__]
            try:
                process = subprocess.Popen(command)
                _ACTIVE_WINDOW_PID = process.pid
                try:
                    return process.wait()
                except KeyboardInterrupt:
                    process.terminate()
                    return 0
                finally:
                    _ACTIVE_WINDOW_PID = None
            except Exception as exc:
                sys.stderr.write(
                    f"SuperAgent: native shell failed ({exc}); falling back\n")
    if mode in ("auto", "pywebview"):
        code = _launch_pywebview(url)
        if code is not None:
            return code
    if mode in ("auto", "chromium"):
        code = _launch_chromium_app(url)
        if code is not None:
            return code
    if mode in ("auto", "browser"):
        try:
            webbrowser.open(url)
            return None
        except Exception:
            return None
    return None
