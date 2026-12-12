import Testing
import Foundation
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
