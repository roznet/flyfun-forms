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
