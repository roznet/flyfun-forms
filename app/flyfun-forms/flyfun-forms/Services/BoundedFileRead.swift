import Foundation

/// Reads a file the user picked, refusing one over a size limit before
/// reading any of it.
enum BoundedFileRead {
    /// Big enough for any people CSV or Move My Data file this app writes.
    static let defaultMaxBytes = 50 * 1024 * 1024

    struct TooLarge: LocalizedError, Equatable {
        let maxBytes: Int
        var errorDescription: String? {
            let megabytes = maxBytes / (1024 * 1024)
            return String(localized: "This file is too large to open (the limit is \(megabytes) MB).")
        }
    }

    static func data(contentsOf url: URL, maxBytes: Int = defaultMaxBytes) throws -> Data {
        let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize
        if let size, size > maxBytes { throw TooLarge(maxBytes: maxBytes) }
        // The size can still change between the check and the read, and some
        // providers report none: check what was actually read as well.
        let data = try Data(contentsOf: url)
        if data.count > maxBytes { throw TooLarge(maxBytes: maxBytes) }
        return data
    }
}
