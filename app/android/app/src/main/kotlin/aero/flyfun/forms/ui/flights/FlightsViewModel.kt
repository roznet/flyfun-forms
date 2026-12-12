package aero.flyfun.forms.ui.flights

import aero.flyfun.forms.R
import aero.flyfun.forms.data.AircraftEntity
import aero.flyfun.forms.data.Airports
import aero.flyfun.forms.data.FlightEntity
import aero.flyfun.forms.data.FlightRepository
import aero.flyfun.forms.data.FormFiles
import aero.flyfun.forms.data.FormRequestBuilder
import aero.flyfun.forms.data.PeopleRepository
import aero.flyfun.forms.data.PersonEntity
import aero.flyfun.forms.data.TravelDocumentEntity
import aero.flyfun.forms.data.toResolvable
import aero.flyfun.forms.logic.DocumentResolver
import aero.flyfun.forms.logic.PeopleRanking
import aero.flyfun.forms.logic.EmailText
import aero.flyfun.forms.logic.FlightLegs
import aero.flyfun.forms.logic.FormSides
import aero.flyfun.forms.logic.Leg
import aero.flyfun.forms.net.EmailTextRequest
import aero.flyfun.forms.net.ExtraFieldValue
import aero.flyfun.forms.net.GenerateRequest
import aero.flyfun.forms.net.ApiClient
import aero.flyfun.forms.net.FillPlan
import aero.flyfun.forms.net.FormInfo
import aero.flyfun.forms.net.ServerValidationError
import aero.flyfun.forms.net.NotificationInfo
import aero.flyfun.forms.logic.AirportSummary
import aero.flyfun.forms.logic.RecentRoute
import aero.flyfun.forms.logic.RecentRoutes
import aero.flyfun.forms.logic.NextOccurrence
import aero.flyfun.forms.logic.FlightExchange
import aero.flyfun.forms.logic.ImportedRoute
import aero.flyfun.forms.logic.WeatherFlightSummary
import aero.flyfun.forms.net.WeatherImportException
import aero.flyfun.forms.net.exportFlight
import aero.flyfun.forms.net.listFlights
import android.content.res.Resources
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File
import java.time.Instant
import java.time.temporal.ChronoUnit

/**
 * The flight being edited, with who and what is on it.
 *
 * This is a draft: every edit lands here and nothing reaches the database until
 * [FlightsViewModel.save]. Schedule and aircraft used to save on the spot while
 * route and observations waited for Save, so Back kept half an edit.
 */
data class FlightDetail(
    val flight: FlightEntity,
    val aircraft: AircraftEntity? = null,
    val crew: List<PersonEntity> = emptyList(),
    val passengers: List<PersonEntity> = emptyList(),
    /** Named as the contact on forms; their phone and e-mail fill form fields. */
    val responsiblePerson: PersonEntity? = null,
    /** Not stored yet: + opens a draft, and only Save creates the row. */
    val isNew: Boolean = false,
)

/** An airport on the route, as far as it is known yet. */
data class AirportDetails(
    val summary: AirportSummary? = null,
    val timeZone: String? = null,
    val notice: NotificationInfo? = null,
)

/** Forms for one side of the flight. A local flight has two, for the one airport. */
data class AirportForms(
    val icao: String,
    val direction: String,
    val name: String = "",
    val forms: List<FormInfo> = emptyList(),
    val loading: Boolean = false,
    val error: String? = null,
)

/** One airport's forms as fetched, shared by both sides of a local flight. */
private sealed interface FetchedForms {
    data object Loading : FetchedForms
    data class Loaded(val name: String, val forms: List<FormInfo>) : FetchedForms
    data class Failed(val message: String) : FetchedForms
}

sealed interface GenerateState {
    data object Idle : GenerateState
    data class Working(val formId: String) : GenerateState
    data class Ready(val file: File, val label: String) : GenerateState
    data class Invalid(val errors: List<ServerValidationError>) : GenerateState
    data class Failed(val message: String) : GenerateState

    /** A web form's prefill plan, ready to open in a WebView. */
    data class WebPlan(val plan: FillPlan) : GenerateState

    /** A form ready to go to a mail app; the screen sends it once and clears this. */
    data class EmailReady(
        val file: File,
        val to: List<String>,
        val cc: List<String>,
        val subject: String,
        val body: String,
    ) : GenerateState
}

