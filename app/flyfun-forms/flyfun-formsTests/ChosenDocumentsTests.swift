import Testing
import Foundation
import SwiftData
@testable import flyfun_forms

private func makeTestContainer() throws -> ModelContainer {
    let config = ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none)
    return try ModelContainer(for: AppSchema.schema, configurations: config)
}

@Suite("Flight document choices are pruned")
@MainActor
struct ChosenDocumentsTests {

    init() {
        UpdateStamper.install()
    }

    /// A person with one passport per number, on a fresh flight that chose
    /// all of them.
    private func setUp(_ context: ModelContext, numbers: [String]) -> (Person, [TravelDocument], Flight) {
        let person = Person(firstName: "Zz", lastName: "Zztest")
        context.insert(person)
        let documents = numbers.map { number in
            let doc = TravelDocument(docType: "Passport", docNumber: number, issuingCountry: "ZZZ")
            doc.person = person
            context.insert(doc)
            return doc
        }
        let flight = Flight()
        flight.crew = [person]
        flight.chosenDocNumbers = numbers
        context.insert(flight)
        return (person, documents, flight)
    }

    // MARK: - Pure helpers

    @Test("kept keeps order and drops unmatched numbers")
    func keptFilters() {
        #expect(ChosenDocuments.kept(["A", "B", "C"], active: ["C", "A"]) == ["A", "C"])
        #expect(ChosenDocuments.kept(["A"], active: []) == [])
    }

    @Test("renamed replaces, removes on empty and never duplicates")
    func renamedRules() {
        #expect(ChosenDocuments.renamed(["A", "B"], from: "A", to: "A2") == ["A2", "B"])
        #expect(ChosenDocuments.renamed(["A", "B"], from: "A", to: "") == ["B"])
        #expect(ChosenDocuments.renamed(["A", "B"], from: "A", to: "B") == ["B"])
    }

    // MARK: - Delete and edit

    @Test("Deleting a document removes its number from flights")
    func deleteDocumentPrunes() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (_, documents, flight) = setUp(context, numbers: ["TEST-A", "TEST-B"])
        try context.save()

        context.deleteRecordingTombstone(documents[0])
        try context.save()

        #expect(flight.chosenDocNumbers == ["TEST-B"])
    }

    @Test("Deleting a person removes all their numbers from flights")
    func deletePersonPrunes() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (person, _, flight) = setUp(context, numbers: ["TEST-A", "TEST-B"])
        let other = Flight()
        other.chosenDocNumbers = ["TEST-B"]
        context.insert(other)
        try context.save()

        context.deleteRecordingTombstone(person)
        try context.save()

        #expect(flight.chosenDocNumbers == nil)
        #expect(other.chosenDocNumbers == nil)
    }

    @Test("A number another active document still has is kept")
    func sharedNumberKept() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (_, documents, flight) = setUp(context, numbers: ["TEST-A"])
        let twin = TravelDocument(docType: "Passport", docNumber: "TEST-A", issuingCountry: "ZZZ")
        twin.person = Person(firstName: "Yy", lastName: "Zztest")
        context.insert(twin)
        try context.save()

        context.deleteRecordingTombstone(documents[0])
        try context.save()

        #expect(flight.chosenDocNumbers == ["TEST-A"])
    }

    @Test("Editing a number moves flights to the new number")
    func renameFollows() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (_, documents, flight) = setUp(context, numbers: ["TEST-A", "TEST-B"])
        try context.save()

        documents[0].docNumber = "TEST-A2"
        context.renameChosenDocNumber(from: "TEST-A", to: "TEST-A2", of: documents[0])
        #expect(flight.chosenDocNumbers == ["TEST-A2", "TEST-B"])

        documents[0].docNumber = ""
        context.renameChosenDocNumber(from: "TEST-A2", to: "", of: documents[0])
        #expect(flight.chosenDocNumbers == ["TEST-B"])
    }

    // MARK: - Copy forward

    @Test("Copying a flight carries only numbers of active documents on board")
    func copyForwardFilters() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (_, documents, flight) = setUp(context, numbers: ["TEST-A", "TEST-B"])
        documents[1].isActive = false
        flight.chosenDocNumbers = ["TEST-A", "TEST-B", "TEST-GONE"]

        let next = Flight()
        flight.copyCommon(to: next)
        #expect(next.chosenDocNumbers == ["TEST-A"])

        documents[0].isActive = false
        let empty = Flight()
        flight.copyCommon(to: empty)
        #expect(empty.chosenDocNumbers == nil)
    }

    // MARK: - Launch sweep

    @Test("The sweep waits a day on this device, then drops unmatched numbers without stamping")
    func sweepWaitsThenPrunes() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (_, _, flight) = setUp(context, numbers: ["TEST-A"])
        flight.chosenDocNumbers = ["TEST-A", "TEST-GONE"]
        try context.save()
        try UpdateStamper.withoutStamping {
            flight.updatedAt = nil
            try context.save()
        }
        let uuid = try #require(flight.uuid)
        let start = Date(timeIntervalSince1970: 1_800_000_000)
        var firstSeen: [UUID: Date] = [:]

        #expect(try ChosenDocuments.sweep(in: context, firstSeen: &firstSeen, now: start) == 0)
        #expect(flight.chosenDocNumbers == ["TEST-A", "TEST-GONE"])
        #expect(firstSeen[uuid] == start)

        let later = start.addingTimeInterval(ChosenDocuments.sweepMargin + 1)
        #expect(try ChosenDocuments.sweep(in: context, firstSeen: &firstSeen, now: later) == 1)
        #expect(flight.chosenDocNumbers == ["TEST-A"])
        #expect(flight.updatedAt == nil)
        #expect(firstSeen.isEmpty)
        #expect(!context.hasChanges)
    }

    @Test("The sweep forgets a flight whose document arrived meanwhile")
    func sweepForgetsResolved() throws {
        let container = try makeTestContainer()
        let context = container.mainContext
        let (person, _, flight) = setUp(context, numbers: ["TEST-A"])
        flight.chosenDocNumbers = ["TEST-A", "TEST-LATE"]
        try context.save()
        let start = Date(timeIntervalSince1970: 1_800_000_000)
        var firstSeen: [UUID: Date] = [:]
        try ChosenDocuments.sweep(in: context, firstSeen: &firstSeen, now: start)
        #expect(firstSeen.count == 1)

        let late = TravelDocument(docType: "Passport", docNumber: "TEST-LATE", issuingCountry: "ZZZ")
        late.person = person
        context.insert(late)
        try context.save()

        let later = start.addingTimeInterval(ChosenDocuments.sweepMargin + 1)
        #expect(try ChosenDocuments.sweep(in: context, firstSeen: &firstSeen, now: later) == 0)
        #expect(flight.chosenDocNumbers == ["TEST-A", "TEST-LATE"])
        #expect(firstSeen.isEmpty)
    }
}
