import Combine
import PowerMacCore
import ServiceManagement
import SwiftUI

struct GeneralSettingsView: View {
    @EnvironmentObject var registry: ModuleRegistry
    @State private var launchAtLogin = SMAppService.mainApp.status == .enabled
    @State private var loginError: String?
    @State private var confirmReset = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("General").font(.largeTitle.weight(.semibold))
                SettingsSection(title: "Startup") {
                    SettingRow(label: "Launch at login", detail: "Requires PowerMac.app to be in /Applications.") {
                        Toggle("", isOn: $launchAtLogin).labelsHidden().toggleStyle(.switch)
                            .onChange(of: launchAtLogin) { _, on in setLaunchAtLogin(on) }
                    }
                    if let loginError { Text(loginError).font(.caption).foregroundStyle(.red) }
                }
                SettingsSection(title: "Permissions", footer: "PowerMac only asks for what enabled utilities need.") {
                    ForEach(PermissionKind.allCases) { k in
                        SettingRow(label: k.title, detail: k.why) {
                            PermissionStatus(kind: k)
                        }
                    }
                }
                SettingsSection(title: "Utilities") {
                    HStack {
                        Button("Enable all") { registry.modules.forEach { registry.setEnabled($0.id, true) } }
                        Button("Disable all") { registry.modules.forEach { registry.setEnabled($0.id, false) } }
                    }
                }
                SettingsSection(title: "Reset", footer: "Removes every PowerMac setting, zone layout, history and branding, then quits.") {
                    Button("Reset all settings…", role: .destructive) { confirmReset = true }
                }
            }
            .padding(24).frame(maxWidth: 820, alignment: .leading)
        }
        .confirmationDialog("Reset all PowerMac settings?", isPresented: $confirmReset) {
            Button("Reset and Quit", role: .destructive) {
                registry.stopAll()
                SettingsStore.resetAll()
                NSApp.terminate(nil)
            }
        } message: { Text("This cannot be undone.") }
    }

    private func setLaunchAtLogin(_ on: Bool) {
        loginError = nil
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            loginError = "Could not change login item: \(error.localizedDescription)"
            launchAtLogin = SMAppService.mainApp.status == .enabled
        }
    }
}

struct PermissionStatus: View {
    let kind: PermissionKind
    @State private var granted = false
    private let timer = Timer.publish(every: 2, on: .main, in: .common).autoconnect()
    var body: some View {
        HStack {
            Label(granted ? "Granted" : "Not granted", systemImage: granted ? "checkmark.seal.fill" : "xmark.seal")
                .foregroundStyle(granted ? .green : .secondary)
            if !granted { Button("Grant…") { kind.request() } }
        }
        .onAppear { granted = kind.isGranted }
        .onReceive(timer) { _ in granted = kind.isGranted }
    }
}

struct BrandingSettingsView: View {
    @EnvironmentObject var branding: BrandingStore
    @State private var name = ""
    @State private var logo = ""
    @State private var accent = Color.accentColor
    @State private var urlError: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Branding").font(.largeTitle.weight(.semibold))
                SettingsSection(title: "Preview") {
                    HStack(spacing: 12) {
                        BrandMark(size: 44)
                        VStack(alignment: .leading) {
                            Text(branding.displayName).font(.title2.weight(.semibold))
                            Text(branding.accentHex).font(.caption.monospaced()).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("Accent button") {}.buttonStyle(.borderedProminent)
                    }
                }
                SettingsSection(title: "Display name", footer: "Shown in the sidebar, window title, menu-bar menu and Shortcut Guide. Max 60 characters.") {
                    HStack {
                        TextField("PowerMac", text: $name).textFieldStyle(.roundedBorder)
                            .onSubmit { branding.setDisplayName(name) }
                        Button("Apply") { branding.setDisplayName(name); name = branding.displayName }
                    }
                }
                SettingsSection(title: "Logo", footer: "Paste an https:// image URL, or upload a PNG/JPEG/GIF/WebP/TIFF/HEIC (≤ 2 MB) which is stored inside PowerMac so it works offline. SVG is not accepted. A broken URL falls back to the default mark.") {
                    HStack {
                        TextField("https://example.com/logo.png", text: $logo).textFieldStyle(.roundedBorder)
                            .onSubmit(applyLogo)
                        Button("Apply", action: applyLogo)
                    }
                    HStack {
                        Button("Upload image…") { branding.uploadLogo(); syncFields() }
                        Button("Remove logo") { branding.setLogoURL(""); syncFields() }
                    }
                    if let e = urlError ?? branding.logoError { Text(e).font(.caption).foregroundStyle(.orange) }
                }
                SettingsSection(title: "Accent color", footer: "Applied to buttons, toggles, selection, icons and overlays.") {
                    ColorPicker("Accent", selection: $accent, supportsOpacity: false)
                        .onChange(of: accent) { _, c in
                            let ns = NSColor(c).usingColorSpace(.sRGB) ?? .systemBlue
                            branding.setAccentHex(RGBAColor(r: Double(ns.redComponent), g: Double(ns.greenComponent), b: Double(ns.blueComponent)).hex)
                        }
                }
                Button("Restore defaults") { branding.resetToDefaults(); urlError = nil; syncFields() }
            }
            .padding(24).frame(maxWidth: 820, alignment: .leading)
        }
        .onAppear(perform: syncFields)
    }

    private func applyLogo() {
        urlError = branding.setLogoURL(logo) ? nil : "Only http(s):// or data:image/… URLs are allowed."
    }

    private func syncFields() {
        name = branding.displayName
        logo = branding.logoURL.hasPrefix("data:") ? "" : branding.logoURL
        accent = branding.accentColor
    }
}

struct AboutView: View {
    @EnvironmentObject var branding: BrandingStore
    private var version: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "dev"
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 14) {
                    BrandMark(size: 56)
                    VStack(alignment: .leading) {
                        Text(branding.displayName).font(.largeTitle.weight(.semibold))
                        Text("Version \(version)").foregroundStyle(.secondary)
                    }
                }
                Text("A PowerToys-style set of utilities for macOS. Everything runs locally; PowerMac sends no telemetry. The only network calls are a logo URL you set and, if you turn it on, an Ollama server you configure for Advanced Paste.")
                    .fixedSize(horizontal: false, vertical: true)
                Text("Logs: `log stream --predicate 'subsystem == \"com.powermac.app\"'`")
                    .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            .padding(24).frame(maxWidth: 820, alignment: .leading)
        }
    }
}
