import Foundation
import SwiftData
import SwiftUI

// `Flight.chosenDocNumbers` holds raw document numbers, synced through
// CloudKit and written to export files. A number that no longer names an
// active document is personal data with no use left, so it is dropped:
// when a document is deleted or its number edited, when a flight's choices
// are copied to a new flight, and by a launch sweep for anything that
// arrived some other way (another device, an older build, an import).

enum ChosenDocuments {

    /// `numbers` reduced to those in `active`, order kept.
    static func kept(_ numbers: [String], active: Set<String>) -> [String] {
        numbers.filter { active.contains($0) }
    }

    /// The numbers of `documents` that a flight may name: active, non-empty,
    /// not deleted.
    static func activeNumbers<S: Sequence>(of documents: S) -> Set<String> where S.Element == TravelDocument {
        Set(documents.filter { $0.isActive && !$0.isDeleted && !$0.docNumber.isEmpty }.map(\.docNumber))
    }

    /// `numbers` with `old` replaced by `new` (or removed when `new` is
    /// empty), without duplicating `new`.
    static func renamed(_ numbers: [String], from old: String, to new: String) -> [String] {
        var result: [String] = []
        for number in numbers {
            let value = number == old ? new : number
            if !value.isEmpty, !result.contains(value) { result.append(value) }
        }
        return result
    }

    // MARK: - Launch sweep

    /// How long a flight must have carried a number with no active document,
    /// as seen on this device, before the sweep drops it. Same reason as
    /// `StableRecords.orphanMargin`: on a fresh device CloudKit can deliver a
    /// flight before the documents it names, and pruning then would sync the
    /// loss back to every device.
    static let sweepMargin: TimeInterval = 24 * 60 * 60

    /// Drops chosen numbers that match no active document in the store.
    ///
    /// `firstSeen` (flight uuid → when this device first saw it with an
    /// unmatched number) comes back holding only the flights still waiting.
    /// Saves without stamping `updatedAt`: a cleanup, not an edit. Returns how
    /// many flights it changed.
    @MainActor
    @discardableResult
    static func sweep(
        in context: ModelContext,
        firstSeen: inout [UUID: Date],
        now: Date = .now
    ) throws -> Int {
        let active = activeNumbers(of: try context.fetch(FetchDescriptor<TravelDocument>()))
        let cutoff = now.addingTimeInterval(-sweepMargin)
        var waiting: [UUID: Date] = [:]
        var changed = 0
        for flight in try context.fetch(FetchDescriptor<Flight>()) {
            let numbers = flight.chosenDocNumberList
            let keep = kept(numbers, active: active)
            guard keep.count != numbers.count else { continue }
            guard let uuid = flight.uuid else { continue }
            let seen = firstSeen[uuid] ?? now
            if seen <= cutoff {
                flight.chosenDocNumbers = keep.isEmpty ? nil : keep
                changed += 1
            } else {
                waiting[uuid] = seen
            }
        }
        firstSeen = waiting
        if changed > 0 {
            try UpdateStamper.withoutStamping { try context.save() }
        }
        return changed
    }

    private static let firstSeenKey = "chosenDocNumbersFirstSeen"

    /// The launch step: `sweep` with `firstSeen` kept in `defaults`. Only
    /// flight uuids and dates are stored there, never a number.
    @MainActor
    static func sweep(in context: ModelContext, defaults: UserDefaults) throws {
        var firstSeen = UUIDDates.load(firstSeenKey, from: defaults)
        defer { UUIDDates.store(firstSeen, as: firstSeenKey, in: defaults) }
        try sweep(in: context, firstSeen: &firstSeen)
    }
}

/// A `[UUID: Date]` kept in UserDefaults, as the launch cleanups need.
enum UUIDDates {
    static func load(_ key: String, from defaults: UserDefaults) -> [UUID: Date] {
        let stored = defaults.dictionary(forKey: key) as? [String: Date] ?? [:]
        var result: [UUID: Date] = [:]
        for (string, date) in stored {
            if let uuid = UUID(uuidString: string) { result[uuid] = date }
        }
        return result
    }

    static func store(_ values: [UUID: Date], as key: String, in defaults: UserDefaults) {
        if values.isEmpty {
            defaults.removeObject(forKey: key)
        } else {
            var stored: [String: Date] = [:]
            for (uuid, date) in values { stored[uuid.uuidString] = date }
            defaults.set(stored, forKey: key)
        }
    }
}

extension Flight {
    /// The chosen numbers that still name an active document of someone on
    /// board: what may be carried to a new flight with the same people.
    var liveChosenDocNumbers: [String] {
        let documents = (crewList + passengerList).flatMap(\.documentList)
        return ChosenDocuments.kept(chosenDocNumberList, active: ChosenDocuments.activeNumbers(of: documents))
    }
}

extension ModelContext {
    /// Active, non-deleted documents with `number`, other than `excluding`.
    private func otherActiveDocuments(numbered number: String, excluding: TravelDocument?) throws -> [TravelDocument] {
        let pending = Set(deletedModelsArray.map { $0.persistentModelID })
        let descriptor = FetchDescriptor<TravelDocument>(predicate: #Predicate { $0.docNumber == number })
        return try fetch(descriptor).filter {
            $0.isActive && !$0.isDeleted && !pending.contains($0.persistentModelID)
                && $0.persistentModelID != excluding?.persistentModelID
        }
    }

    /// After `document` is deleted: removes its number from every flight,
    /// unless another active document still has it.
    func forgetChosenDocNumber(_ number: String, of document: TravelDocument) {
        guard !number.isEmpty,
              let others = try? otherActiveDocuments(numbered: number, excluding: document),
              others.isEmpty,
              let flights = try? fetch(FetchDescriptor<Flight>()) else { return }
        for flight in flights where flight.chosenDocNumberList.contains(number) {
            let keep = flight.chosenDocNumberList.filter { $0 != number }
            flight.chosenDocNumbers = keep.isEmpty ? nil : keep
        }
    }

    /// After `document`'s number changed from `old` to `new`: flights that
    /// chose it by the old number now name the new one. Left alone when
    /// another active document still has the old number.
    func renameChosenDocNumber(from old: String, to new: String, of document: TravelDocument) {
        guard !old.isEmpty, old != new,
              let others = try? otherActiveDocuments(numbered: old, excluding: document),
              others.isEmpty,
              let flights = try? fetch(FetchDescriptor<Flight>()) else { return }
        for flight in flights where flight.chosenDocNumberList.contains(old) {
            let updated = ChosenDocuments.renamed(flight.chosenDocNumberList, from: old, to: new)
            flight.chosenDocNumbers = updated.isEmpty ? nil : updated
        }
    }
}

extension View {
    /// Keeps flights' document choices on `document` when its number is
    /// edited here; see `renameChosenDocNumber`. Keyed on the document too,
    /// so a view reused for another document is not read as an edit.
    func followsDocumentNumber(_ document: TravelDocument, in context: ModelContext) -> some View {
        onChange(of: DocumentNumberKey(id: document.persistentModelID, number: document.docNumber)) { old, new in
            guard old.id == new.id else { return }
            context.renameChosenDocNumber(from: old.number, to: new.number, of: document)
        }
    }
}

private struct DocumentNumberKey: Equatable {
    let id: PersistentIdentifier
    let number: String
}