class FlightsViewModel(
    private val flights: FlightRepository,
    private val people: PeopleRepository,
    private val api: ApiClient,
    private val cacheDir: File,
    /** Read when an e-mail is written, so a change in Settings applies at once. */
    private val spokenLanguages: () -> Set<String> = { emptySet() },
    /** The bundled airport database; null where there is none (tests). */
    private val airports: Airports? = null,
    /** The app's (not an activity's) resources, for messages this shows; see strings.xml. */
    private val resources: Resources,
) : ViewModel() {

    val allFlights: StateFlow<List<FlightEntity>> =
        flights.observeFlights()
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    val aircraft: StateFlow<List<AircraftEntity>> =
        flights.observeAircraft()
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    private val _detail = MutableStateFlow<FlightDetail?>(null)
    val detail: StateFlow<FlightDetail?> = _detail.asStateFlow()

    /** The draft as last loaded or saved; the draft differs from it when there is something to lose. */
    private val baseline = MutableStateFlow<FlightDetail?>(null)

    val hasUnsavedChanges: StateFlow<Boolean> =
        combine(_detail, baseline) { draft, saved -> draft != null && draft != saved }
            .stateIn(viewModelScope, SharingStarted.Eagerly, false)

    private val fetched = MutableStateFlow<Map<String, FetchedForms>>(emptyMap())

    val airportForms: StateFlow<List<AirportForms>> =
        combine(_detail, fetched) { draft, byIcao ->
            val flight = draft?.flight ?: return@combine emptyList<AirportForms>()
            FormSides.of(flight.originICAO, flight.destinationICAO).map { side ->
                when (val result = byIcao[side.icao]) {
                    is FetchedForms.Loaded -> AirportForms(
                        icao = side.icao,
                        direction = side.direction,
                        name = result.name,
                        forms = FormSides.applicable(result.forms, side.direction, { it.isWebForm }, { it.direction }),
                    )
                    is FetchedForms.Failed -> AirportForms(side.icao, side.direction, error = result.message)
                    FetchedForms.Loading, null -> AirportForms(side.icao, side.direction, loading = true)
                }
            }
        }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    private val _airportInfo = MutableStateFlow<Map<String, AirportDetails>>(emptyMap())

    /**
     * What is known about each airport on the route, by ICAO: its name and
     * zone from the bundled database, and the notice the maps service has
     * for it. Filled in as each lookup lands.
     */
    val airportInfo: StateFlow<Map<String, AirportDetails>> = _airportInfo.asStateFlow()

    /** Routes flown before, newest first, for the route picker. */
    fun recentRoutes(needle: String): List<RecentRoute> = RecentRoutes.from(allFlights.value.map { it.toLeg() }, needle)

    suspend fun searchAirports(needle: String): List<AirportSummary> = airports?.search(needle).orEmpty()

    suspend fun airport(icao: String): AirportSummary? = airports?.airport(icao)

    private fun lookUpAirports(flight: FlightEntity) {
        listOf(flight.originICAO, flight.destinationICAO)
            .map { it.trim().uppercase() }
            .filter { it.length >= 3 && it !in _airportInfo.value }
            .distinct()
            .forEach { icao ->
                _airportInfo.update { it + (icao to AirportDetails()) }
                viewModelScope.launch {
                    val summary = airports?.airport(icao)
                    val zone = airports?.timeZone(icao)
                    _airportInfo.update { it + (icao to (it[icao] ?: AirportDetails()).copy(summary = summary, timeZone = zone)) }
                }
                viewModelScope.launch {
                    // Advice only: a notice that fails to load is left out, not reported.
                    val notice = runCatching { api.notifications.notification(icao) }.getOrNull()
                        ?.takeIf { it.found && !it.summary.isNullOrBlank() }
                    _airportInfo.update { it + (icao to (it[icao] ?: AirportDetails()).copy(notice = notice)) }
                }
            }
    }

    private val _generate = MutableStateFlow<GenerateState>(GenerateState.Idle)
    val generate: StateFlow<GenerateState> = _generate.asStateFlow()

    private var opened = false

    /**
     * Open a stored flight, or a new draft for [NEW_FLIGHT].
     *
     * Once per ViewModel: the screen calls this on every composition of its
     * route, including after rotation, and must not throw away the draft.
     */
    fun open(flightId: String) {
        if (opened) return
        opened = true
        viewModelScope.launch {
            val detail = if (flightId == NEW_FLIGHT) newDraft() else loadStored(flightId) ?: return@launch
            show(detail)
        }
    }

    private suspend fun loadStored(flightId: String): FlightDetail? {
        val flight = flights.flight(flightId) ?: return null
        return FlightDetail(
            flight = flight,
            aircraft = flight.aircraftId?.let { flights.aircraft(it) },
            crew = flights.crew(flightId),
            passengers = flights.passengers(flightId),
            responsiblePerson = flight.responsiblePersonId?.let { people.person(it)?.person },
        )
    }

    private suspend fun newDraft(): FlightDetail {
        val suggested = flights.suggestedAircraft()
        val departure = Instant.now().truncatedTo(ChronoUnit.HOURS).plus(1, ChronoUnit.DAYS)
        return FlightDetail(
            flight = FlightEntity(
                departureInstant = departure,
                arrivalInstant = departure.plus(2, ChronoUnit.HOURS),
                aircraftId = suggested?.id,
                // Seed the route from where the aircraft usually lives.
                originICAO = suggested?.usualBase.orEmpty(),
            ),
            aircraft = suggested,
            isNew = true,
        )
    }

    /**
     * Make [detail] the draft. It is compared against itself, so nothing is
     * unsaved yet - unless [unsaved], for a leg the pilot just asked for,
     * which Back should not drop without asking.
     */
    private fun show(detail: FlightDetail, unsaved: Boolean = false) {
        _detail.value = detail
        baseline.value = if (unsaved) null else detail
        _extraValues.value = emptyMap()
        fetchForms(detail.flight)
        lookUpAirports(detail.flight)
    }

    /** Apply an edit to the draft. Nothing is stored until [save]. */
    fun edit(transform: (FlightDetail) -> FlightDetail) {
        val before = _detail.value ?: return
        val after = transform(before)
        _detail.value = after
        if (after.flight.originICAO != before.flight.originICAO ||
            after.flight.destinationICAO != before.flight.destinationICAO
        ) {
            fetchForms(after.flight)
            lookUpAirports(after.flight)
        }
    }

    fun editFlight(transform: (FlightEntity) -> FlightEntity) = edit { it.copy(flight = transform(it.flight)) }

    /** Moving the departure carries an arrival on the same day along with it. */
    fun setDeparture(departure: Instant) = editFlight {
        it.copy(
            departureInstant = departure,
            arrivalInstant = FlightLegs.arrivalFollowing(it.departureInstant, departure, it.arrivalInstant),
        )
    }

    fun setAircraft(aircraftId: String?) = edit { detail ->
        detail.copy(
            flight = detail.flight.copy(aircraftId = aircraftId),
            aircraft = (aircraft.value + listOfNotNull(_stagedAircraft.value)).firstOrNull { it.id == aircraftId },
        )
    }

    fun setCrew(crew: List<PersonEntity>) = setPeople(crew, _detail.value?.passengers.orEmpty())

    fun setPassengers(passengers: List<PersonEntity>) = setPeople(_detail.value?.crew.orEmpty(), passengers)

    /** Crew in seat order (PIC first) and passengers; someone in both stays crew. */
    fun setPeople(crew: List<PersonEntity>, passengers: List<PersonEntity>) = edit { detail ->
        // Chosen, not imported: a later import leaves them alone.
        peopleFromImport = false
        val byId = (crew + passengers).associateBy { it.id }
        val (crewIds, passengerIds) = PeopleRanking.withoutDuplicates(crew.map { it.id }, passengers.map { it.id })
        detail.copy(crew = crewIds.map { byId.getValue(it) }, passengers = passengerIds.map { byId.getValue(it) })
    }

    /** Put someone on board as the picker would: usual crew as crew, everyone else as a passenger. */
    fun addPerson(person: PersonEntity) {
        val current = _detail.value ?: return
        if ((current.crew + current.passengers).any { it.id == person.id }) return
        if (person.isUsualCrew) setPeople(current.crew + person, current.passengers)
        else setPeople(current.crew, current.passengers + person)
    }

    /**
     * Use [document] for [person] on this flight, or go back to the automatic
     * choice with null. Port of the iOS document menu under a crew or
     * passenger row (`1173620`).
     */
    fun chooseDocument(person: PersonEntity, personDocuments: List<TravelDocumentEntity>, document: TravelDocumentEntity?) =
        editFlight { flight ->
            val updated = DocumentResolver.choosing(
                document?.toResolvable(),
                personDocuments.map { it.toResolvable() },
                flight.chosenDocNumbers.orEmpty(),
            )
            flight.copy(chosenDocNumbers = updated.ifEmpty { null })
        }

    /**
     * Swap in the stored copies of the people on the draft, after an edit
     * elsewhere (a person opened from the picker, say): forms are built from
     * these. Applied to the baseline as well, so it is not an unsaved change.
     */
    fun refreshPeople(stored: Map<String, PersonEntity>) {
        fun FlightDetail.refreshed() = copy(
            crew = crew.map { stored[it.id] ?: it },
            passengers = passengers.map { stored[it.id] ?: it },
            responsiblePerson = responsiblePerson?.let { stored[it.id] ?: it },
        )
        baseline.value = baseline.value?.refreshed()
        _detail.update { it?.refreshed() }
    }

    /** Also keeps `contact` in step, as iOS `setResponsiblePerson` does for older builds reading it. */
    fun setResponsiblePerson(person: PersonEntity?) = edit {
        it.copy(
            flight = it.flight.copy(responsiblePersonId = person?.id, contact = person?.phone),
            responsiblePerson = person,
        )
    }

    private val _extraValues = MutableStateFlow<Map<String, Map<String, ExtraFieldValue>>>(emptyMap())

    /**
     * What was entered in each form's own extra fields, by [formKey]. Held for
     * the screen only, as on iOS: they are per form and rarely reused.
     */
    val extraValues: StateFlow<Map<String, Map<String, ExtraFieldValue>>> = _extraValues.asStateFlow()

    fun setExtra(airport: String, formId: String, key: String, value: ExtraFieldValue?) {
        val formKey = formKey(airport, formId)
        _extraValues.update { all ->
            val current = all[formKey].orEmpty()
            all + (formKey to if (value == null) current - key else current + (key to value))
        }
    }

    private val _importSummary = MutableStateFlow<String?>(null)

    /** What the last import into a new flight brought in, shown under the import button. */
    val importSummary: StateFlow<String?> = _importSummary.asStateFlow()

    /**
     * Copy an earlier flight into the new one: its route, aircraft, people
     * and settings, rescheduled to the next time its time of day comes round,
     * read in the origin's zone. Port of iOS `FlightDraft(repeating:)`.
     *
     * People and settings are replaced, not merged, so a second import does
     * not leave the first one's crew on a customs form.
     */
    fun importPreviousFlight(flightId: String) = viewModelScope.launch {
        val source = loadStored(flightId) ?: return@launch
        val from = source.flight
        val zone = airports?.timeZone(from.originICAO)
        val (departure, arrival) = NextOccurrence.of(from.departureInstant, from.arrivalInstant, Instant.now(), zone)
        val chosen = carriedChoices(from.chosenDocNumbers, source.crew + source.passengers)
        edit { draft ->
            draft.copy(
                flight = draft.flight.copy(
                    originICAO = from.originICAO,
                    destinationICAO = from.destinationICAO,
                    departureInstant = departure,
                    arrivalInstant = arrival,
                    aircraftId = from.aircraftId,
                    nature = from.nature,
                    contact = from.contact,
                    observations = from.observations,
                    reasonForVisit = from.reasonForVisit,
                    responsiblePersonId = from.responsiblePersonId,
                    chosenDocNumbers = chosen,
                ),
                aircraft = source.aircraft,
                crew = source.crew,
                passengers = source.passengers,
                responsiblePerson = source.responsiblePerson,
            )
        }
        peopleFromImport = true
        _stagedAircraft.value = null
        _importSummary.value = resources.getString(
            R.string.flights_copied_from,
            from.originICAO.ifBlank { "????" },
            from.destinationICAO.ifBlank { "????" },
        )
    }

    /**
     * Whether the draft's people came from an import rather than the pilot:
     * the next import replaces those, and leaves a hand-picked crew alone.
     * iOS `NewFlightFlow.peopleCameFromImport`.
     */
    private var peopleFromImport = false

    private val _stagedAircraft = MutableStateFlow<AircraftEntity?>(null)

    /**
     * An aircraft an import named that is not on file yet. Offered with the
     * others, and stored only when the flight is: a cancelled import leaves
     * nothing behind (iOS `importedAircraft`).
     */
    val stagedAircraft: StateFlow<AircraftEntity?> = _stagedAircraft.asStateFlow()

    /**
     * A flight planned in FlyFun Weather: its route, schedule and aircraft.
     * Port of iOS `NewFlightFlow.apply(_:)` for a `FlightExchange`.
     *
     * The exchange carries no people, so an earlier import's people are
     * cleared (a customs form must not list a previous trip's crew), while a
     * crew the pilot chose stays. The form-level settings, which have no
     * editor in the new-flight flow, go back to a new flight's.
     */
    fun importWeather(exchange: FlightExchange) = viewModelScope.launch {
        val draft = _detail.value ?: return@launch
        val route = ImportedRoute.from(
            exchange,
            origin = draft.flight.originICAO,
            destination = draft.flight.destinationICAO,
            departure = draft.flight.departureInstant,
            arrival = draft.flight.arrivalInstant,
        )
        val registration = route.registration
        val onFile = registration?.let { flights.aircraftByRegistration(it) }
        val staged = if (registration != null && onFile == null) {
            _stagedAircraft.value?.takeIf { ImportedRoute.sameRegistration(it.registration, registration) }
                ?: AircraftEntity(registration = registration.uppercase(), type = route.aircraftType.orEmpty())
        } else {
            null
        }
        // No registration keeps the draft's aircraft (below), so it must keep
        // the staged one behind it too: dropping it would leave aircraftId
        // pointing at a row save() never writes, failing the foreign key.
        if (registration != null) _stagedAircraft.value = staged
        val fresh = FlightEntity(departureInstant = route.departure, arrivalInstant = route.arrival)
        val clearPeople = peopleFromImport
        edit { current ->
            val chosen = onFile ?: staged
            current.copy(
                flight = current.flight.copy(
                    originICAO = route.origin,
                    destinationICAO = route.destination,
                    departureInstant = route.departure,
                    arrivalInstant = route.arrival,
                    aircraftId = if (registration != null) chosen?.id else current.flight.aircraftId,
                    nature = fresh.nature,
                    contact = fresh.contact,
                    observations = fresh.observations,
                    reasonForVisit = fresh.reasonForVisit,
                    responsiblePersonId = null,
                    chosenDocNumbers = null,
                ),
                aircraft = if (registration != null) chosen else current.aircraft,
                crew = if (clearPeople) emptyList() else current.crew,
                passengers = if (clearPeople) emptyList() else current.passengers,
                responsiblePerson = null,
            )
        }
        peopleFromImport = false
        _importSummary.value = resources.getString(R.string.flights_imported_from_weather)
    }

    /** The pilot's FlyFun Weather flights, newest first; throws with a message to show. */
    suspend fun weatherFlights(): List<WeatherFlightSummary> = weatherCall { api.weather.listFlights() }

    /** One FlyFun Weather flight, ready for [importWeather]; throws with a message to show. */
    suspend fun weatherFlight(id: String): FlightExchange = weatherCall { api.weather.exportFlight(id) }

    /** A weather call, its failure worded in the app's language; network failures as for forms. */
    private suspend fun <T> weatherCall(call: suspend () -> T): T = try {
        call()
    } catch (e: WeatherImportException) {
        throw Exception(e.message(resources))
    } catch (e: java.io.IOException) {
        throw Exception(e.friendlyMessage(resources))
    }

    /** Store the draft: the flight row, then who is on it. */
    fun save(): Job = viewModelScope.launch {
        var draft = _detail.value ?: return@launch
        // An aircraft an import named becomes real with the flight - unless
        // one with that registration was added meanwhile.
        _stagedAircraft.value?.takeIf { it.id == draft.flight.aircraftId }?.let { staged ->
            val stored = flights.aircraftByRegistration(staged.registration)
                ?: staged.also { flights.saveAircraft(it) }
            _stagedAircraft.value = null
            val withAircraft = draft.copy(flight = draft.flight.copy(aircraftId = stored.id), aircraft = stored)
            if (_detail.compareAndSet(draft, withAircraft)) draft = withAircraft
        }
        val id = draft.flight.id
        flights.saveFlight(draft.flight)
        flights.setCrew(id, draft.crew.map { it.id })
        flights.setPassengers(id, draft.passengers.map { it.id })
        val stored = draft.copy(isNew = false)
        // Only if nothing was edited while this ran; a later edit stays unsaved.
        if (_detail.compareAndSet(draft, stored)) baseline.value = stored
    }

    fun delete(id: String) = viewModelScope.launch { flights.deleteFlight(id) }

    /** The way back: the route reversed, leaving when this flight lands. */
    fun createReturnFlight() = createLeg { from, leg ->
        leg.copy(
            originICAO = from.destinationICAO,
            destinationICAO = from.originICAO,
            departureInstant = from.arrivalInstant,
            arrivalInstant = from.arrivalInstant,
        )
    }

    /** On from where this flight lands, in the same trip; the destination is left to fill in. */
    fun createNextLeg() = createLeg { from, leg ->
        leg.copy(
            originICAO = from.destinationICAO,
            departureInstant = from.arrivalInstant,
            arrivalInstant = from.arrivalInstant,
            tripId = from.tripId,
            legOrder = from.legOrder + 1,
        )
    }

    fun duplicateFlight() = createLeg { from, leg ->
        leg.copy(
            originICAO = from.originICAO,
            destinationICAO = from.destinationICAO,
            departureInstant = from.departureInstant,
            arrivalInstant = from.arrivalInstant,
            observations = from.observations,
        )
    }

    /**
     * Store this flight, then open a new leg made from it. Port of iOS
     * `createReturnFlight` / `createNextLeg` / `duplicateFlight`: the aircraft,
     * people, nature, reason and responsible person carry over (`copyCommon`),
     * and [shape] sets the route and schedule from the flight it came [from].
     *
     * The new leg is a draft like any other, shown as unsaved: iOS inserts it
     * at once, and here Save stores it.
     */
    private fun createLeg(shape: (from: FlightEntity, leg: FlightEntity) -> FlightEntity) = viewModelScope.launch {
        save().join()
        val current = _detail.value ?: return@launch
        val from = current.flight
        val common = FlightEntity(
            departureInstant = from.departureInstant,
            arrivalInstant = from.arrivalInstant,
            aircraftId = from.aircraftId,
            nature = from.nature,
            contact = from.contact,
            reasonForVisit = from.reasonForVisit,
            responsiblePersonId = from.responsiblePersonId,
            chosenDocNumbers = carriedChoices(from.chosenDocNumbers, current.crew + current.passengers),
        )
        show(current.copy(flight = shape(from, common), isNew = true), unsaved = true)
    }

    /**
     * The document choices a copied flight keeps: only numbers a live
     * document of someone on board still holds, so a deleted passport's
     * number is not copied forward from flight to flight.
     */
    private suspend fun carriedChoices(chosen: List<String>?, onBoard: List<PersonEntity>): List<String>? {
        if (chosen.isNullOrEmpty()) return null
        val held = people.liveDocNumbers(onBoard.map { it.id })
        return DocumentResolver.keepingHeld(chosen, held).ifEmpty { null }
    }

    /**
     * Forms for both ends of the route.
     *
     * Both are queried because a trip usually needs paperwork at each end - a
     * departure form where you leave and a customs form where you arrive - and
     * the pilot should see both without editing the flight to find out. An
     * airport that failed (offline, signed out) is tried again on the next
     * route change or open.
     */
    private fun fetchForms(flight: FlightEntity) {
        FormSides.of(flight.originICAO, flight.destinationICAO)
            .map { it.icao }
            .distinct()
            .filter { icao ->
                val known = fetched.value[icao]
                known == null || known is FetchedForms.Failed
            }
            .forEach { icao ->
                fetched.update { it + (icao to FetchedForms.Loading) }
                viewModelScope.launch {
                    val result: FetchedForms = runCatching { api.forms.airport(icao) }.fold(
                        onSuccess = { FetchedForms.Loaded(it.name, it.forms) },
                        onFailure = { FetchedForms.Failed(it.friendlyMessage(resources)) },
                    )
                    fetched.update { it + (icao to result) }
                }
            }
    }

    /**
     * Everything a form is generated from, built from the draft - so what is
     * on screen is what gets filled, saved or not. Null, with the state set to
     * say why, when the form cannot be asked for yet.
     */
    private suspend fun buildRequest(airport: String, form: FormInfo): GenerateRequest? {
        val current = _detail.value ?: return null
        val aircraft = current.aircraft
        if (aircraft == null) {
            _generate.value = GenerateState.Failed(resources.getString(R.string.flights_pick_aircraft_first))
            return null
        }
        _generate.value = GenerateState.Working(form.id)

        // Resolve each person's document once, against this airport.
        val documents = (current.crew + current.passengers).associate { person ->
            person.id to people.resolveDocument(person.id, airport, current.flight.chosenDocNumbers.orEmpty())
        }

        val entered = _extraValues.value[formKey(airport, form.id)].orEmpty()
        val extras = FormRequestBuilder.extraFields(
            entered = FormRequestBuilder.withChoiceDefaults(form.extraFields, entered),
            reasonForVisit = current.flight.reasonForVisit,
            responsiblePerson = current.responsiblePerson,
        )

        // Other legs as stored; this one as drafted.
        val stored = flights.observeFlights().first().filter { it.id != current.flight.id }
        val legs = stored.map { it.toLeg() }
        val thisLeg = current.flight.toLeg()

        val connecting = if (form.hasConnectingFlight) {
            FlightLegs.connecting(thisLeg, airport, legs)
                ?.let { leg -> stored.first { it.id == leg.id } }
                ?.let { leg -> leg to leg.responsiblePersonId?.let { people.person(it)?.person?.displayName } }
        } else {
            null
        }

        val returning = if (form.hasReturnFlight == true) {
            FlightLegs.returning(thisLeg, airport, legs)?.let { leg ->
                if (leg.id == current.flight.id) {
                    FormRequestBuilder.returnFlightPayload(current.flight, current.crew.size + current.passengers.size)
                } else {
                    val back = stored.first { it.id == leg.id }
                    FormRequestBuilder.returnFlightPayload(
                        back,
                        flights.crew(back.id).size + flights.passengers(back.id).size,
                    )
                }
            }
        } else {
            null
        }

        return FormRequestBuilder.build(
            airport = airport,
            formId = form.id,
            flight = current.flight,
            aircraft = aircraft,
            crew = current.crew,
            passengers = current.passengers,
            documentFor = { documents[it.id] },
            responsiblePerson = current.responsiblePerson,
            extraFields = extras,
            connectingFlight = connecting,
            returnFlight = returning,
        )
    }

    fun generateForm(airport: String, form: FormInfo) = viewModelScope.launch {
        val file = generateFile(airport, form) ?: return@launch
        _generate.value = GenerateState.Ready(file, form.label)
    }

    /**
     * Generate the form and hand it to a mail app, addressed as the form says
     * and with the server's covering text. Port of iOS `generateAndEmail`: the
     * text is fetched alongside the file, in the airport's language when the
     * pilot speaks it.
     */
    fun emailForm(airport: String, form: FormInfo) = viewModelScope.launch {
        val current = _detail.value ?: return@launch
        val flight = current.flight
        val registration = current.aircraft?.registration.orEmpty()
        val departureDate = FormRequestBuilder.utcDate(flight.departureInstant)
        val text = async {
            runCatching {
                api.forms.emailText(
                    EmailTextRequest(
                        airport = airport,
                        form = form.id,
                        origin = flight.originICAO,
                        destination = flight.destinationICAO,
                        departureDate = departureDate,
                        registration = registration,
                        aircraftType = current.aircraft?.type,
                    ),
                )
            }.getOrNull()
        }
        val file = generateFile(airport, form)
        if (file == null) {
            text.cancel()
            return@launch
        }
        val message = text.await()?.let {
            EmailText.choose(it.localLanguage, spokenLanguages(), it.subjectEn, it.subjectLocal, it.bodyEn, it.bodyLocal)
        } ?: EmailText.fallback(form.label, flight.originICAO, flight.destinationICAO, departureDate, registration)

        _generate.value = GenerateState.EmailReady(
            file = file,
            to = form.email?.to?.takeIf { it.isNotEmpty() } ?: listOfNotNull(form.sendTo?.takeIf { it.isNotBlank() }),
            cc = form.email?.cc.orEmpty(),
            subject = message.subject,
            body = message.body,
        )
    }

    /** The filled form as a file, or null with the state saying why not. */
    private suspend fun generateFile(airport: String, form: FormInfo): File? {
        val request = buildRequest(airport, form) ?: return null
        val response = runCatching { api.forms.generate(request) }.getOrElse {
            _generate.value = GenerateState.Failed(it.friendlyMessage(resources))
            return null
        }
        when {
            response.isSuccessful -> {
                val bytes = response.body()?.bytes()
                if (bytes == null) {
                    _generate.value = GenerateState.Failed(resources.getString(R.string.flights_empty_file))
                    return null
                }
                val file = FormFiles.dir(cacheDir).resolve(response.suggestedFileName(airport, form.id))
                file.writeBytes(bytes)
                return file
            }
            response.code() == 422 -> {
                val body = response.errorBody()?.string().orEmpty()
                _generate.value = GenerateState.Invalid(api.parseValidationErrors(body))
            }
            else -> _generate.value = GenerateState.Failed(resources.getString(R.string.flights_server_returned_code, response.code()))
        }
        return null
    }

    /**
     * Web forms are the airport's own page, so the server returns a plan of
     * values to type into it rather than a file. Same request body as
     * /generate - only the endpoint and what comes back differ.
     */
    fun prefillWebForm(airport: String, form: FormInfo) = viewModelScope.launch {
        val request = buildRequest(airport, form) ?: return@launch
        _generate.value = runCatching { api.forms.prefill(request) }.fold(
            onSuccess = { GenerateState.WebPlan(it) },
            onFailure = { GenerateState.Failed(it.friendlyMessage(resources)) },
        )
    }

    fun clearGenerateState() { _generate.value = GenerateState.Idle }

    companion object {
        /** Route argument for a flight that does not exist yet. */
        const val NEW_FLIGHT = "new"

        /** One form at one airport; a local flight's two sides share it, as on iOS. */
        fun formKey(airport: String, formId: String) = "${airport.uppercase()}_$formId"
    }
}

