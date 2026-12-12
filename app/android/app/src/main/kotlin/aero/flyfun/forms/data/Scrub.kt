package aero.flyfun.forms.data

import aero.flyfun.forms.logic.DocumentResolver
import androidx.room.Dao
import androidx.room.Query
import androidx.room.Transaction
import java.time.Instant

/**
 * The SQL that blanks a tombstone's personal details, shared by [ScrubDao] and
 * the 2 -> 3 migration, which scrubs the tombstones written before it.
 *
 * A tombstone needs its id, `updatedAt` and `deletedAt` for the merge and
 * nothing else; the person's name, birth date, contact details and document
 * numbers go. `docType` and `isActive` are kept: they identify nobody.
 */
object ScrubSql {
    const val PERSON =
        "UPDATE person SET firstName = '', lastName = '', dateOfBirth = NULL, sex = NULL, " +
            "placeOfBirth = NULL, address = NULL, phone = NULL, email = NULL, isUsualCrew = 0"
    const val DOCUMENT =
        "UPDATE travel_document SET docNumber = '', issuingCountry = NULL, expiryDate = NULL"

    /** A deleted flight needs no document choices. */
    const val DELETED_FLIGHT_CHOICES =
        "UPDATE flight SET chosenDocNumbers = NULL WHERE deletedAt IS NOT NULL AND chosenDocNumbers IS NOT NULL"
}

/** A flight's per-person document choice, read without the rest of the row. */
data class FlightChoice(val id: String, val chosenDocNumbers: List<String>?)

/**
 * Removes what a deletion leaves behind (audit N4).
 *
 * A soft delete keeps the row so the deletion can travel in an export, but a
 * tombstone needs only its id and timestamps. Once a deletion can no longer be
 * undone its personal fields are blanked, and every flight forgets the
 * document numbers no live document holds any more.
 *
 * When: a person once their Undo has gone (`Deletions` in FlyFunApp); a
 * document at once, since it has no Undo; whatever an import deleted; and
 * everything at the first start of each process, which catches a process that
 * died while an Undo was on screen.
 */
@Dao
interface ScrubDao {

    @Query("${ScrubSql.PERSON} WHERE id = :id AND deletedAt IS NOT NULL")
    suspend fun scrubPerson(id: String)

    @Query("${ScrubSql.DOCUMENT} WHERE personId = :personId AND deletedAt IS NOT NULL")
    suspend fun scrubDocumentsOf(personId: String)

    @Query("${ScrubSql.DOCUMENT} WHERE id = :id AND deletedAt IS NOT NULL")
    suspend fun scrubDocument(id: String)

    @Query("${ScrubSql.PERSON} WHERE deletedAt IS NOT NULL")
    suspend fun scrubAllPeople()

    @Query("${ScrubSql.DOCUMENT} WHERE deletedAt IS NOT NULL")
    suspend fun scrubAllDocuments()

    @Query(ScrubSql.DELETED_FLIGHT_CHOICES)
    suspend fun clearDeletedFlightChoices()

    @Query("UPDATE travel_document SET deletedAt = :at, updatedAt = :at WHERE id = :id")
    suspend fun softDeleteDocument(id: String, at: Instant)

    @Query("SELECT docNumber FROM travel_document WHERE deletedAt IS NULL AND docNumber != ''")
    suspend fun liveDocNumbers(): List<String>

    @Query("SELECT id, chosenDocNumbers FROM flight WHERE deletedAt IS NULL AND chosenDocNumbers IS NOT NULL")
    suspend fun flightChoices(): List<FlightChoice>

    @Query("UPDATE flight SET chosenDocNumbers = :numbers, updatedAt = :at WHERE id = :id")
    suspend fun setFlightChoices(id: String, numbers: List<String>?, at: Instant)

    /**
     * Drop from every live flight the document numbers no live document holds.
     * A flight that changes is stamped [at], so the cleaned list wins the next
     * merge on the other device too.
     */
    @Transaction
    suspend fun pruneFlightChoices(at: Instant) {
        val held = liveDocNumbers().toSet()
        for (flight in flightChoices()) {
            val chosen = flight.chosenDocNumbers.orEmpty()
            val kept = DocumentResolver.keepingHeld(chosen, held)
            if (kept != chosen) setFlightChoices(flight.id, kept.ifEmpty { null }, at)
        }
    }

    /** A deleted person and the documents deleted with them, once Undo has gone. */
    @Transaction
    suspend fun purgePerson(id: String, at: Instant) {
        scrubPerson(id)
        scrubDocumentsOf(id)
        pruneFlightChoices(at)
    }

    /** Deleting a document has no Undo, so it is scrubbed in the same transaction. */
    @Transaction
    suspend fun deleteDocument(id: String, at: Instant) {
        softDeleteDocument(id, at)
        scrubDocument(id)
        pruneFlightChoices(at)
    }

    /**
     * A document's number was corrected from [from] to [to]: flights that chose
     * it follow, unless another live document still has the old number.
     */
    @Transaction
    suspend fun renameChoice(from: String, to: String, at: Instant) {
        if (from.isEmpty() || from == to) return
        if (from !in liveDocNumbers()) {
            for (flight in flightChoices()) {
                val chosen = flight.chosenDocNumbers.orEmpty()
                val renamed = DocumentResolver.renamingChoice(chosen, from, to)
                if (renamed != chosen) setFlightChoices(flight.id, renamed.ifEmpty { null }, at)
            }
        }
        pruneFlightChoices(at)
    }

    /** Every tombstone. Only where no Undo can be pending: see the class comment. */
    @Transaction
    suspend fun purgeAll(at: Instant) {
        scrubAllPeople()
        scrubAllDocuments()
        clearDeletedFlightChoices()
        pruneFlightChoices(at)
    }
}
