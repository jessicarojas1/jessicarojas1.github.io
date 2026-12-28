/// The single list of shipped utilities, in dashboard order.
@MainActor
enum ModuleCatalog {
    static func makeAll() -> [any PowerModule] {
        [
            FancyZonesModule(),
            ColorPickerModule(),
            AwakeModule(),
            RunModule(),
            TextExtractorModule(),
            ScreenRulerModule(),
            ZoomDrawModule(),
            MouseUtilitiesModule(),
            ImageResizerModule(),
            PowerRenameModule(),
            FileLocksmithModule(),
            HostsEditorModule(),
            AdvancedPasteModule(),
            KeyboardManagerModule(),
            WorkspacesModule(),
            ShortcutGuideModule(),
        ]
    }
}
