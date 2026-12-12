package aero.flyfun.forms.data

import androidx.room.Room
import androidx.room.testing.MigrationTestHelper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Every migration runs against the exported schema of the version it starts
 * from. The database has no copy behind it, so a migration that loses a row or
 * fails Room's schema check on launch is unrecoverable for the pilot.
 */
@RunWith(AndroidJUnit4::class)
class MigrationTest {

    private val dbName = "migration-test.db"

    @get:Rule
    val helper = MigrationTestHelper(
        InstrumentationRegistry.getInstrumentation(),
        FlyFunDatabase::class.java,
    )

    @After
    fun tearDown() {
        InstrumentationRegistry.getInstrumentation().targetContext.deleteDatabase(dbName)
    }

    @Test
    fun migrate1To2KeepsFlightsWithNoChosenDocuments() = runTest {
        helper.createDatabase(dbName, 1).use { db ->
            db.execSQL(
                "INSERT INTO flight (id, departureInstant, arrivalInstant, originICAO, destinationICAO, " +
                    "nature, legOrder, updatedAt) VALUES ('f1', 1790000000000, 1790006000000, 'LFMD', 'EGTF', " +
                    "'private', 0, 1790000000000)",
            )
        }

        helper.runMigrationsAndValidate(dbName, 2, true, FlyFunDatabase.MIGRATION_1_2).close()

        // Opened through Room, so the entity mapping is checked as well as the SQL.
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val db = Room.databaseBuilder(context, FlyFunDatabase::class.java, dbName)
            .addMigrations(FlyFunDatabase.MIGRATION_1_2, FlyFunDatabase.MIGRATION_2_3)
            .build()
        try {
            val flight = db.flightDao().byId("f1")
            assertNotNull(flight)
            assertEquals("EGTF", flight!!.destinationICAO)
            assertNull(flight.chosenDocNumbers)

            db.flightDao().upsert(flight.copy(chosenDocNumbers = listOf("ZZ1234567")))
            assertEquals(listOf("ZZ1234567"), db.flightDao().byId("f1")?.chosenDocNumbers)
        } finally {
            db.close()
        }
    }

    @Test
    fun migrate2To3ScrubsTombstonesAndKeepsLiveRows() = runTest {
        helper.createDatabase(dbName, 2).use { db ->
            db.execSQL(
                "INSERT INTO person (id, firstName, lastName, dateOfBirth, email, isUsualCrew, updatedAt, deletedAt) " +
                    "VALUES ('gone', 'Sample', 'Deleted', '1980-01-01', 'nobody@example.invalid', 1, 1790000000000, 1790000000000)",
            )
            db.execSQL(
                "INSERT INTO person (id, firstName, lastName, isUsualCrew, updatedAt) " +
                    "VALUES ('kept', 'Sample', 'Live', 0, 1790000000000)",
            )
            db.execSQL(
                "INSERT INTO travel_document (id, personId, docType, docNumber, issuingCountry, expiryDate, isActive, updatedAt, deletedAt) " +
                    "VALUES ('d-gone', 'gone', 'Passport', 'XX0000001', 'UTO', '2030-01-01', 1, 1790000000000, 1790000000000)",
            )
            db.execSQL(
                "INSERT INTO travel_document (id, personId, docType, docNumber, isActive, updatedAt) " +
                    "VALUES ('d-kept', 'kept', 'Passport', 'XX0000002', 1, 1790000000000)",
            )
            db.execSQL(
                "INSERT INTO flight (id, departureInstant, arrivalInstant, originICAO, destinationICAO, nature, legOrder, " +
                    "chosenDocNumbers, updatedAt, deletedAt) VALUES ('f-gone', 1790000000000, 1790006000000, 'LFMD', 'EGTF', " +
                    "'private', 0, '[\"XX0000001\"]', 1790000000000, 1790000000000)",
            )
        }

        helper.runMigrationsAndValidate(dbName, 3, true, FlyFunDatabase.MIGRATION_1_2, FlyFunDatabase.MIGRATION_2_3).close()

        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val db = Room.databaseBuilder(context, FlyFunDatabase::class.java, dbName)
            .addMigrations(FlyFunDatabase.MIGRATION_1_2, FlyFunDatabase.MIGRATION_2_3)
            .build()
        try {
            val gone = db.personDao().byId("gone")!!
            assertEquals("", gone.person.firstName)
            assertEquals("", gone.person.lastName)
            assertNull(gone.person.dateOfBirth)
            assertNull(gone.person.email)
            assertNotNull(gone.person.deletedAt)
            assertEquals("", gone.documents.single().docNumber)
            assertNull(gone.documents.single().expiryDate)
            assertEquals("Live", db.personDao().byId("kept")!!.person.lastName)
            assertEquals("XX0000002", db.travelDocumentDao().byId("d-kept")!!.docNumber)
            assertNull(db.flightDao().byId("f-gone")!!.chosenDocNumbers)
        } finally {
            db.close()
        }
    }
}
