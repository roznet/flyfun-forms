import Foundation

/// Removes copies of a Move My Data export left in the app's own temporary
/// and caches directories.
///
/// The app hands `fileExporter` the bytes in memory and never writes the file
/// itself, but the system's export picker needs a file to work from and may
/// stage one in the app's container. The plaintext GDPR copy holds every
/// passport in the app, so whatever was staged goes once the export is done
/// (or cancelled), and at launch in case the app was killed in between.
enum ExportStaging {

    /// How deep under each directory to look. Staged copies sit in a
    /// directory or two of their own, not deep in a cache.
    static let maxDepth = 4

    /// Deletes every file named one of `names` under `directories`. Returns
    /// how many it deleted.
    @discardableResult
    static func removeCopies(named names: Set<String>, under directories: [URL]) -> Int {
        let fm = FileManager.default
        var removed = 0
        for directory in directories {
            guard let enumerator = fm.enumerator(
                at: directory, includingPropertiesForKeys: [.isRegularFileKey], options: [],
                errorHandler: { _, _ in true }
            ) else { continue }
            for case let url as URL in enumerator {
                if enumerator.level >= maxDepth { enumerator.skipDescendants() }
                guard names.contains(url.lastPathComponent),
                      (try? url.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true
                else { continue }
                if (try? fm.removeItem(at: url)) != nil { removed += 1 }
            }
        }
        return removed
    }

    /// The app's own scratch directories.
    static var scratchDirectories: [URL] {
        var result = [FileManager.default.temporaryDirectory]
        if let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first {
            result.append(caches)
        }
        return result
    }

    /// The step after an export, and at launch.
    static func removeStagedExports() {
        removeCopies(
            named: [MoveMyDataFlow.plainFilename, MoveMyDataFlow.encryptedFilename],
            under: scratchDirectories
        )
    }
}
