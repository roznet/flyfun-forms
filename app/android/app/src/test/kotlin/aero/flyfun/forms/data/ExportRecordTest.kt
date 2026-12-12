package aero.flyfun.forms.data

import aero.flyfun.forms.logic.InterchangeDocument
import aero.flyfun.forms.logic.InterchangeMerge
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.Instant
import java.time.LocalDate

/** Audit N4: a deleted row leaves the device as a bare tombstone. */
class ExportRecordTest {

    private val updated = Instant.parse("2026-09-01T10:00:00Z")
    private val deleted = Instant.parse("2026-09-19T10:00:00Z")

    private val person = PersonEntity(
        id = "p1", firstName = "Sample", lastName = "Traveller", dateOfBirth = LocalDate.of(1980, 1, 1),
        sex = "F", placeOfBirth = "Placeholder", address = "1 Example Street", phone = "+00 0000",
        email = "nobody@example.invalid", isUsualCrew = true, updatedAt = updated,
    )
    private val document = TravelDocumentEntity(
        id = "d1", personId = "p1", docNumber = "XX0000000", issuingCountry = "UTO",
        expiryDate = LocalDate.of(2030, 1, 1), updatedAt = updated,
    )

    @Test
    fun `a live person is exported in full`() {
        val record = person.toExportRecord()
        assertEquals("Sample", record.firstName)
        assertEquals("XX0000000", document.toExportRecord().docNumber)
    }

    @Test
    fun `a deleted person and document are exported as id and timestamps only`() {
        val p = person.copy(deletedAt = deleted).toExportRecord()
        assertEquals("p1", p.id)
        assertEquals("", p.firstName)
        assertEquals("", p.lastName)
        assertNull(p.dateOfBirth)
        assertNull(p.email)
        assertFalse(p.isUsualCrew)
        assertEquals(deleted.toString(), p.updatedAt)
        assertEquals(deleted.toString(), p.deletedAt)

        val d = document.copy(deletedAt = deleted).toExportRecord()
        assertEquals("", d.docNumber)
        assertEquals("", d.personId)
        assertNull(d.issuingCountry)
        assertNull(d.expiryDate)

        val text = InterchangeMerge.encode(
            InterchangeDocument(exportedAt = deleted.toString(), people = listOf(p), travelDocuments = listOf(d)),
        )
        listOf("Sample", "Traveller", "1980-01-01", "XX0000000", "UTO", "example").forEach {
            assertFalse("$it leaked into the export", text.contains(it))
        }
    }

    @Test
    fun `a deleted flight drops its details and document choices`() {
        val flight = FlightEntity(
            id = "f1", departureInstant = updated, arrivalInstant = updated, originICAO = "LFMD",
            observations = "free text", chosenDocNumbers = listOf("XX0000000"), updatedAt = updated, deletedAt = deleted,
        ).toExportRecord()
        assertNull(flight.chosenDocNumbers)
        assertNull(flight.observations)
        assertEquals("", flight.originICAO)
        assertEquals(deleted.toString(), flight.departureInstant)
    }
}
