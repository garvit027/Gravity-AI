import Cocoa
import WebKit
import Speech
import AVFoundation
import ApplicationServices
import Carbon
import UserNotifications
import ServiceManagement

final class AppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate,
    WKUIDelegate, SFSpeechRecognizerDelegate, NSSpeechSynthesizerDelegate {

    private var window: NSWindow!
    private var webView: WKWebView!
    private var server: Process?
    private var logHandle: FileHandle?
    private var port: Int = 8765
    private var healthTries = 0
    private var didLoad = false
    private let bridgeToken = UUID().uuidString
    private var permissionTimer: Timer?
    private var lastPermissionPayload = ""
    private var notificationsAuthorized = false

    // MARK: - Menu bar + global hotkey + wake word

    private var statusItem: NSStatusItem?
    private var menuBarMode = false
    private var registeredHotkey = ""
    private var suspendedHotkey = ""
    private var hotKeyRef: EventHotKeyRef?
    private var hotKeyEventHandler: EventHandlerRef?
    private var wakeWordListening = false
    private var settingsSyncTimer: Timer?
    private var loginApprovalNotified = false
    private let defaultHotkey: UInt32 = 49   // VK_SPACE

    private static let speechUnavailableMessage =
        "Speech recognition is unavailable because Siri & Dictation is off. Click “Enable voice input” in Settings → macOS permissions, or switch Settings → Voice in → Listening engine to “My connected account” to bypass Siri entirely."

    private let speechRecognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var networkSpeechRetry = false
    private let audioEngine = AVAudioEngine()
    private var isStopping = false
    private let synthesizer = NSSpeechSynthesizer()

    // Server-backed listening: record locally, then use the user's own key.
    // This path never touches SFSpeechRecognizer and does not need Siri.
    private var voiceInputMode = "account"
    private var transcriptionProvider = "auto"

    /// Legacy installs may still store "key"; both mean server-backed listening.
    private var usesAccountListening: Bool {
        voiceInputMode == "account" || voiceInputMode == "key"
    }
    private var transcriptionModel = ""
    private let keyAudioEngine = AVAudioEngine()
    private var keyAudioFile: AVAudioFile?
    private var keyRecordingURL: URL?
    private var keyRecordingTimer: Timer?
    private var keySpeechDetected = false
    private var keyLastVoiceAt = Date.distantPast
    private var keyRecordingStartedAt = Date()
    private var wakeModeNoticeShown = false

    private var dataDirectory: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return base.appendingPathComponent("Gravity AI", isDirectory: true)
    }

    // MARK: - Lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        let defaults = UserDefaults.standard
        // Gravity is an agent by default: the engine, schedulers and screen
        // watch keep running with no Dock icon or visible window. Set
        // gravity.start_visible to "on" only if you explicitly want a window.
        menuBarMode = defaults.string(forKey: "gravity.start_visible") != "on"
        NSApp.setActivationPolicy(menuBarMode ? .accessory : .regular)
        buildMenu()
        buildWindow()
        startServer()
        waitForServer()
        synthesizer.delegate = self
        refreshNotificationStatus()
        permissionTimer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
            self?.publishPermissions()
        }
        if let permissionTimer {
            RunLoop.main.add(permissionTimer, forMode: .common)
        }
        registerGlobalHotkey(defaults.string(forKey: "gravity.global_hotkey") ?? "cmd+shift+space")
        // The status item is always present in background mode; it is the way
        // back to the UI when no Dock icon exists.
        buildStatusItem()
        if menuBarMode {
            window.orderOut(nil)
        } else {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        settingsSyncTimer = Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            self?.syncNativeSettings()
        }
        if let settingsSyncTimer {
            RunLoop.main.add(settingsSyncTimer, forMode: .common)
        }
        syncNativeSettings()
        if defaults.bool(forKey: "gravity.wake_word_enabled") && defaults.bool(forKey: "gravity.always_listening") {
            wakeWordListening = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 3.0) { [weak self] in
                self?.startRecognition()
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) {
            if !defaults.bool(forKey: "gravity.permissionsPrompted") {
                defaults.set(true, forKey: "gravity.permissionsPrompted")
                self.requestPermission("microphone", openSettings: false)
                self.requestPermission("accessibility", openSettings: false)
                self.requestPermission("screen", openSettings: false)
            }
        }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        // The user often grants a permission in System Settings and comes back.
        publishPermissions(force: true)
        refreshNotificationStatus()
    }

    // Closing the window must never kill the assistant: routines, reminders,
    // the bridge and the screen watch all live in the background process.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationWillTerminate(_ notification: Notification) {
        permissionTimer?.invalidate()
        settingsSyncTimer?.invalidate()
        stopRecognition()
        if let hotKeyRef {
            UnregisterEventHotKey(hotKeyRef)
        }
        if let hotKeyEventHandler {
            RemoveEventHandler(hotKeyEventHandler)
        }
        if let server, server.isRunning { server.terminate() }
        try? logHandle?.close()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { window.makeKeyAndOrderFront(nil) }
        return true
    }

    // MARK: - Menu

    private func buildMenu() {
        let main = NSMenu()

        let appItem = NSMenuItem()
        main.addItem(appItem)
        let appMenu = NSMenu()
        appItem.submenu = appMenu
        appMenu.addItem(withTitle: "About Gravity AI", action: #selector(about), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Enable Voice Input…", action: #selector(enableVoiceInputMenu), keyEquivalent: "v")
        appMenu.addItem(withTitle: "Grant macOS Permissions…", action: #selector(grantPermissionsMenu), keyEquivalent: "p")
        appMenu.addItem(withTitle: "Reset macOS Permission Grants…", action: #selector(resetPermissionsMenu), keyEquivalent: "")
        appMenu.addItem(withTitle: "Reveal Gravity AI in Finder", action: #selector(revealAppMenu), keyEquivalent: "")
        appMenu.addItem(withTitle: "Open Data Folder", action: #selector(openDataFolder), keyEquivalent: "")
        appMenu.addItem(withTitle: "Open OAuth Credentials (.env)…", action: #selector(openOAuthEnvMenu), keyEquivalent: "")
        appMenu.addItem(withTitle: "Open Server Log", action: #selector(openServerLog), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Gravity AI", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Gravity AI", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let editItem = NSMenuItem()
        main.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editItem.submenu = editMenu
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let viewItem = NSMenuItem()
        main.addItem(viewItem)
        let viewMenu = NSMenu(title: "View")
        viewItem.submenu = viewMenu
        viewMenu.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        viewMenu.addItem(withTitle: "Command Center", action: #selector(goHome), keyEquivalent: "1")

        let windowItem = NSMenuItem()
        main.addItem(windowItem)
        let windowMenu = NSMenu(title: "Window")
        windowItem.submenu = windowMenu
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.miniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        NSApp.windowsMenu = windowMenu

        NSApp.mainMenu = main
    }

    // MARK: - Window

    private func buildWindow() {
        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.websiteDataStore = .default()
        config.userContentController.add(self, name: "gravity")

        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.setValue(false, forKey: "drawsBackground")
        if #available(macOS 13.3, *) { webView.isInspectable = true }

        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1360, height: 920),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Gravity AI"
        window.minSize = NSSize(width: 980, height: 700)
        window.contentView = webView
        window.center()
        // Creating the window must not show it. Visibility is an explicit user
        // action (status item, global hotkey or Dock reopen).
    }

    // MARK: - Backend

    private func findPort() -> Int {
        for candidate in 8765...8795 {
            let fd = socket(AF_INET, SOCK_STREAM, 0)
            if fd < 0 { continue }
            var addr = sockaddr_in()
            addr.sin_family = sa_family_t(AF_INET)
            addr.sin_port = in_port_t(UInt16(candidate).bigEndian)
            addr.sin_addr.s_addr = inet_addr("0.0.0.0")
            var yes: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
            let result = withUnsafePointer(to: &addr) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
            close(fd)
            if result == 0 { return candidate }
        }
        return 8765
    }

    /// Create a commented credentials file the first time the app runs. The
    /// server reads this file because Finder launch inherits no shell env.
    private func ensureOAuthEnvFile() {
        let fm = FileManager.default
        try? fm.createDirectory(at: dataDirectory, withIntermediateDirectories: true)
        let file = dataDirectory.appendingPathComponent(".env")
        guard !fm.fileExists(atPath: file.path) else { return }
        let template = """
        # Gravity AI local credentials
        #
        # Google OAuth client (Google Cloud Console -> APIs & Services -> Credentials)
        # Create an OAuth client of type "Web application" and add these exact
        # authorized redirect URIs:
        #   http://127.0.0.1:\(port)/api/connections/callback/google_workspace
        #   http://127.0.0.1:\(port)/api/connections/callback/google_cloud
        #
        # Fill in the values below, then quit and reopen Gravity AI.
        # This file is readable only by your macOS account.

        GRAVITY_GOOGLE_CLIENT_ID=
        GRAVITY_GOOGLE_CLIENT_SECRET=
        GRAVITY_GOOGLE_CLOUD_PROJECT=

        # Optional: point at a downloaded OAuth client JSON instead.
        # GRAVITY_GOOGLE_CREDENTIALS=/Users/you/Downloads/client_secret.json

        """
        do {
            try template.write(to: file, atomically: true, encoding: .utf8)
            try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        } catch {
            // The server still works with environment variables; don't block launch.
        }
    }

    private func startServer() {
        guard let resources = Bundle.main.resourceURL else { return }
        let appRoot = resources.appendingPathComponent("app", isDirectory: true)
        let venvPython = resources.appendingPathComponent("venv/bin/python")
        let python = FileManager.default.isExecutableFile(atPath: venvPython.path) ? venvPython.path : "/usr/bin/python3"
        port = findPort()
        ensureOAuthEnvFile()

        let fm = FileManager.default
        try? fm.createDirectory(at: dataDirectory, withIntermediateDirectories: true)
        let logURL = dataDirectory.appendingPathComponent("server.log")
        if !fm.fileExists(atPath: logURL.path) { fm.createFile(atPath: logURL.path, contents: nil) }
        logHandle = try? FileHandle(forWritingTo: logURL)
        _ = try? logHandle?.seekToEnd()

        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["server.py", "--host", "0.0.0.0", "--port", "\(port)"]
        process.currentDirectoryURL = appRoot
        var env = ProcessInfo.processInfo.environment
        env["GRAVITY_DATA_DIR"] = dataDirectory.path
        env["GRAVITY_PARENT_PID"] = String(ProcessInfo.processInfo.processIdentifier)
        env["GRAVITY_BRIDGE_TOKEN"] = bridgeToken
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = env
        if let logHandle {
            process.standardOutput = logHandle
            process.standardError = logHandle
        }
        do {
            try process.run()
            server = process
        } catch {
            presentError("Could not start the Gravity engine", detail: error.localizedDescription)
        }
    }

    private func waitForServer() {
        healthTries += 1
        guard healthTries < 200 else {
            presentError("Gravity engine did not start", detail: "Open the server log from the app menu to see why.")
            return
        }
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else { return }
        URLSession.shared.dataTask(with: url) { data, _, _ in
            if let data,
               let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               object["ok"] as? Bool == true {
                DispatchQueue.main.async { self.loadUI() }
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self.waitForServer() }
            }
        }.resume()
    }

    private func loadUI() {
        guard !didLoad else { return }
        didLoad = true
        if let url = URL(string: "http://127.0.0.1:\(port)/") {
            webView.load(URLRequest(url: url))
        }
        syncNativeSettings()
    }

    /// Web settings are authoritative. The native shell polls them so toggles
    /// in Settings → Voice actually change the background listener and hotkey.
    private func syncNativeSettings() {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/native/config") else { return }
        var request = URLRequest(url: url)
        request.setValue(bridgeToken, forHTTPHeaderField: "x-gravity-bridge")
        URLSession.shared.dataTask(with: request) { data, _, _ in
            guard let data,
                  let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
            DispatchQueue.main.async {
                let mode = object["voice_input_mode"] as? String ?? "account"
                if mode != self.voiceInputMode {
                    if mode == "key" || mode == "account" {
                        self.stopRecognition()
                    } else if self.keyAudioEngine.isRunning {
                        self.stopKeyRecording()
                    }
                    self.voiceInputMode = mode
                }
                self.transcriptionProvider = object["transcription_provider"] as? String ?? "auto"
                self.transcriptionModel = object["transcription_model"] as? String ?? ""

                let wakeEnabled = object["wake_word_enabled"] as? String ?? "on"
                let always = object["always_listening"] as? String ?? "off"
                let shouldListen = wakeEnabled != "off" && (always == "on" || always == "true")
                self.setWakeListening(shouldListen)
                if let hotkey = object["global_hotkey"] as? String, !hotkey.isEmpty {
                    self.registerGlobalHotkey(hotkey)
                }
                let startLogin = object["start_at_login"] as? String ?? "off"
                self.updateLoginItem(startLogin == "on" || startLogin == "true")
            }
        }.resume()
    }

    /// Start-at-login uses Apple's supported SMAppService API. macOS requires
    /// the person to approve the helper once in Login Items & Extensions; we
    /// surface that honestly instead of claiming it is already enabled.
    private func updateLoginItem(_ enabled: Bool) {
        guard #available(macOS 13.0, *) else { return }
        let service = SMAppService.mainApp
        guard enabled else {
            if service.status == .enabled {
                try? service.unregister()
            }
            loginApprovalNotified = false
            return
        }
        guard service.status == .notRegistered else {
            if service.status == .requiresApproval && !loginApprovalNotified {
                loginApprovalNotified = true
                sendError("To start Gravity at login, approve it in System Settings → General → Login Items & Extensions.")
            }
            return
        }
        do {
            try service.register()
            if service.status == .requiresApproval {
                loginApprovalNotified = true
                sendError("Approve Gravity in System Settings → General → Login Items & Extensions to start at login.")
            }
        } catch {
            print("[gravity] Could not register login item: \(error.localizedDescription)")
        }
    }

    // MARK: - WebKit

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        window.title = "Gravity AI"
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url,
           navigationAction.navigationType == .linkActivated,
           let host = url.host, host != "127.0.0.1", host != "localhost" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "Gravity AI"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "Gravity AI"
        alert.informativeText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    // MARK: - JS bridge

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "gravity",
              let body = message.body as? [String: Any],
              let action = body["action"] as? String else { return }

        switch action {
        case "startListening":
            startListening()
        case "stopListening":
            stopListening()
        case "setWakeWord":
            setWakeListening(body["enabled"] as? Bool ?? true)
        case "setHandsFree":
            setWakeListening(body["enabled"] as? Bool ?? false)
        case "setHotkey":
            if let spec = body["spec"] as? String, !spec.isEmpty {
                registerGlobalHotkey(spec)
                UserDefaults.standard.set(spec, forKey: "gravity.global_hotkey")
            }
        case "suspendHotkey":
            // While the Settings page is capturing keys, the registered global
            // shortcut must not fire and start listening or change the window.
            suspendedHotkey = registeredHotkey
            unregisterHotkey()
        case "resumeHotkey":
            let spec = body["spec"] as? String ?? suspendedHotkey
            registeredHotkey = ""
            registerGlobalHotkey(spec.isEmpty
                ? (UserDefaults.standard.string(forKey: "gravity.global_hotkey") ?? "cmd+shift+space")
                : spec)
            suspendedHotkey = ""
        case "speak":
            let text = body["text"] as? String ?? ""
            speakNative(text, voice: body["voice"] as? String ?? "", wordsPerMinute: body["rate"] as? Int ?? 180)
        case "stopSpeaking":
            synthesizer.stopSpeaking()
        case "openPermission":
            let pane = body["pane"] as? String ?? "accessibility"
            requestPermission(pane, openSettings: true)
        case "requestPermission":
            let pane = body["pane"] as? String ?? "accessibility"
            requestPermission(pane, openSettings: true)
        case "getPermissions":
            publishPermissions(force: true)
        case "resetPermissions":
            resetPermissionGrants()
        case "enableDictation":
            enableDictation()
        case "revealApp":
            revealAppInFinder()
        case "openExternal":
            // OAuth must happen in the system browser. Google and OpenAI both
            // reject embedded webviews, and cookies/Safari profiles belong to
            // the real browser.
            if let raw = body["url"] as? String,
               let url = URL(string: raw),
               let scheme = url.scheme?.lowercased(),
               scheme == "https" || scheme == "http" {
                NSWorkspace.shared.open(url)
            }
        case "openOAuthEnv":
            openOAuthEnvMenu()
        default:
            break
        }
    }

    private func callJS(_ script: String) {
        DispatchQueue.main.async {
            self.webView?.evaluateJavaScript(script, completionHandler: nil)
        }
    }

    private func jsString(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value], options: []),
              let wrapper = String(data: data, encoding: .utf8) else { return "\"\"" }
        return String(wrapper.dropFirst().dropLast())
    }

    private func sendTranscript(_ text: String, final: Bool) {
        callJS("window.GravityNative && window.GravityNative.onTranscript(\(jsString(text)), \(final ? "true" : "false"))")
    }

    private func sendError(_ text: String) {
        callJS("window.GravityNative && window.GravityNative.onError(\(jsString(text)))")
    }

    private func sendVoiceStatus(_ active: Bool, _ message: String) {
        callJS("window.GravityNative && window.GravityNative.onVoiceStatus(\(active ? "true" : "false"), \(jsString(message)))")
    }

    // MARK: - Speech in

    /// The hotkey, orb and menu item all land here. “My connected account”
    /// records locally and uploads the clip; Apple mode keeps the Siri path.
    private func startListening() {
        if usesAccountListening {
            startKeyRecording()
        } else {
            startRecognition()
        }
    }

    private func stopListening() {
        if keyAudioEngine.isRunning {
            stopKeyRecording()
        } else {
            stopRecognition()
        }
    }

    private func setWakeListening(_ enabled: Bool) {
        if enabled && usesAccountListening {
            wakeWordListening = false
            if !wakeModeNoticeShown {
                wakeModeNoticeShown = true
                sendVoiceStatus(false,
                    "Hands-free uses Apple speech. Switch Listening engine back to Apple Dictation to use it, or leave it off and tap to talk with your connected account.")
            }
            return
        }
        wakeWordListening = enabled
        if enabled { startRecognition() } else { stopRecognition() }
    }

    private func requestVoicePermissions() {
        AVCaptureDevice.requestAccess(for: .audio) { _ in self.publishPermissions(force: true) }
        SFSpeechRecognizer.requestAuthorization { _ in self.publishPermissions(force: true) }
    }

    /// One public-facing switch for the two separate macOS layers Gravity needs:
    /// the system-wide Siri/Dictation toggle and this app's Microphone/Speech
    /// Recognition grants. Everything is local; no account or admin password.
    private func enableDictation() {
        let writes = [
            ["write", "com.apple.speech.recognition.AppleSpeechRecognition.prefs",
             "DictationIMMasterDictationEnabled", "-bool", "true"],
            ["write", "com.apple.assistant.support", "Dictation Enabled", "-bool", "true"],
        ]
        for arguments in writes {
            let result = runDefaults(arguments)
            guard result.ok else {
                let detail = result.detail.isEmpty ? "macOS denied the change" : result.detail
                sendVoiceSetup(false,
                               "Could not turn on Dictation automatically: \(detail). Opening the correct Settings pane.")
                openSettingsPane("dictation")
                publishPermissions(force: true)
                return
            }
        }

        AVCaptureDevice.requestAccess(for: .audio) { _ in
            SFSpeechRecognizer.requestAuthorization { _ in
                DispatchQueue.main.async {
                    self.publishPermissions(force: true)
                    let dictation = self.dictationEnabled()
                    let mic = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
                    let speech = SFSpeechRecognizer.authorizationStatus() == .authorized
                    if dictation && mic && speech {
                        self.sendVoiceSetup(true,
                            "Voice input is enabled. Press ⌘⇧Space and speak. If macOS still says “Siri Unavailable”, quit and reopen Gravity AI once.")
                    } else {
                        self.sendVoiceSetup(false,
                            "Dictation was enabled, but Gravity still needs voice access. Approve the macOS prompts or use the highlighted permission rows.")
                        if !mic { self.openSettingsPane("microphone") }
                        else if !speech { self.openSettingsPane("speech_recognition") }
                        else { self.openSettingsPane("dictation") }
                    }
                }
            }
        }
    }

    private func runDefaults(_ arguments: [String]) -> (ok: Bool, detail: String) {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/defaults")
        task.arguments = arguments
        let errorPipe = Pipe()
        task.standardError = errorPipe
        do {
            try task.run()
            task.waitUntilExit()
            let data = errorPipe.fileHandleForReading.readDataToEndOfFile()
            let detail = String(data: data, encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return (task.terminationStatus == 0, detail)
        } catch {
            return (false, error.localizedDescription)
        }
    }

    private func dictationEnabled() -> Bool {
        let domain = "com.apple.speech.recognition.AppleSpeechRecognition.prefs" as CFString
        let key = "DictationIMMasterDictationEnabled" as CFString
        guard let value = CFPreferencesCopyAppValue(key, domain) else { return false }
        if let number = value as? NSNumber { return number.boolValue }
        if let text = value as? String { return text == "1" || text.lowercased() == "true" }
        return false
    }

    private func sendVoiceSetup(_ ok: Bool, _ message: String) {
        callJS("window.GravityNative && window.GravityNative.onVoiceSetup(\(ok ? "true" : "false"), \(jsString(message)))")
    }

    /// Native wake gate. When always-listening is on, nothing is sent to the
    /// chat unless the recognizer actually heard "gravity" (optionally with
    /// "hey"/"ok"). Recognition itself is on-device when macOS supports it.
    private func stripWakePrefix(_ text: String) -> (matched: Bool, command: String) {
        // Allow a few leading filler words ("um, gravity ...") but never match
        // the wake word in the middle of an unrelated sentence.
        let pattern = "^\\s*(?:\\S+\\s+){0,3}?(?:(?:hey|hi|ok|okay|yo)\\s+)?gravity[\\s,:.\\-]*"
        guard let regex = try? NSRegularExpression(pattern: pattern, options: .caseInsensitive) else {
            return (false, text)
        }
        let range = NSRange(text.startIndex..., in: text)
        guard let match = regex.firstMatch(in: text, options: [], range: range),
              let swiftRange = Range(match.range, in: text) else {
            return (false, text)
        }
        return (true, String(text[swiftRange.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines))
    }

    private func restartAlwaysListening() {
        guard wakeWordListening else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
            guard let self, self.wakeWordListening else { return }
            self.startRecognition()
        }
    }

    // MARK: - Server-backed listening (no Siri)

    private func startKeyRecording() {
        if keyAudioEngine.isRunning {
            stopKeyRecording()
            return
        }
        let mic = AVCaptureDevice.authorizationStatus(for: .audio)
        if mic == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                DispatchQueue.main.async {
                    if granted { self.startKeyRecording() }
                    else { self.sendVoiceStatus(false, "Microphone access is off. Allow Gravity AI in System Settings → Privacy & Security → Microphone.") }
                }
            }
            return
        }
        guard mic == .authorized else {
            sendVoiceStatus(false, "Microphone access is off. Allow Gravity AI in System Settings → Privacy & Security → Microphone.")
            return
        }

        do {
            try FileManager.default.createDirectory(at: dataDirectory, withIntermediateDirectories: true)
        } catch {
            sendVoiceStatus(false, "Could not create the recording folder: \(error.localizedDescription)")
            return
        }
        let url = dataDirectory.appendingPathComponent("voice-input.wav")
        try? FileManager.default.removeItem(at: url)

        let input = keyAudioEngine.inputNode
        let hardware = input.outputFormat(forBus: 0)
        guard hardware.sampleRate > 0, hardware.channelCount > 0 else {
            sendVoiceStatus(false, "No microphone input was found on this Mac.")
            return
        }
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: hardware.sampleRate,
            AVNumberOfChannelsKey: hardware.channelCount,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
            AVLinearPCMIsNonInterleaved: false,
        ]
        guard let file = try? AVAudioFile(forWriting: url, settings: settings,
                                          commonFormat: .pcmFormatFloat32, interleaved: false),
              let tapFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32,
                                            sampleRate: hardware.sampleRate,
                                            channels: hardware.channelCount,
                                            interleaved: false) else {
            sendVoiceStatus(false, "Could not prepare the voice recorder.")
            return
        }

        keyAudioFile = file
        keyRecordingURL = url
        keySpeechDetected = false
        keyLastVoiceAt = Date()
        keyRecordingStartedAt = Date()

        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: tapFormat) { buffer, _ in
            try? file.write(from: buffer)
            guard let channel = buffer.floatChannelData, buffer.frameLength > 0 else { return }
            let frames = Int(buffer.frameLength)
            var total: Float = 0
            for index in 0..<frames { total += abs(channel[0][index]) }
            let level = total / Float(frames)
            if level > 0.02 {
                DispatchQueue.main.async {
                    self.keySpeechDetected = true
                    self.keyLastVoiceAt = Date()
                }
            }
        }
        keyAudioEngine.prepare()
        do {
            try keyAudioEngine.start()
        } catch {
            input.removeTap(onBus: 0)
            keyAudioFile = nil
            sendVoiceStatus(false, "Could not start the microphone: \(error.localizedDescription)")
            return
        }

        keyRecordingTimer?.invalidate()
        keyRecordingTimer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            guard let self else { return }
            let now = Date()
            if self.keySpeechDetected && now.timeIntervalSince(self.keyLastVoiceAt) > 1.0 {
                self.stopKeyRecording()
            } else if now.timeIntervalSince(self.keyRecordingStartedAt) > 15 {
                self.stopKeyRecording()
            }
        }
        if let keyRecordingTimer {
            RunLoop.main.add(keyRecordingTimer, forMode: .common)
        }
        sendVoiceStatus(true, "Listening… tap again or pause to send.")
    }

    private func stopKeyRecording() {
        keyRecordingTimer?.invalidate()
        keyRecordingTimer = nil
        if keyAudioEngine.isRunning {
            keyAudioEngine.stop()
            keyAudioEngine.inputNode.removeTap(onBus: 0)
        }
        keyAudioFile = nil
        let url = keyRecordingURL
        keyRecordingURL = nil
        sendVoiceStatus(false, "Transcribing with your connected account…")

        guard let url, let data = try? Data(contentsOf: url), data.count > 1000 else {
            sendError("I did not hear anything. Tap the mic and speak a short command.")
            return
        }
        uploadKeyAudio(data)
    }

    private func uploadKeyAudio(_ audio: Data) {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/native/transcribe") else { return }
        let boundary = "Boundary-\(UUID().uuidString)"
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 150
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.setValue(bridgeToken, forHTTPHeaderField: "X-Gravity-Bridge")
        var body = Data()
        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\n".utf8))
        body.append(Data("Content-Type: audio/wav\r\n\r\n".utf8))
        body.append(audio)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))
        request.httpBody = body

        URLSession.shared.dataTask(with: request) { data, response, error in
            DispatchQueue.main.async {
                if let error {
                    self.sendError("Transcription failed: \(error.localizedDescription)")
                    return
                }
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                var detail = "Transcription failed."
                if let data,
                   let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                    if let text = json["text"] as? String, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        self.sendTranscript(text, final: true)
                        return
                    }
                    if let message = json["detail"] as? String { detail = message }
                    else if let object = json["detail"] as? [String: Any],
                            let message = object["message"] as? String { detail = message }
                }
                if status == 503 {
                    self.sendError("Sign in to Gravity AI once in the app, then use voice input.")
                } else if status == 400 || status == 422 {
                    self.sendError("\(detail) Check Settings → Connections or Voice in.")
                } else {
                    self.sendError("\(detail) (\(status))")
                }
            }
        }.resume()
    }

    private func startRecognition(allowNetworkRetry: Bool = true) {
        if audioEngine.isRunning { stopRecognition() }
        isStopping = false

        let status = SFSpeechRecognizer.authorizationStatus()
        if status == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { newStatus in
                DispatchQueue.main.async {
                    if newStatus == .authorized { self.startRecognition() }
                    else { self.sendError("Speech recognition permission was denied. Allow it in System Settings.") }
                }
            }
            return
        }
        guard status == .authorized else {
            sendError("Speech recognition permission was denied. Open System Settings and allow Gravity AI.")
            return
        }
        guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else {
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                DispatchQueue.main.async {
                    if granted { self.startRecognition() }
                    else { self.sendError("Microphone permission was denied. Allow Gravity AI in System Settings.") }
                }
            }
            return
        }
        guard let recognizer = speechRecognizer, recognizer.isAvailable else {
            sendError(Self.speechUnavailableMessage)
            return
        }

        recognitionTask?.cancel()
        recognitionTask = nil
        let alwaysOn = wakeWordListening
        recognitionRequest = SFSpeechAudioBufferRecognitionRequest()
        guard let request = recognitionRequest else { return }
        request.shouldReportPartialResults = true
        // Wake-word gating must work with no network, so hands-free listening
        // always requires on-device recognition. An explicit hotkey session
        // gets one network retry if the local assets fail.
        let onDevice = recognizer.supportsOnDeviceRecognition && (wakeWordListening || !networkSpeechRetry)
        if #available(macOS 11.0, *) {
            request.requiresOnDeviceRecognition = onDevice
        }
        request.contextualStrings = ["Gravity", "Hey Gravity", "OK Gravity", "confirm", "cancel",
                                     "send it", "book anyway", "create it", "stop listening"]

        let input = audioEngine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0 else {
            sendError("No microphone input was found on this Mac.")
            return
        }
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        audioEngine.prepare()

        do {
            try audioEngine.start()
        } catch {
            input.removeTap(onBus: 0)
            sendError("Could not start the microphone: \(error.localizedDescription)")
            return
        }

        var lastText = ""
        var wakeMatched = false
        var commandSent = false
        recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let self else { return }
            if let result {
                lastText = result.bestTranscription.formattedString
                if alwaysOn {
                    // Background mode is gated: ordinary conversation is never
                    // sent to the assistant. Only text after "gravity" is.
                    let gate = self.stripWakePrefix(lastText)
                    if wakeMatched || gate.matched {
                        wakeMatched = true
                        let command = gate.matched ? gate.command : lastText
                        if !command.isEmpty && !commandSent {
                            commandSent = true
                            DispatchQueue.main.async {
                                self.sendTranscript(command, final: true)
                                self.stopRecognition(silent: true)
                                self.restartAlwaysListening()
                            }
                        }
                    }
                } else {
                    DispatchQueue.main.async {
                        self.sendTranscript(lastText, final: result.isFinal)
                    }
                    if result.isFinal {
                        DispatchQueue.main.async { self.stopRecognition(silent: true) }
                    }
                }
            }
            if let error {
                DispatchQueue.main.async {
                    if commandSent || self.isStopping {
                        self.stopRecognition(silent: true)
                    } else if alwaysOn {
                        // Silence/noise in hands-free mode is routine, not an error
                        // worth interrupting the user. Re-arm quietly.
                        self.stopRecognition(silent: true)
                        self.restartAlwaysListening()
                    } else {
                        let detail = error.localizedDescription
                        let unavailable = detail.localizedCaseInsensitiveContains("siri")
                            || detail.localizedCaseInsensitiveContains("not available")
                            || detail.localizedCaseInsensitiveContains("unavailable")
                        if unavailable && allowNetworkRetry && onDevice {
                            // A recognizer can report itself available while its
                            // on-device language assets are missing. Retry once
                            // and say plainly that this attempt uses the network.
                            self.networkSpeechRetry = true
                            self.stopRecognition(silent: true)
                            self.sendError("On-device speech is unavailable. Retrying with network speech recognition.")
                            self.startRecognition(allowNetworkRetry: false)
                            return
                        }
                        self.networkSpeechRetry = false
                        self.sendTranscript(lastText, final: lastText.isEmpty ? false : true)
                        if lastText.isEmpty {
                            self.sendError(unavailable ? Self.speechUnavailableMessage : "I did not catch that. \(detail)")
                        }
                        self.stopRecognition(silent: true)
                    }
                }
            }
        }
    }

    private func stopRecognition(silent: Bool = false) {
        isStopping = true
        if audioEngine.isRunning {
            audioEngine.stop()
            audioEngine.inputNode.removeTap(onBus: 0)
        }
        recognitionRequest?.endAudio()
        recognitionRequest = nil
        if !silent { recognitionTask?.cancel() }
        recognitionTask = nil
    }

    // MARK: - Speech out

    private func speakNative(_ text: String, voice: String, wordsPerMinute: Int) {
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        synthesizer.stopSpeaking()
        if !voice.isEmpty {
            let selected = NSSpeechSynthesizer.VoiceName(rawValue: voice)
            if NSSpeechSynthesizer.availableVoices.contains(selected) {
                synthesizer.setVoice(selected)
            }
        }
        synthesizer.rate = Float(max(90, min(320, wordsPerMinute)))
        synthesizer.startSpeaking(text)
    }

    func speechSynthesizer(_ sender: NSSpeechSynthesizer, didFinishSpeaking finishedSpeaking: Bool) {
        callJS("window.GravityNative && window.GravityNative.onSpeakEnd()")
    }

    // MARK: - Permissions

    /// Everything macOS needs to know about this exact signed bundle.
    private func permissionSnapshot() -> [String: Any] {
        let appName = (Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String)
            ?? (Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String)
            ?? "Gravity AI"
        let mic = AVCaptureDevice.authorizationStatus(for: .audio)
        let speech = SFSpeechRecognizer.authorizationStatus()
        return [
            "active": true,
            "app_name": appName,
            "app_path": Bundle.main.bundlePath,
            "bundle_id": Bundle.main.bundleIdentifier ?? "",
            "accessibility": AXIsProcessTrusted(),
            "screen_recording": CGPreflightScreenCaptureAccess(),
            "full_disk_access": hasFullDiskAccess(),
            "automation": automationAllowed(prompt: false),
            "microphone": mic == .authorized,
            "speech_recognition": speech == .authorized,
            "dictation_enabled": dictationEnabled(),
            "notifications": notificationsAuthorized,
        ]
    }

    /// Push the snapshot to the page (instant UI update) and to Python (guards).
    private func publishPermissions(force: Bool = false) {
        let snapshot = permissionSnapshot()
        guard let data = try? JSONSerialization.data(withJSONObject: snapshot, options: [.sortedKeys]),
              let json = String(data: data, encoding: .utf8) else { return }
        if force || json != lastPermissionPayload {
            lastPermissionPayload = json
            callJS("window.GravityNative && window.GravityNative.onPermissions(\(json))")
        }
        postSnapshotToServer(json)
    }

    private func postSnapshotToServer(_ json: String) {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/native/permissions") else { return }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 3
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(bridgeToken, forHTTPHeaderField: "X-Gravity-Bridge")
        request.httpBody = Data(json.utf8)
        URLSession.shared.dataTask(with: request).resume()
    }

    private func requestPermission(_ pane: String, openSettings: Bool = true) {
        switch pane {
        case "accessibility":
            let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
            _ = AXIsProcessTrustedWithOptions(options)
        case "screen":
            if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
        case "microphone":
            requestVoicePermissions()
        case "speech_recognition":
            SFSpeechRecognizer.requestAuthorization { _ in self.publishPermissions(force: true) }
        case "dictation":
            enableDictation()
        case "automation":
            _ = automationAllowed(prompt: true)
        case "full_disk":
            revealAppInFinder()
        case "notifications":
            UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in
                DispatchQueue.main.async {
                    self.refreshNotificationStatus()
                    self.publishPermissions(force: true)
                }
            }
        default:
            break
        }
        if openSettings {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { self.openSettingsPane(pane) }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { self.publishPermissions(force: true) }
    }

    /// Remove grants that were recorded for an earlier signature, then ask
    /// macOS for fresh ones. Without this, System Settings can show a switch
    /// as on while TCC rejects the current build ("Failed to match existing
    /// code requirement"), and clicking Grant alone cannot fix it.
    private func resetPermissionGrants() {
        let bundleID = Bundle.main.bundleIdentifier ?? "ai.gravity.desktop"
        for service in ["Accessibility", "ScreenCapture"] {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/tccutil")
            process.arguments = ["reset", service, bundleID]
            try? process.run()
            process.waitUntilExit()
        }
        publishPermissions(force: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) {
            self.requestPermission("accessibility", openSettings: false)
            self.requestPermission("screen", openSettings: false)
        }
        let defaults = UserDefaults.standard
        menuBarMode = defaults.string(forKey: "gravity.start_visible") != "on"
        // The status item is created once at launch; rebuilding it would leave
        // two icons in the menu bar after a permissions reset.
        registerGlobalHotkey(defaults.string(forKey: "gravity.global_hotkey") ?? "cmd+shift+space")
        if defaults.bool(forKey: "gravity.wake_word_enabled") && defaults.bool(forKey: "gravity.always_listening") {
            wakeWordListening = true
        }
    }

    private func openSettingsPane(_ pane: String) {
        if pane == "dictation" {
            // Apple has moved this pane between macOS versions; try the
            // dedicated extension first, then the Keyboard anchor.
            for raw in ["x-apple.systempreferences:com.apple.Dictation-Settings.extension",
                        "x-apple.systempreferences:com.apple.Keyboard-Settings.extension?Dictation"] {
                guard let url = URL(string: raw), NSWorkspace.shared.open(url) else { continue }
                return
            }
            return
        }
        let anchors: [String: String] = [
            "accessibility": "Privacy_Accessibility",
            "screen": "Privacy_ScreenCapture",
            "full_disk": "Privacy_AllFiles",
            "automation": "Privacy_Automation",
            "microphone": "Privacy_Microphone",
            "speech_recognition": "Privacy_SpeechRecognition",
            "notifications": "Privacy_Notifications",
        ]
        if pane == "notifications" {
            if let url = URL(string: "x-apple.systempreferences:com.apple.preference.notifications") {
                NSWorkspace.shared.open(url)
            }
            return
        }
        let anchor = anchors[pane] ?? "Privacy_Accessibility"
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(anchor)") {
            NSWorkspace.shared.open(url)
        }
    }

    private func revealAppInFinder() {
        NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL])
    }

    private func refreshNotificationStatus() {
        UNUserNotificationCenter.current().getNotificationSettings { settings in
            let authorized = settings.authorizationStatus == .authorized
                || settings.authorizationStatus == .provisional
            DispatchQueue.main.async {
                if self.notificationsAuthorized != authorized {
                    self.notificationsAuthorized = authorized
                    self.publishPermissions(force: true)
                }
            }
        }
    }

    /// Full Disk Access has no prompt API; reading a protected TCC database is
    /// the standard probe. It only succeeds once the user has added the app.
    private func hasFullDiskAccess() -> Bool {
        let paths = [
            NSHomeDirectory() + "/Library/Application Support/com.apple.TCC/TCC.db",
            "/Library/Application Support/com.apple.TCC/TCC.db",
        ]
        for path in paths {
            if let handle = FileHandle(forReadingAtPath: path) {
                try? handle.close()
                return true
            }
        }
        return false
    }

    /// Ask TCC whether this app may drive System Events. Passing prompt=true is
    /// the only supported way to add Gravity AI to the Automation list.
    private func automationAllowed(prompt: Bool) -> Bool {
        var target = AEAddressDesc()
        let bundleID = "com.apple.systemevents"
        guard let data = bundleID.data(using: .utf8) else { return false }
        let created = data.withUnsafeBytes { raw -> OSErr in
            AECreateDesc(DescType(typeApplicationBundleID), raw.baseAddress, raw.count, &target)
        }
        guard created == noErr else { return false }
        defer { AEDisposeDesc(&target) }
        let result = AEDeterminePermissionToAutomateTarget(
            &target,
            AEEventClass(typeWildCard),
            AEEventID(typeWildCard),
            prompt
        )
        return result == noErr
    }

    // MARK: - Menu actions

    @objc private func about() {
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationName: "Gravity AI",
            .applicationVersion: "3.2.0",
            .credits: NSAttributedString(string: "Voice in. Real action. Voice out.\nBuilt for the Voice AI Hackathon."),
        ])
    }

    @objc private func enableVoiceInputMenu() {
        showMenuBarWindow()
        enableDictation()
    }

    @objc private func grantPermissionsMenu() {
        requestPermission("accessibility", openSettings: true)
        publishPermissions(force: true)
    }

    @objc private func resetPermissionsMenu() {
        let alert = NSAlert()
        alert.messageText = "Reset macOS permission grants?"
        alert.informativeText = "This removes Gravity AI from Accessibility and Screen Recording so macOS can bind fresh grants to this signed build. You will be asked to approve both again."
        alert.addButton(withTitle: "Reset & Re-grant")
        alert.addButton(withTitle: "Cancel")
        if alert.runModal() == .alertFirstButtonReturn {
            resetPermissionGrants()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) {
                self.openSettingsPane("accessibility")
            }
        }
    }

    @objc private func openDataFolder() {
        try? FileManager.default.createDirectory(at: dataDirectory, withIntermediateDirectories: true)
        NSWorkspace.shared.open(dataDirectory)
    }

    @objc private func openOAuthEnvMenu() {
        ensureOAuthEnvFile()
        let file = dataDirectory.appendingPathComponent(".env")
        guard FileManager.default.fileExists(atPath: file.path) else {
            presentError("Could not create the credentials file",
                         detail: "Create .env manually in \(dataDirectory.path).")
            return
        }
        if !NSWorkspace.shared.openFile(file.path, withApplication: "TextEdit") {
            NSWorkspace.shared.activateFileViewerSelecting([file])
        }
    }

    @objc private func revealAppMenu() {
        revealAppInFinder()
    }

    @objc private func openServerLog() {
        let log = dataDirectory.appendingPathComponent("server.log")
        if FileManager.default.fileExists(atPath: log.path) { NSWorkspace.shared.open(log) }
    }

    @objc private func reload() { webView.reload() }

    @objc private func goHome() {
        callJS("window.Gravity && window.Gravity.user && document.querySelector('[data-tab=\"command\"]')?.click()")
    }

    // MARK: - Menu bar item

    private func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        guard let item = statusItem, let button = item.button else { return }
        button.image = NSImage(systemSymbolName: "waveform", accessibilityDescription: "Gravity AI")
        button.action = #selector(toggleMenuBarWindow)
        button.target = self
        item.menu = statusItemMenu()
    }

    private func statusItemMenu() -> NSMenu {
        let menu = NSMenu()
        menu.addItem(withTitle: "Show Gravity AI", action: #selector(showMenuBarWindow), keyEquivalent: "")
        menu.addItem(withTitle: "Start Listening", action: #selector(startMenuBarListening), keyEquivalent: "")
        menu.addItem(withTitle: "Stop Listening", action: #selector(stopMenuBarListening), keyEquivalent: "")
        menu.addItem(withTitle: "Enable Voice Input…", action: #selector(enableVoiceInputMenu), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Grant macOS Permissions…", action: #selector(grantPermissionsMenu), keyEquivalent: "p")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Gravity AI", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        return menu
    }

    @objc private func toggleMenuBarWindow() {
        if window.isVisible { window.orderOut(nil) } else { showMenuBarWindow() }
    }

    @objc private func showMenuBarWindow() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func startMenuBarListening() {
        showMenuBarWindow()
        networkSpeechRetry = false
        startListening()
    }

    @objc private func stopMenuBarListening() {
        stopListening()
    }

    // MARK: - Global hotkey

    private func unregisterHotkey() {
        if let hotKeyRef { UnregisterEventHotKey(hotKeyRef) }
        if let hotKeyEventHandler { RemoveEventHandler(hotKeyEventHandler) }
        self.hotKeyRef = nil
        self.hotKeyEventHandler = nil
        registeredHotkey = ""
    }

    private func registerGlobalHotkey(_ spec: String) {
        if registeredHotkey == spec { return }
        let parsed = parseHotkey(spec)
        let modifiers = parsed.modifiers
        let keyCode = parsed.keyCode
        // A global hotkey without a modifier would hijack ordinary typing in
        // every app. That is how a plain Space press could start recognition.
        guard parsed.valid else {
            print("[gravity] Ignoring invalid hotkey '\(spec)'; use something like cmd+option+space.")
            return
        }
        guard modifiers != 0 else {
            print("[gravity] Refusing to register modifier-less hotkey '\(spec)'; use cmd+shift+space.")
            return
        }
        unregisterHotkey()
        var hotKeyID = EventHotKeyID()
        hotKeyID.signature = OSType(0x47726176) // 'Grav'
        hotKeyID.id = UInt32(1)
        var ref: EventHotKeyRef?
        let status = RegisterEventHotKey(keyCode, modifiers, hotKeyID,
                                         GetEventDispatcherTarget(), 0, &ref)
        guard status == noErr, let hotKeyRef = ref else {
            print("[gravity] Could not register global hotkey (status \(status))")
            registeredHotkey = ""
            return
        }
        self.hotKeyRef = hotKeyRef
        registeredHotkey = spec

        var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard),
                                      eventKind: UInt32(kEventHotKeyPressed))
        let handler: EventHandlerUPP = { (_, _, userData) -> OSStatus in
            guard let userData else { return noErr }
            let delegate = Unmanaged<AppDelegate>.fromOpaque(userData).takeUnretainedValue()
            delegate.handleGlobalHotkey()
            return noErr
        }
        _ = withUnsafePointer(to: &eventType) { eventPtr in
            InstallEventHandler(GetEventDispatcherTarget(), handler, 1, eventPtr,
                                Unmanaged.passUnretained(self).toOpaque(), &hotKeyEventHandler)
        }
    }

    private func handleGlobalHotkey() {
        if menuBarMode { showMenuBarWindow() }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        networkSpeechRetry = false
        if usesAccountListening && keyAudioEngine.isRunning {
            stopKeyRecording()
        } else {
            startListening()
        }
    }

    /// Parses specs like "cmd+shift+space" or "cmd+option+k" into Carbon
    /// modifier bits and a virtual key code. Unknown specs are rejected instead
    /// of silently becoming Space.
    private func parseHotkey(_ spec: String) -> (modifiers: UInt32, keyCode: UInt32, valid: Bool) {
        var modifiers: UInt32 = 0
        var keyCode: UInt32 = 0
        var foundKey = false
        let parts = spec.lowercased().split(separator: "+").map { $0.trimmingCharacters(in: .whitespaces) }
        for part in parts {
            switch part {
            // Carbon's RegisterEventHotKey expects these masks, not NSEvent flags.
            case "cmd", "command": modifiers |= UInt32(cmdKey)
            case "shift":          modifiers |= UInt32(shiftKey)
            case "ctrl", "control":modifiers |= UInt32(controlKey)
            case "alt", "option":  modifiers |= UInt32(optionKey)
            default:
                if let code = Self.virtualKeyCodes[part] {
                    keyCode = code
                    foundKey = true
                } else {
                    return (0, 0, false)
                }
            }
        }
        return (modifiers, keyCode, foundKey)
    }

    private static let virtualKeyCodes: [String: UInt32] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
        "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
        "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "7": 26, "8": 28, "9": 25, "0": 29,
        "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40,
        "n": 45, "m": 46,
        "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51,
        "escape": 53, "esc": 53,
        "left": 123, "right": 124, "down": 125, "up": 126,
        "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
        "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    ]

    private func presentError(_ title: String, detail: String) {
        DispatchQueue.main.async {
            let alert = NSAlert()
            alert.alertStyle = .critical
            alert.messageText = title
            alert.informativeText = detail
            alert.addButton(withTitle: "OK")
            alert.runModal()
        }
    }
}

let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
application.run()
