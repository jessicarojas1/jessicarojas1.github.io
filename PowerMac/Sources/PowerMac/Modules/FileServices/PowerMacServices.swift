import AppKit

/// NSServices provider for Finder's Services / Quick Actions menu.
///
/// The integrator sets `NSApp.servicesProvider = PowerMacServices.shared` at launch
/// and declares the services in Info.plist (NSMessage = method name below,
/// NSSendFileTypes = public.image / public.item). AppKit invokes these on the main thread.
@MainActor
final class PowerMacServices: NSObject {
    static let shared = PowerMacServices()

    @objc func resizeImages(_ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        dispatch(pboard, error: error, moduleID: "imageResizer") { (m: ImageResizerModule, urls) in m.open(with: urls) }
    }

    @objc func renameFiles(_ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        dispatch(pboard, error: error, moduleID: "powerRename") { (m: PowerRenameModule, urls) in m.open(with: urls) }
    }

    @objc func whatIsUsingThis(_ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        dispatch(pboard, error: error, moduleID: "fileLocksmith") { (m: FileLocksmithModule, urls) in m.open(with: urls) }
    }

    private func dispatch<M>(_ pboard: NSPasteboard, error: AutoreleasingUnsafeMutablePointer<NSString?>,
                             moduleID: String, open: (M, [URL]) -> Void) {
        let urls = FileToolSupport.fileURLs(from: pboard)
        guard !urls.isEmpty else {
            error.pointee = "No files were passed to PowerMac." as NSString
            Log.error("services: \(moduleID) invoked without file URLs")
            return
        }
        guard let module = ModuleRegistry.shared.module(id: moduleID) as? M else {
            error.pointee = "This PowerMac tool is not available." as NSString
            Log.error("services: module \(moduleID) not registered")
            return
        }
        Log.info("services: \(moduleID) invoked with \(urls.count) item(s)")
        open(module, urls)
    }
}
