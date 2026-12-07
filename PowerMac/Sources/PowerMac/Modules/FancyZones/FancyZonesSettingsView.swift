import AppKit
import PowerMacCore
import SwiftUI

struct FancyZonesSettingsView: View {
    @ObservedObject var module: FancyZonesModule
    @State private var selectedScreenID: String?
    @State private var renaming: ZoneLayout?
    @State private var renameText = ""
    @State private var deleting: ZoneLayout?

    private var screens: [NSScreen] {
        _ = module.screensVersion  // re-evaluate when displays change
        return NSScreen.screens
    }

    private var selectedScreen: NSScreen? {
        screens.first { $0.persistentID == selectedScreenID } ?? screens.first
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            screensSection
            layoutsSection
            snappingSection
            shortcutsSection
        }
        .onAppear { if selectedScreenID == nil { selectedScreenID = NSScreen.screens.first?.persistentID } }
        .alert("Rename Layout", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
            TextField("Name", text: $renameText)
            Button("Rename") { if let r = renaming { module.rename(r.id, to: renameText) }; renaming = nil }
            Button("Cancel", role: .cancel) { renaming = nil }
        }
        .confirmationDialog("Delete “\(deleting?.name ?? "")”?",
                            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
            Button("Delete Layout", role: .destructive) { if let d = deleting { module.delete(d.id) }; deleting = nil }
            Button("Cancel", role: .cancel) { deleting = nil }
        } message: {
            Text("Screens using it switch back to the default layout. This cannot be undone.")
        }
    }

    // MARK: Screens

    private var screensSection: some View {
        SettingsSection(title: "Displays",
                        footer: "Select a display, then click a layout thumbnail below to apply it. Zones use the area not covered by the menu bar and Dock.") {
            if screens.isEmpty { Text("No displays detected.").foregroundStyle(.secondary) }
            ForEach(Array(screens.enumerated()), id: \.offset) { _, screen in
                let sid = screen.persistentID
                let isSelected = (selectedScreen?.persistentID == sid)
                HStack(spacing: 10) {
                    Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(isSelected ? Color.accentColor : .secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(screen.localizedName).fontWeight(isSelected ? .semibold : .regular)
                        Text("\(Int(screen.frame.width))×\(Int(screen.frame.height)) pt\(screen == NSScreen.screens.first ? " · menu bar" : "")")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Picker("", selection: Binding(
                        get: { module.layout(for: screen).id },
                        set: { module.setLayout($0, forScreen: sid) })) {
                        ForEach(module.allLayouts) { Text($0.name).tag($0.id) }
                    }
                    .labelsHidden().frame(width: 190)
                    Button("Edit…") { module.openEditor(layout: module.layout(for: screen), screen: screen) }
                }
                .contentShape(Rectangle())
                .onTapGesture { selectedScreenID = sid }
                .accessibilityAddTraits(isSelected ? [.isSelected, .isButton] : .isButton)
            }
            SettingRow(label: "Default layout", detail: "Used by displays without their own choice.") {
                Picker("", selection: $module.config.defaultLayoutID) {
                    ForEach(module.allLayouts) { Text($0.name).tag($0.id) }
                }.labelsHidden().frame(width: 190)
            }
        }
    }

    // MARK: Layouts

    private var layoutsSection: some View {
        SettingsSection(title: "Layouts", footer: "Built-in layouts can't be deleted; editing one saves a custom copy.") {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 12)], alignment: .leading, spacing: 12) {
                ForEach(module.allLayouts) { l in layoutCard(l) }
            }
            HStack {
                Button { if let s = selectedScreen { module.newLayout(kind: .grid, screen: s) } } label: {
                    Label("New Grid Layout", systemImage: "square.grid.2x2")
                }
                Button { if let s = selectedScreen { module.newLayout(kind: .canvas, screen: s) } } label: {
                    Label("New Canvas Layout", systemImage: "rectangle.dashed")
                }
                Spacer()
            }
            .disabled(selectedScreen == nil)
        }
    }

    private func layoutCard(_ l: ZoneLayout) -> some View {
        let active = selectedScreen.map { module.layout(for: $0).id == l.id } ?? false
        let usedOn = module.screens(using: l.id)
        let aspect = selectedScreen.map { $0.visibleFrame.height > 0 ? $0.visibleFrame.width / $0.visibleFrame.height : 1.6 } ?? 1.6
        return VStack(alignment: .leading, spacing: 4) {
            ZoneThumbnail(layout: l, aspect: aspect)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(active ? Color.accentColor : Color.clear, lineWidth: 2.5))
            HStack(spacing: 4) {
                Text(l.name).font(.callout).lineLimit(1)
                Spacer(minLength: 0)
                Menu {
                    Button("Apply to \(selectedScreen?.localizedName ?? "display")") { apply(l) }
                    Button("Edit…") { if let s = selectedScreen { module.openEditor(layout: l, screen: s) } }
                    Button("Duplicate") { module.duplicate(l) }
                    if !l.isBuiltIn {
                        Button("Rename…") { renameText = l.name; renaming = l }
                        Divider()
                        Button("Delete…", role: .destructive) { deleting = l }
                    }
                } label: { Image(systemName: "ellipsis.circle") }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                    .help("Layout actions")
            }
            Text(l.isBuiltIn ? "Built-in · \(l.zones.count) zones" : "Custom · \(l.zones.count) zones")
                .font(.caption2).foregroundStyle(.secondary)
            if !usedOn.isEmpty {
                Text("On: \(usedOn.joined(separator: ", "))").font(.caption2).foregroundStyle(Color.accentColor).lineLimit(1)
            }
        }
        .contentShape(Rectangle())
        .onTapGesture { apply(l) }
        .help("Click to apply to \(selectedScreen?.localizedName ?? "the selected display")")
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    private func apply(_ l: ZoneLayout) {
        guard let s = selectedScreen else { return }
        module.setLayout(l.id, forScreen: s.persistentID)
    }

    // MARK: Snapping

    private var snappingSection: some View {
        SettingsSection(title: "Drag to snap",
                        footer: "Drag a window by its title bar while holding the activation key, release over a zone. Esc or releasing the key cancels.") {
            SettingRow(label: "Show zones") {
                Picker("", selection: $module.config.activation) {
                    ForEach(FancyZonesModule.ActivationModifier.allCases) { Text($0.label).tag($0) }
                }.labelsHidden().frame(width: 200)
            }
            SettingRow(label: "Span multiple zones", detail: "Hold this key too and drag across zones to fill all of them.") {
                Picker("", selection: $module.config.spanModifier) {
                    ForEach(FancyZonesModule.SpanModifier.allCases) { Text($0.label).tag($0) }
                }.labelsHidden().frame(width: 200)
            }
            if module.config.spanModifier != .none && module.config.effectiveSpanFlag == nil {
                Label("Span key is the same as the activation key, so spanning is off.", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption).foregroundStyle(.orange)
            }
            SettingRow(label: "Zone opacity") {
                Slider(value: $module.config.overlayOpacity, in: 0.1...0.9).frame(width: 200)
            }
            SettingRow(label: "Show zone numbers") {
                Toggle("", isOn: $module.config.showZoneNumbers).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "Restore original size when dragged out of a zone") {
                Toggle("", isOn: $module.config.restoreSizeOnUnsnap).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "Confirm each snap", detail: "Shows a small notification after a window snaps.") {
                Toggle("", isOn: $module.config.showSnapHUD).labelsHidden().toggleStyle(.switch)
            }
        }
    }

    // MARK: Shortcuts

    private var shortcutsSection: some View {
        SettingsSection(title: "Keyboard") {
            SettingRow(label: "Zone shortcuts", detail: "⌃⌥⌘1 … ⌃⌥⌘9 snap the focused window to that zone; ⌃⌥⌘← / ⌃⌥⌘→ move it to the previous / next zone.") {
                Toggle("", isOn: $module.config.zoneHotkeysEnabled).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "Move across displays", detail: "Past the last (or first) zone, ⌃⌥⌘→ / ⌃⌥⌘← continue onto the next display instead of wrapping.") {
                Toggle("", isOn: $module.config.moveAcrossMonitors).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "Open zone editor", detail: "Edits the layout of the display under the pointer.") {
                HotkeyRecorder(hotkey: $module.config.editorHotkey)
            }
            if !module.rejectedHotkeys.isEmpty {
                Label("macOS refused \(module.rejectedHotkeys.joined(separator: ", ")) — another app is using them.",
                      systemImage: "exclamationmark.triangle.fill")
                    .font(.caption).foregroundStyle(.orange)
            }
        }
    }
}
