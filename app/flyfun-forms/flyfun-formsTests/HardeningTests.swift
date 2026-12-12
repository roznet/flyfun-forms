import Testing
import Foundation
import CoreGraphics
import ImageIO
@testable import flyfun_forms

@Suite("Web form fills only on the form's own site")
struct WebFormOriginTests {
    let plan = URL(string: "https://forms.example.test/public/bookout?embedded=true")!

    @Test("Same host over https is the form's site")
    func sameHost() {
        #expect(WebFormOrigin.isFormSite(URL(string: "https://forms.example.test/confirm"), of: plan))
        #expect(WebFormOrigin.isFormSite(URL(string: "https://FORMS.example.test/"), of: plan))
    }

    @Test("Another host, plain http or no URL is not")
    func otherHosts() {
        #expect(!WebFormOrigin.isFormSite(URL(string: "https://other.example.test/"), of: plan))
        #expect(!WebFormOrigin.isFormSite(URL(string: "https://example.test/"), of: plan))
        #expect(!WebFormOrigin.isFormSite(URL(string: "https://forms.example.test.evil.test/"), of: plan))
        #expect(!WebFormOrigin.isFormSite(URL(string: "http://forms.example.test/"), of: plan))
        #expect(!WebFormOrigin.isFormSite(URL(string: "about:blank"), of: plan))
        #expect(!WebFormOrigin.isFormSite(nil, of: plan))
    }
}

@Suite("CSV export cells")
struct CSVFieldTests {
    @Test("Plain cells are unchanged")
    func plain() {
        #expect(CSVExportDocument.csvField("Zztest") == "Zztest")
        #expect(CSVExportDocument.csvField("") == "")
        #expect(CSVExportDocument.csvField("1990-01-01") == "1990-01-01")
    }

    @Test("Cells a spreadsheet would run as a formula start with a quote")
    func formulas() {
        #expect(CSVExportDocument.csvField("=1+1") == "'=1+1")
        #expect(CSVExportDocument.csvField("+1") == "'+1")
        #expect(CSVExportDocument.csvField("-1") == "'-1")
        #expect(CSVExportDocument.csvField("@SUM(A1)") == "'@SUM(A1)")
        #expect(CSVExportDocument.csvField("\tx") == "'\tx")
        #expect(CSVExportDocument.csvField("\rx") == "\"'\rx\"")
        #expect(CSVExportDocument.csvField("=A1,B1") == "\"'=A1,B1\"")
    }

    @Test("Separators and quotes are still quoted")
    func quoting() {
        #expect(CSVExportDocument.csvField("a,b") == "\"a,b\"")
        #expect(CSVExportDocument.csvField("say \"hi\"") == "\"say \"\"hi\"\"\"")
        #expect(CSVExportDocument.csvField("a\r\nb") == "\"a\r\nb\"")
    }
}

@Suite("Scan and import size limits")
struct InputLimitTests {

    private func pngData(width: Int, height: Int) throws -> Data {
        let space = CGColorSpace(name: CGColorSpace.sRGB)!
        let context = try #require(CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        context.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        let image = try #require(context.makeImage())
        let data = NSMutableData()
        let destination = try #require(CGImageDestinationCreateWithData(data, "public.png" as CFString, 1, nil))
        CGImageDestinationAddImage(destination, image, nil)
        #expect(CGImageDestinationFinalize(destination))
        return data as Data
    }

    @Test("At most five PDF pages are scanned")
    func pageCap() {
        #expect(ImageOCRManager.pagesToScan(pageCount: 1) == 1)
        #expect(ImageOCRManager.pagesToScan(pageCount: 5) == 5)
        #expect(ImageOCRManager.pagesToScan(pageCount: 400) == 5)
    }

    @Test("PDF pages render at 300 dpi up to 3000 px on the longest side")
    func renderScaleCap() {
        let card = CGSize(width: 243, height: 153)
        #expect(abs(ImageOCRManager.renderScale(for: card) - 300.0 / 72.0) < 1e-9)
        // A4 at 300 dpi would be 3508 px tall.
        let a4 = CGSize(width: 595, height: 842)
        #expect(abs(a4.height * ImageOCRManager.renderScale(for: a4) - 3000) < 0.5)
        let poster = CGSize(width: 14_400, height: 14_400)
        #expect(abs(poster.width * ImageOCRManager.renderScale(for: poster) - 3000) < 0.5)
    }

