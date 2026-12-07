import SwiftUI

enum SettingsPage: Hashable {
    case dashboard, general, branding, about
    case module(String)
}

@MainActor
final class SettingsNavigation: ObservableObject {
    @Published var selection: SettingsPage? = .dashboard
}

struct SettingsRootView: View {
    @EnvironmentObject var nav: SettingsNavigation
    @EnvironmentObject var registry: ModuleRegistry
    @EnvironmentObject var branding: BrandingStore

    var body: some View {
        NavigationSplitView {
            List(selection: $nav.selection) {
                Section {
                    Label("Dashboard", systemImage: "square.grid.2x2").tag(SettingsPage.dashboard)
                    Label("General", systemImage: "gearshape").tag(SettingsPage.general)
                    Label("Branding", systemImage: "paintpalette").tag(SettingsPage.branding)
                }
                ForEach(ModuleCategory.allCases, id: \.self) { cat in
                    let mods = registry.modules.filter { $0.category == cat }
                    if !mods.isEmpty {
                        Section(cat.rawValue) {
                            ForEach(mods, id: \.id) { m in
                                HStack {
                                    Label(m.name, systemImage: m.symbol)
                                    Spacer()
                                    if registry.isEnabled(m.id) {
                                        Circle().fill(Color.green).frame(width: 6, height: 6)
                                            .accessibilityLabel("Enabled")
                                    }
                                }
                                .tag(SettingsPage.module(m.id))
                            }
                        }
                    }
                }
                Section {
                    Label("About", systemImage: "info.circle").tag(SettingsPage.about)
                }
            }
            .safeAreaInset(edge: .top) { brandHeader }
            .navigationSplitViewColumnWidth(min: 220, ideal: 240, max: 300)
        } detail: {
            detail
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .tint(branding.accentColor)
        .accentColor(branding.accentColor)
    }

    /// The brand mark always links back to the dashboard (home).
    private var brandHeader: some View {
        Button { nav.selection = .dashboard } label: {
            HStack(spacing: 10) {
                BrandMark(size: 30)
                Text(branding.displayName).font(.title3.weight(.semibold)).lineLimit(1)
                Spacer()
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Go to Dashboard")
        .padding(.horizontal, 14).padding(.top, 8).padding(.bottom, 4)
    }

    @ViewBuilder private var detail: some View {
        switch nav.selection ?? .dashboard {
        case .dashboard: DashboardView()
        case .general: GeneralSettingsView()
        case .branding: BrandingSettingsView()
        case .about: AboutView()
        case .module(let id):
            if let m = registry.module(id: id) { ModulePageView(module: m) } else { DashboardView() }
        }
    }
}

struct ModulePageView: View {
    let module: any PowerModule
    @EnvironmentObject var registry: ModuleRegistry

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(alignment: .top, spacing: 14) {
                    ModuleIcon(symbol: module.symbol, size: 44)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(module.name).font(.largeTitle.weight(.semibold))
                        Text(module.summary).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer()
                    Toggle("Enabled", isOn: registry.binding(for: module.id))
                        .toggleStyle(.switch)
                }
                ForEach(module.permissions) { PermissionBanner(kind: $0) }
                if !module.quickActions.isEmpty && registry.isEnabled(module.id) {
                    HStack {
                        ForEach(module.quickActions) { qa in
                            Button { qa.perform() } label: { Label(qa.title, systemImage: qa.symbol) }
                        }
                    }
                }
                module.makeSettingsView()
                    .disabled(!registry.isEnabled(module.id))
                    .opacity(registry.isEnabled(module.id) ? 1 : 0.55)
            }
            .padding(24)
            .frame(maxWidth: 820, alignment: .leading)
        }
        .id(module.id)
    }
}

struct DashboardView: View {
    @EnvironmentObject var registry: ModuleRegistry
    @EnvironmentObject var nav: SettingsNavigation
    @EnvironmentObject var branding: BrandingStore
    private let columns = [GridItem(.adaptive(minimum: 230), spacing: 14)]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 14) {
                    BrandMark(size: 48)
                    VStack(alignment: .leading) {
                        Text(branding.displayName).font(.largeTitle.weight(.semibold))
                        Text("\(registry.enabled.values.filter { $0 }.count) of \(registry.modules.count) utilities enabled")
                            .foregroundStyle(.secondary)
                    }
                }
                LazyVGrid(columns: columns, spacing: 14) {
                    ForEach(registry.modules, id: \.id) { m in card(m) }
                }
            }
            .padding(24)
        }
    }

    private func card(_ m: any PowerModule) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                ModuleIcon(symbol: m.symbol)
                Text(m.name).font(.headline).lineLimit(1)
                Spacer()
                Toggle("", isOn: registry.binding(for: m.id)).toggleStyle(.switch).labelsHidden()
                    .controlSize(.small)
                    .accessibilityLabel("Enable \(m.name)")
            }
            Text(m.summary).font(.caption).foregroundStyle(.secondary).lineLimit(3)
                .frame(maxWidth: .infinity, alignment: .leading)
            Spacer(minLength: 0)
            HStack {
                if registry.isEnabled(m.id), let qa = m.quickActions.first {
                    Button(qa.title) { qa.perform() }.controlSize(.small)
                }
                Spacer()
                Button("Settings") { nav.selection = .module(m.id) }.controlSize(.small).buttonStyle(.link)
            }
        }
        .padding(14)
        .frame(height: 150)
        .background(RoundedRectangle(cornerRadius: 12).fill(Color(nsColor: .controlBackgroundColor)))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color(nsColor: .separatorColor), lineWidth: 0.5))
    }
}