/**
 * A pilot at an airfield can act on "sign in" or "no connection". They cannot
 * act on "HTTP 401", which is what Retrofit hands us.
 */
private fun Throwable.friendlyMessage(resources: Resources): String = when {
    this is java.net.UnknownHostException ->
        resources.getString(R.string.flights_error_no_connection)
    this is java.net.SocketTimeoutException ->
        resources.getString(R.string.flights_error_timeout)
    this is retrofit2.HttpException -> when (code()) {
        401, 403 -> resources.getString(R.string.flights_error_sign_in)
        404 -> resources.getString(R.string.flights_error_no_forms)
        in 500..599 -> resources.getString(R.string.flights_error_server_trouble)
        else -> resources.getString(R.string.flights_error_server_returned, code())
    }
    this is java.io.IOException -> resources.getString(
        R.string.flights_error_network,
        message ?: resources.getString(R.string.flights_error_connection_failed),
    )
    else -> message ?: this::class.simpleName.orEmpty()
}

/** Prefer the server's filename so the extension matches the real format. */
private fun retrofit2.Response<okhttp3.ResponseBody>.suggestedFileName(
    airport: String,
    formId: String,
): String {
    val disposition = headers()["Content-Disposition"].orEmpty()
    Regex("""filename\*?=(?:UTF-8'')?"?([^";]+)"?""").find(disposition)
        ?.groupValues?.getOrNull(1)
        ?.trim()
        ?.takeIf { it.isNotBlank() }
        ?.let { return it.substringAfterLast('/') }

    val extension = when (body()?.contentType()?.subtype?.lowercase()) {
        "pdf" -> "pdf"
        "vnd.openxmlformats-officedocument.wordprocessingml.document" -> "docx"
        "vnd.openxmlformats-officedocument.spreadsheetml.sheet" -> "xlsx"
        else -> "pdf"
    }
    return "$airport-$formId.$extension"
}

private fun FlightEntity.toLeg() = Leg(
    id = id,
    origin = originICAO,
    destination = destinationICAO,
    departure = departureInstant,
    arrival = arrivalInstant,
)