    @Test("Images are decoded no larger than 3000 px")
    func downsamples() throws {
        let image = try #require(ImageOCRManager.downsampledImage(from: try pngData(width: 4000, height: 1000)))
        #expect(max(image.width, image.height) <= 3000)
        let small = try #require(ImageOCRManager.downsampledImage(from: try pngData(width: 800, height: 600)))
        #expect(small.width == 800 && small.height == 600)
    }

    @Test("Image data over the byte limit is refused before decoding")
    func imageByteCap() {
        let manager = ImageOCRManager()
        manager.scan(imageData: Data(count: ImageOCRManager.maxInputBytes + 1))
        #expect(manager.status == .tooLarge)
    }

    @Test("A picked file over the limit is refused, one under it is read")
    func boundedRead() throws {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("bounded-\(UUID().uuidString).bin")
        try Data(count: 2048).write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }

        #expect(throws: BoundedFileRead.TooLarge(maxBytes: 1024)) {
            try BoundedFileRead.data(contentsOf: url, maxBytes: 1024)
        }
        #expect(try BoundedFileRead.data(contentsOf: url, maxBytes: 4096).count == 2048)
    }
}

@Suite("Imported timestamps from the future")
struct FutureTimestampTests {
    let now = InterchangeTime.parse("2026-12-01T12:00:00Z")!
    let past = "2026-11-30T08:00:00Z"
    let soon = "2026-12-02T06:00:00Z"   // inside the one-day skew
    let far = "2099-01-01T00:00:00Z"

    private func decode(_ json: String) throws -> InterchangeDocument {
        try InterchangeMerge.decode(Data(json.utf8), now: now)
    }

    @Test("updatedAt and deletedAt more than a day ahead become now")
    func clampsFarFuture() throws {
        let document = try decode("""
            {"format":"flyfun-forms/data","version":1,"exportedAt":"\(past)",
             "people":[{"id":"a","updatedAt":"\(far)"},{"id":"b","updatedAt":"\(far)","deletedAt":"\(far)"}],
             "flights":[{"id":"f","departureInstant":"\(far)","arrivalInstant":"\(far)","updatedAt":"\(far)"}]}
            """)
        let nowString = InterchangeTime.format(now)
        #expect(document.people.map(\.updatedAt) == [nowString, nowString])
        #expect(document.people.last?.deletedAt == nowString)
        #expect(document.flights.first?.updatedAt == nowString)
        // Only the versioning timestamps: a flight may well be planned years ahead.
        #expect(document.flights.first?.departureInstant == far)
    }

    @Test("Past timestamps and small clock skew are kept")
    func keepsReasonable() throws {
        let document = try decode("""
            {"format":"flyfun-forms/data","version":1,"exportedAt":"\(past)",
             "people":[{"id":"a","updatedAt":"\(past)"},{"id":"b","updatedAt":"\(soon)"}]}
            """)
        #expect(document.people.map(\.updatedAt) == [past, soon])
    }

    @Test("A clamped record no longer beats a later local edit")
    func clampedLosesToLaterEdit() throws {
        let document = try decode("""
            {"format":"flyfun-forms/data","version":1,"exportedAt":"\(past)",
             "people":[{"id":"a","updatedAt":"\(far)"}]}
            """)
        let local = [PersonRecord(id: "a", updatedAt: "2026-12-01T13:00:00Z")]
        let outcome = InterchangeMerge.merge(local: local, incoming: document.people)
        #expect(outcome.update.isEmpty)
        #expect(outcome.unchanged == 1)
    }
}

@Suite("Staged export copies")
struct ExportStagingTests {
    @Test("Copies with the export names are removed, other files are kept")
    func removesStagedCopies() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent("staging-\(UUID().uuidString)", isDirectory: true)
        let nested = root.appendingPathComponent("a/b", isDirectory: true)
        try fm.createDirectory(at: nested, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: root) }
        let staged = nested.appendingPathComponent("flyfun-forms-export.json")
        let other = nested.appendingPathComponent("keep.json")
        try Data("{}".utf8).write(to: staged)
        try Data("{}".utf8).write(to: other)

        let removed = ExportStaging.removeCopies(named: ["flyfun-forms-export.json"], under: [root])
        #expect(removed == 1)
        #expect(!fm.fileExists(atPath: staged.path))
        #expect(fm.fileExists(atPath: other.path))
    }
}
