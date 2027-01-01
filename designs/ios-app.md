# iOS App

> SwiftUI app for managing crew/passenger data and generating customs forms via the flyfun-forms API

## Intent

Native iOS/iPadOS/macOS app that lets pilots manage their people database (crew, passengers with passport details), aircraft, and flights — then generate pre-filled customs forms with one tap. PII stays on-device (encrypted SwiftData + CloudKit private DB), only sent transiently to the server for form generation. Data syncs across devices via CloudKit.

## Architecture

```
app/flyfun-forms/flyfun-forms/
├── flyfun_formsApp.swift      # App entry, SwiftData container, migration
├── ContentView.swift          # Tab navigation (Flights, People, Aircraft, Settings); Settings has Privacy, Delete All Data, Delete Account
├── Models/
│   ├── Person.swift              # @Model: crew/passenger data
│   ├── TravelDocument.swift      # @Model: passport/ID card (many per Person)
│   ├── Aircraft.swift            # @Model: aircraft details
│   ├── Flight.swift              # @Model: flight leg with relationships
│   ├── Trip.swift                # @Model: multi-leg trip container
├── Views/
│   ├── LoginView.swift           # Google/Apple OAuth sign-in
│   ├── PeopleListView.swift      # CRUD for people, CSV import/export
│   ├── AddPersonMenu.swift       # Add Person / Scan / Contact flows, shared by People and the picker
│   ├── PeoplePickerView.swift    # Crew/passenger multi-select picker, can add new people
│   ├── PersonEditView.swift      # Person details + document list
│   ├── AircraftListView.swift
│   ├── AircraftEditView.swift
│   ├── FlightsListView.swift
│   ├── FlightEditView.swift      # Flight details + form generation via share/email
│   ├── FlightSectionNav.swift    # Compact-width pill bar selecting one FlightEditView section
│   ├── FormLayout.swift          # Shared wide-layout chrome: form style, column, header, removable row
│   ├── FlightDetailHeader.swift  # Route + schedule + aircraft banner above the wide flight editor
│   ├── WebFormView.swift         # Official web form (book-out, PPR…) in a web view, prefilled
│   ├── NewFlightFlow.swift       # Two-step new flight creation (route → people)
│   ├── FlightDateTimeField.swift # Date/time/timezone entry for one end of a flight
│   ├── SinglePersonPickerView.swift # Searchable single-select person picker
│   ├── ContactImportView.swift   # iOS/macOS contact import with fuzzy merge
│   └── ValidationErrorsView.swift  # Errors sheet: edit each field in place, Try Again
└── Services/
    ├── AppState.swift         # @Observable: JWT auth state, token storage, localDataEpoch (UI rebuild after erase)
    ├── Environment.swift      # APIConfig (base URL, simulator vs device; privacy URLs always prod)
    ├── GeneratedFormFiles.swift # tmp/forms/<uuid>/ lifetime of filled forms: remove, 15-min sweep, launch clear
    ├── LocalDataEraser.swift  # AppSchema (the single @Model list) + Delete All Data
    ├── AuthService.swift      # Google OAuth + native Apple Sign-In
    ├── FormService.swift      # API client for /airports, /generate, /prefill, /validate, /email-text; parses 422 into structured errors
    ├── PeopleCSVImporter.swift # CSV parser + SwiftData importer for bulk people entry
    ├── DocumentResolver.swift # Picks best document per person + airport region (active only)
    ├── AirportRegion.swift    # Shared ICAO → region table (Schengen/UK/EU non-Schengen/other)
    ├── StayReport.swift       # Days per region from a person's flights (see stay-report.md)
    ├── ValidationFix.swift    # Maps a server validation error path to what to edit on device
    ├── AirportCatalog.swift   # Airport/form discovery with server sync
    └── APITypes.swift         # Codable request/response models
```

### Data Storage

- **SwiftData** with `ModelContainer` configured for CloudKit sync
- **CloudKit container:** `iCloud.net.ro-z.flyfun-forms` (private database, syncs across iOS + macOS)
- All PII encrypted at rest by Apple (CloudKit private DB guarantee)
- Works offline — form generation requires connectivity
- **`AppSchema.models` is the one list of `@Model` types** — the container and Delete All Data both use it, so a new model is erased automatically. Add it there, not to the container call.
- **Delete All Data** deletes record by record (not batch `delete(model:)`) so CloudKit syncs each deletion — it empties the user's iCloud and other devices too, and the confirmation says so. It then bumps `AppState.localDataEpoch`, which `.id()`s `ContentView` so no open editor keeps a deleted object. It never touches the Keychain or `@AppStorage`.

### Auth Flow

Uses [flyfun-common OAuth](../../flyfun-common/designs/auth.md):

**Google:** Web OAuth via `ASWebAuthenticationSession`
1. User taps "Sign in with Google" on `LoginView`
2. `AuthService` opens `ASWebAuthenticationSession` → `https://forms.flyfun.aero/auth/login/google?platform=ios&scheme=flyfunforms`
3. Server handles OAuth, redirects to `flyfunforms://auth/callback?token=<JWT>`
4. `AppState` captures callback URL, extracts JWT, stores in keychain via `CodableSecureStorage` (from RZUtilsSwift)

**Apple:** Native `ASAuthorizationAppleIDProvider`
1. User taps the system "Sign in with Apple" button on `LoginView`
2. `AuthService.signInWithApple()` presents the native Apple Sign-In sheet via `ASAuthorizationController`
3. On success, extracts the identity token and user's name (name only provided on first authorization)
4. POSTs identity token + first/last name to `POST /auth/apple/token`
5. Server validates token against Apple's JWKS keys, creates/updates user (storing name on first login), returns a flyfun JWT

**Common:** All API requests include `Authorization: Bearer <JWT>` header. On logout, JWT cleared from keychain.

### API Integration

`FormService` handles all server communication:
- `GET /airports` — fetches available forms for airport discovery
- `GET /airports/{icao}?include_web=true` — form details (required fields, extra fields, `kind`, `direction`). Status-checked: 401 triggers re-auth.
- `POST /generate` — sends flight/people data, receives filled form file
- `POST /prefill` — same body, receives a `FillPlan` for an official web form
- `POST /validate` — dry-run validation before generation
- `POST /email-text` — fetches localized email subject/body for pre-populating mail composer

**Validation error handling:** 422 responses are parsed into `ServerValidationError` structs (field, error, value). `FormError.validationErrors` carries the structured list. `ServerValidationError.displayField` converts API field paths like `crew[0].id_number` into human-readable labels ("Crew 1 — ID Number"). `ValidationErrorsView` presents them in a sheet.

**Fixing errors in place:** each row of that sheet carries the control that fixes it, and **Try Again** repeats the rejected action (Share, Email or Open Prefilled) without leaving the sheet; the result is presented once the sheet has closed. `ValidationFixContext` (`Services/ValidationFix.swift`) maps an API path to where the value lives on device, which is often not the path itself: `extra_fields.email` / `telephone` are the responsible person's, `nationality` / `id_*` are the document `DocumentResolver` picks for that airport (or **Add Document** when there is none), `flight.contact` is the responsible person, and aircraft owner / base open `AircraftEditView`. `crew[i]` indexes the lists the request was built from. Edits write straight to the SwiftData models, so they persist for later flights. Schedule, route, direction and count errors, and `person`-type extra fields other than the responsible person, map to `.none` and stay read-only rows; add a case to the resolver to make one editable.

### SwiftData Models

**Person:** firstName, lastName, dateOfBirth, sex, placeOfBirth, isUsualCrew, phone, email, address. Has many `TravelDocument`s. Legacy flat id fields (idNumber, idType, etc.) kept for migration only — not used in UI or API calls.

**TravelDocument:** docType (Passport/Identity card/Other), docNumber, issuingCountry (ISO alpha-3), expiryDate, isActive (default true). Belongs to Person. Nationality is derived from the selected document's issuingCountry — no person-level nationality. Inactive documents are hidden from the resolver but kept for record.

**Aircraft:** registration, type, owner, ownerAddress, isAirplane, usualBase

**Flight:** departureInstant, arrivalInstant, departureDate, departureTimeUTC, arrivalDate, arrivalTimeUTC, originICAO, destinationICAO, nature, observations, contact. Relationships: aircraft, crew (→ [Person]), passengers (→ [Person]), responsiblePerson (→ Person), trip, legOrder, chosenDocNumbers (per-flight document choices, see Document Resolution). `copyCommon(to:)` copies shared properties for flight duplication.

The schedule is read and written through `departureDateTime` / `arrivalDateTime`, which are settable: setting one writes the day and the UTC time of day together, so an edit that crosses midnight moves the day.

`departureInstant` / `arrivalInstant` are the representation being moved to, but are **not authoritative yet**. The `departureDate` + `departureTimeUTC` pair still is, and is still dual-written, because CloudKit syncs this store between devices that may be on different app versions and an older build writes only the pair. `backfillScheduleInstants()` runs at each launch and re-derives any instant that has drifted, which is how an older device's edit is picked up. A later release flips the precedence; the one after that drops the pair.

`departureDate` carries the intended calendar day as midnight **in the device's own timezone**, which is how every existing row was written and how older builds read it. Do not re-pin it to UTC while the pair is still live: that shifts stored dates by a day for users west of Greenwich.

**Trip:** name, createdAt, legs (→ [Flight]), extraFields (JSON-encoded dict for form-specific fields)

**Stable identity (move-my-data, `Services/StableRecords.swift`):** all five models above also carry optional `uuid` and `updatedAt`, and conform to `StableRecord`. `persistentModelID` differs per device, so `uuid` is what a record is recognised by in an interchange file; `updatedAt` decides which copy wins a merge. Both optional for CloudKit, and never a declared `= UUID()` default (migration can apply it as one constant to every row).

- Every `init` assigns a `uuid`. `StableRecords.backfill` runs every launch, after `migrateDocuments()` and `backfillScheduleInstants()` in one ordered task, and gives any row without one its own — older builds keep creating such rows. It filters `uuid == nil` in memory: a `#Predicate` in code generic over `StableRecord` builds its keypath through the protocol requirement, and on iOS 27 SwiftData can trap converting it, which crashed 1.9 at launch (#54). Use concrete model types in predicates.
- `UpdateStamper` observes `ModelContext.willSave` and stamps `updatedAt` on every inserted and changed record, so autosaved bindings are covered. Writes that are not edits (the launch backfills, the Move My Data import keeping the file's timestamps) go through `UpdateStamper.withoutStamping`. Existing rows keep `updatedAt == nil`, meaning older than anything. A relationship change stamps both ends.
- **`DeletedRecord`** (`uuid`, `kind`, `deletedAt`) is a synced tombstone. Every user delete goes through `ModelContext.deleteRecordingTombstone(_:)`; deletes stay real deletes, so no query filters anything. Delete All Data calls `delete` directly, clears the tombstones with everything else, and writes none. See `designs/future/move-my-data.md` §7.
- **A person's documents are deleted with them (#44).** `Person.documents` keeps SwiftData's default `.nullify` rule; `deleteRecordingTombstone` deletes each of a person's documents itself, with a tombstone each, before the person. Deliberately not `.cascade`: a cascade bypasses the helper (no tombstones, so the deletion never reaches a Move My Data file) and is a CloudKit schema change. The Move My Data import does the same for a person the file deletes, and never writes a document whose person doesn't resolve.
- **Orphan cleanup.** `StableRecords.deleteOrphanDocuments` runs every launch after the uuid backfill and deletes documents with no person, with tombstones (builds before #44 left them behind, and an older device keeps doing it until it updates). A document goes only once **this device** has seen it orphaned for a day (`orphanDocumentsFirstSeen` in UserDefaults) **and** it is unedited for a day. The first-seen clock is what protects a fresh device where CloudKit delivers a document before its person: deleting it there would sync the deletion back and lose the passport everywhere, and `updatedAt` alone can't tell, since pre-stable-id documents have none.

### Move My Data (Settings)

Encrypted file to carry everything to another device (iOS, macOS or Android), plus the plaintext GDPR copy; same serializer, two wrappers. Spec and as-built notes: `designs/future/move-my-data.md`. Android (`core-logic/.../Interchange.kt`, `DataFileCrypto.kt`) is the reference; the Swift is a port of it.

- **Layers.** `Services/DataFileCrypto.swift` (AES-GCM + CommonCrypto PBKDF2, byte-identical to Android) and `Services/Interchange.swift` (Codable records, merge, `InterchangeTime`/`InterchangeDay`) are pure. `Services/DataTransfer.swift` is the only SwiftData edge: `snapshot`, `preview`, `apply`. `Views/MoveMyDataView.swift` holds `MoveMyDataFlow` (state), the two Settings sections, and one `.moveMyDataPresentation` modifier that owns every sheet, file panel and alert.
- **Export** runs `StableRecords.backfill`, then maps models to records: ids are lowercased uuids, `nil` `updatedAt` becomes `1970-01-01T00:00:00Z`, calendar days use the device zone (same rule as `FlightEditView.dateFmt`), flights use `departureDateTime`/`arrivalDateTime`. `DeletedRecord`s become minimal records with the kind's required fields set to `deletedAt` (`personId: ""` for documents). Orphan documents (no person) are skipped; the launch cleanup turns them into tombstones, which do travel. A tombstone whose uuid is live again is skipped.
- **Import** is preview then apply. The local side of the merge is live records plus `DeletedRecord`s as tombstone records, so Android's merge rules apply unchanged. `apply` saves pending user edits first, then writes everything in one `withoutStamping` save and calls `rollback()` on any error. Records keep the file's id and `updatedAt`; a local tombstone for a uuid the import writes is deleted; a file tombstone deletes the record and writes (or advances) a `DeletedRecord`; a deleted person takes their documents, each tombstoned at the person's `deletedAt`. Documents are applied before people are removed, so one the file still lists live under a deleted person (Android before #44) goes with them; one whose person resolves nowhere is skipped. Membership of each written flight is replaced wholesale from `flightPeople` in `seatOrder`.
- **Passphrase** is normalised inside `DataFileCrypto` (trim, NFC, case kept), held only in `MoveMyDataFlow` memory, and shown once after a successful save. Entry fields are `SecureField`s with a show toggle (the export suggestion starts shown, to be written down) and `.privacySensitive()`.
- **Limits.** A picked file over 50 MB is refused before it is read (`BoundedFileRead`, also used by the people CSV import). `updatedAt` / `deletedAt` more than a day ahead of this device's clock are read as now (`InterchangeMerge.clampingFutureTimestamps`), so a bad clock or a crafted file cannot win every later merge. After an export, and at launch, `ExportStaging` deletes any file with the export names left in tmp/ or Caches/ by the export panel.
- **Fixtures** shared with Android live in `app/fixtures/move-my-data/` (see its README); `MoveMyDataTests` and Android's `MoveMyDataFixturesTest` each decrypt the other platform's file.

### Document Resolution

A person can have multiple travel documents (e.g., French + UK passport). `DocumentResolver` selects the best one at form generation time based on the target airport:

0. **Active filter** — only active documents (`isActive == true`) are considered; inactive ones are skipped
1. **Flight choice** — if the pilot picked a document for this person on this flight, use it. Stored on `Flight.chosenDocNumbers` by document number (stable across launches and devices, syncs via CloudKit, unlike a model identifier), set from the document menu under the person's name in the Crew/Passengers rows, which appears for people with more than one active document. `copyCommon` carries it to duplicated legs.
   A stored number is personal data, so it never outlives its document (`Services/ChosenDocuments.swift`): deleting a document or person removes its number from every flight (in `deleteRecordingTombstone`), editing a number renames it on every flight (`followsDocumentNumber` on the number fields), copying a flight forward (`copyCommon`, `FlightDraft(repeating:)`, the people step's "same crew as") carries only numbers of active documents of the people on board, and a launch sweep drops numbers matching no active document once this device has seen them unmatched for a day (the same sync-race margin as the orphan-document cleanup; only flight uuids are kept in UserDefaults).
2. **Region match** — `AirportRegion` (exact ICAO, then prefix) → region; Schengen and EU non-Schengen (Ireland, Cyprus) prefer an EU/Schengen-issued document, UK prefers GBR. Table and its fixes: `stay-report.md`
3. **Tiebreak** — latest expiry date among matching documents
4. **Fallback** — single document used directly; no documents → nil

The selected document's `issuingCountry` is sent as `nationality` in the API request.

On first launch after migration, existing Person flat id fields are converted to TravelDocument records automatically.

### Wide Layout (macOS / iPad)

Compact and regular width are two designs, not one design at two sizes. The
regular-width editors are built from three pieces in `FormLayout.swift`:

- **`platformFormStyle()`** — `.formStyle(.grouped)`, applied to every form.
  This is not cosmetic. macOS `Form` defaults to `.formStyle(.columns)`, which
  renders `Section("Schedule")` as a bare line of text with no grouping and
  **centres the whole form** in the space it is given, which is why the Mac
  editors used to float as a narrow column in the middle of an empty pane.
- **`FormColumn`** — a grouped form capped at `FormLayout.columnMaxWidth` (620)
  and pinned top-leading. Wide mode earns its space by showing more at once,
  never by stretching one label/value row across the window.
- **`DetailHeader`** — the identity banner. `navigationTitle` is swallowed by
  `NavigationSplitView` on macOS (the window title bar carries the *content*
  column's title), so without it the detail pane says nothing about which
  record is open.

`FlightEditView.wideLayout` splits by meaning: the left column is what the
flight *is* (notices, schedule, details), the right is who is aboard and what
comes out of it (crew, passengers, forms). The three flight actions move to a
toolbar menu and the route moves into `FlightDetailHeader`, so neither sits at
the far end of a scroll view. `adaptiveSection` keeps the DisclosureGroups on
compact, where vertical space is rationed, and drops them when wide.

`PersonEditView` mirrors this: identity + role on the left, documents on the
right, and a document opens **in place** via `DocumentFields` rather than
pushing a `NavigationStack` nested inside the split view's detail column.

`RemovableRow` carries removal as a button, a context menu *and* a swipe
action. Crew and passenger rows previously offered `.swipeActions` alone, which
is a no-op on macOS — there was no way at all to take one person off a flight
on the Mac short of reopening the whole two-list picker.

### Flight Import

Four ways to start a flight from something that already exists: a clipboard ICAO flight plan, a FlyFun Weather flight, an Autorouter route, or a previous flight. Every method produces a `FlightDraft`, and `NewFlightFlow.apply(_:)` is the only writer of form state. The primary button offers the method the current context ranks first (clipboard plan → previous flight → weather), with the full list one tap away.

Parsing is `RZFlight.ICAOFlightPlanParser` (do not reimplement it locally: forms carried a second copy for a while, and it was the weaker one). It composes field 13 and `DOF/` into a UTC instant and derives the arrival from `EET/`, so the pasted-plan and Autorouter paths land on the same `RZFlight.Route`. If no aircraft matches the parsed registration (normalized: dashes stripped, uppercased), a new `Aircraft` is created automatically.

→ Full doc: [flight-import.md](./flight-import.md)

### Contact Import

`ContactImportView` provides iOS (`CNContactPickerViewController`) and macOS (search-based `CNContactFetchRequest`) contact pickers. After picking a contact, `ContactResolveView` shows a resolution screen:
- **Fuzzy matching:** finds existing `Person` records by name similarity (prefix matching + Levenshtein distance ≤ 2)
- **Create new:** creates a fresh `Person` with phone, email, address, DOB from the contact
- **Merge into existing:** either "Fill Missing Only" (preserves existing fields) or "Override All" mode

### Adding People

`AddPersonMenuItems` + `.addPersonFlows(request:onPerson:)` (`AddPersonMenu.swift`) are the one-at-a-time ways to create a person: **Add Person** (blank), **Scan Document** (MRZ via camera on iOS, image/PDF on macOS, `MRZResultProcessor` `.standalone`) and **Import from Contact**. The flow ends with a single callback carrying the person, new or an existing one the scan matched / the contact was merged into. The People tab opens that person; CSV import stays there only.

`PeoplePickerView` (crew/passenger picker, used by both `FlightEditView` and `NewFlightFlow`) hangs the same menu off its (+). The person goes straight into the selection (passenger unless usual crew), and Add Person / Contact push `PersonEditView` inside the picker's stack; a scan has already filled the name and document, so it doesn't. A search that finds nobody offers "Add “name” as new person".

- **Sheet hand-off:** the contact picker, scan sheet, `ContactResolveView` and `MRZResultActionView` all call back *before* they dismiss. The flows hold the result and present the next step, or report the person, from the sheet's `onDismiss` — presenting or pushing while a sheet is still leaving is silently dropped, which matters inside the picker's own sheet.
- **Blank people:** `PersonEditView` has no Cancel, so Add Person inserts the `Person` up front. When the editor closes and `Person.isBlank` (no name, date of birth, contact details, place of birth or document), the People tab deletes it and the picker takes it off the selection and deletes it — the picker only for a person it created, never one reached by a match or merge. The picker's swipe-away check sits on its `NavigationStack`, not the root list: the root also disappears when the editor is pushed.

### Form Export

Two export paths per form: **Share** (generic share sheet) and **Email** (pre-populated mail composer):

- **Share:** `UIActivityViewController` on iOS, custom `MacShareView` (save/copy/Finder reveal) on macOS
- **Email:** `MFMailComposeViewController` on iOS, `NSSharingService.composeEmail` on macOS. Pre-fills to/cc from `email_overrides` or `send_to` in the mapping, subject/body from `POST /email-text` (with language preference: local, English, or both). Falls back to client-side subject/body if the server call fails.

**Generated files are personal data** (filled passports), so their lifetime is owned by `GeneratedFormFiles`: iOS deletes on share-sheet close and right after the mail composer has read the attachment; macOS deletes on Done/close/Save but keeps the file after Open, Reveal, a sharing service or Mail (the receiving app reads it later), relying on the 15-minute sweep before the next form and the clear at launch. Don't write a form anywhere else — `SECURITY_AUDIT.md` §16 regressed once when QuickLook's cleanup was removed with QuickLook. On iOS the file is written with complete file protection. Forms older than 5 minutes are also swept whenever the scene leaves `.active`, and the macOS app removes them all when it quits.

Email language preference is stored in `@AppStorage("emailLanguage")` with options: `.local`, `.english`, `.both`.

### Web Forms (book-out, PPR, out-of-hours)

Forms with `kind == "web"` are airports' own web pages. `FlightEditView` lists them in the airport's section for the side they cover (`direction`), after the primary document form, each with an **Open Prefilled** button:

1. `FormService.prefill` sends the usual `GenerateRequest` to `POST /prefill` and gets a `FillPlan` (URL + value per input name)
2. `WebFormView` presents the page in a `WKWebView` (`UIViewRepresentable` / `NSViewRepresentable`, non-persistent data store)
3. After the first load, `WebFormFiller.script` applies the plan: finds each input by `name` (inside `scope` when the page holds several forms), sets it through the prototype's value setter, updates flatpickr / autocomplete.js state, and fires `input` + `change`. Checkboxes are clicked so the page's own handlers run
4. A banner reports how many fields were filled and flags any not found; **Fill Again** re-applies the plan. The pilot submits on the page — the app never does

It fills only after the *first* load, since submitting a RedAtlas form loads a confirmation page that must not be refilled.

The plan is applied only to a page that is https on the plan URL's own host (`WebFormOrigin`), for the first fill and for Fill Again; a main-frame navigation to any other host is cancelled and opened in the system browser. The fill script runs in the page's content world, not an isolated one: it drives the page's own flatpickr and jQuery autocomplete state, which an isolated world cannot see.

For forms with `hasReturnFlight` (the book-out), `buildRequest` sends `returnFlight`: looking forward from this departure (within two weeks), the first flight whose destination is the form's airport — e.g. EGTF → LFRM, then LFRM → EGTF the next day. A local flight is its own return. Its people count is that leg's crew + passengers. This is separate from the connecting-flight search, which for a departure looks *back* at the previous arrival. Phone and email come from the responsible person (the same `telephone` / `email` extra-field auto-fill as documents); the row prompts for one when missing.

### NOTAM Notifications

`FlightEditView` fetches notification info (NOTAMs, airport notices) from `maps.flyfun.aero` for both origin and destination airports. Displayed as collapsible rows in the Route section with summary + expandable detail.

### Flight Actions

Three flight duplication actions share common property copying via `Flight.copyCommon(to:)`:
- **Create Return Flight** — swaps origin/destination, sets departure to arrival date
- **Create Next Leg** — continues from destination, increments `legOrder`, preserves `trip`
- **Duplicate Flight** — exact copy including times and observations

All three navigate to the new flight immediately via `switchToFlight(_:)`.

### Responsible Person & Contact Auto-Fill

The responsible person picker uses `SinglePersonPickerView` (searchable, single-select, sorted by usual crew then recent flights). When a responsible person is set:
- The API request's `flight.contact` is their `displayName`. The stored `flight.contact` is set to their phone, for older builds that read it, and is sent only when there is no responsible person
- Extra fields `telephone` and `email` are auto-filled from the person's phone/email if not already set

### Privacy cover (iOS)

`privacyCoverWhenInactive()` on the root puts a plain window above everything (sheets and full-screen covers included) while the scene is not `.active`, so the app-switcher snapshot shows no person, document, scanner or passphrase. It does not block screenshots of the running app. No macOS equivalent: people and documents are edited in the main window, which must stay capturable, and `NSWindow.sharingType = .none` is not reliably honoured by ScreenCaptureKit-based capture on recent macOS.

### Document scan limits

`ImageOCRManager` refuses files and photos over 50 MB (`.tooLarge`), tries at most the first 5 PDF pages, renders PDF pages at 300 dpi capped at 3000 px on the longest side, and decodes images through ImageIO downsampling to the same 3000 px.

## Usage Examples

```swift
// API call to generate a form
let request = GenerateRequest(
    airport: "LSGS", form: "immigration",
    flight: flightData, aircraft: aircraftData,
    crew: crewList, passengers: paxList
)
let fileData = try await formService.generate(request, flatten: true)
```

```swift
// Auth state check
if appState.isAuthenticated {
    ContentView()
} else {
    LoginView()
}
```

## Key Choices

- **SwiftData over Core Data:** Modern API, native CloudKit integration, less boilerplate. Requires iOS 17+.
- **CloudKit private DB for PII:** Apple handles encryption. No custom encryption layer needed. Cross-device sync is automatic.
- **Native Apple Sign-In:** Uses `ASAuthorizationAppleIDProvider` for polished system UI. Identity token exchanged server-side via `POST /auth/apple/token`. Name captured and stored on first authorization only.
- **ASWebAuthenticationSession for Google:** System-provided OAuth UI. Handles Safari cookie sharing and secure callback. No embedded WebView.
- **JWT in keychain:** Using RZUtilsSwift's `CodableSecureStorage` for secure, typed token storage.
- **URL scheme `flyfunforms://`:** For OAuth callback redirect from server back to app.
- **Multi-document per person:** Real pilots carry multiple passports/IDs. Document selection is automatic per region but overridable. Nationality derived from document, not stored on person.
- **Share sheet over fileExporter:** `UIActivityViewController` (iOS) / custom save/copy/reveal view (macOS) gives users more export options than the file-save dialog.
- **Dev vs prod base URL:** `#if targetEnvironment(simulator) || os(macOS)` switches to `localhost.ro-z.me:8443` for local dev server testing. Physical iOS devices use `forms.flyfun.aero`.

## UI Tests

`flyfun-formsUITests` holds the XCUI journeys (iPhone only). They launch the
app with DEBUG-only switches read by `Services/UITestMode.swift`:

- **`FLYFUN_UITEST=1`** — signed in from launch through an in-memory token
  store (the keychain is never touched), on an **in-memory, non-CloudKit**
  `ModelContainer` seeded by `UITestSupport/UITestFixtures.swift`, with fixed
  airport timezones instead of the reverse-geocode. Never the CloudKit store:
  that would write fixture passports into the simulator's iCloud account.
- **`FLYFUN_MOCK=1`** — `UITestSupport/UITestURLProtocol` answers every request
  (everything goes through `URLSession.shared`, `RollingBearerSession`
  included). Airport details are server output pasted into
  `UITestAirportFixtures.swift`. An unstubbed request fails and is logged; the
  suite fails the test for it.
- **`FLYFUN_UITEST_CAPTURE_DIR`** — the stub writes each request body there, so
  a journey asserts on **what the app sent** (the server's output is covered by
  the Python snapshot tests).
- **`FLYFUN_UITEST_CLIPBOARD`** / **`FLYFUN_MOCK_GENERATE=422`** — the
  pasteboard read (avoids the "Allow Paste" prompt) and the `/generate` status.

Selectors are accessibility identifiers. Two traps: a `Form` is a lazy `List`,
so rows below the fold are absent from the tree until scrolled to (hence the
section pills, and portrait pinned in `setUp`); and later section pills sit
past the screen edge with no hit point until the bar is dragged.

CI: `.github/workflows/ios.yml` gates PRs on the unit target;
`ios-ui-nightly.yml` runs the journeys nightly and is not a gate. Run
`-only-testing:flyfun-formsUITests` locally before merging a UI change.

## Releasing

The `/archive` skill (`.claude/skills/archive/SKILL.md`) runs the pre-flight checks, bumps the version, archives, tags `{ios|macos}/{version}`, and saves the approved What's New to `release-notes/{platform}-{version}.txt`. It then stages the release with `asc.py stage` (from the `quickutils` repo, configured by `release.toml`): it creates or reuses the App Store version, writes What's New, uploads the archive, waits for processing and attaches the build. `stage` **never submits**: that stays a click in App Store Connect, or `asc.py submit` when the owner asks for that version.

- iOS and macOS are separate App Store versions under one app. They share a bundle id and, because there is one Xcode target, a build number, so `asc.py` takes `--platform` and matches builds on platform as well as version.
- Credentials: `ASC_KEY_ID` / `ASC_ISSUER_ID` in the gitignored `.env`, the `.p8` in `~/.appstoreconnect/private_keys/`. It's the same team key as flyfun-weather. Without them the skill falls back to Organizer.

## Gotchas

- CloudKit sync requires iCloud to be enabled on the device and a signed-in Apple ID
- **CloudKit container must match bundle ID convention:** Container `iCloud.net.ro-z.flyfun-forms` matches bundle `net.ro-z.flyfun-forms`. Using a non-matching name (e.g., `iCloud.aero.flyfun.flightforms`) causes "Invalid bundle ID for container" errors.
- SwiftData + CloudKit doesn't support unique constraints — deduplication must be handled in code if needed
- The `isUsualCrew` flag on Person is a UI convenience — it doesn't affect the data model or API
- Flight relationships to Person are many-to-many (a person can be on multiple flights)
- Extra fields (form-specific like `reason_for_visit`) are stored as JSON in Trip, not as typed properties
- **macOS platform guards:** iOS-only APIs need `#if os(iOS)` guards: `.textInputAutocapitalization`, `.listStyle(.insetGrouped)` (use `.inset` on macOS), `.topBarLeading` toolbar placement (use `.navigation`), `.navigationBarTitleDisplayMode`
- **macOS sheet sizing:** Sheets presented on macOS need explicit `.frame(minWidth:minHeight:)` or they render too small to be usable
- **macOS sandbox:** Requires `com.apple.security.network.client` entitlement for outbound network (API calls + CloudKit sync)

## Status

- Models, CRUD UI, auth flow, API integration: **complete**
- CSV import for bulk people entry: **complete**
- Multi-document per person with auto-resolve: **complete**
- Form share/email with temp-file cleanup: **complete** (QuickLook preview was replaced by the share sheet)
- Privacy link, passenger privacy note, Delete All Data: **complete**
- Extra fields dynamic UI (choice, person, text): **complete**
- macOS compilation and CloudKit sync: **complete**
- Navigate to edit on create (people, aircraft): **complete**
- Active/inactive flag on travel documents: **complete**
- Human-readable validation error display: **complete**
- ICAO flight plan paste import (with auto-create aircraft): **complete**
- Context-ranked import control + import from a previous flight: **complete**
- Import from Autorouter (shared client in flyfun-common): **complete**
- "Same crew as…" suggestion on the people step: **complete**
- Share sheet for form export (iOS + macOS): **complete**
- Email with pre-populated composer (to/cc/subject/body/attachment): **complete**
- Localized email text with language preference (local/English/both): **complete**
- NOTAM notification display in route section: **complete**
- Collapsible flight detail sections (schedule, details, crew, passengers): **complete**
- Compact section selector bar on the flight editor (focus one section, "All" to return): **complete**
- Grouped form style, capped column width and detail headers on macOS/iPad wide: **complete**
- Crew/passenger removal that works on macOS (button + context menu): **complete**
- Travel-document expiry state surfaced on the row and in the person header: **complete**
- Single-control date+time entry on macOS: **not started** — needs a datetime
  proxy on `ZonedWallClock`, and `flyfun-common` is a *remote* SPM dependency
  (pinned at 0.6.5), so it is a library release, not an app change. Today the
  time is two menu pickers, i.e. four interactions to set one time.
- Next Leg / Return Flight / Duplicate with shared property copying: **complete**
- Past/upcoming flight split with collapsible past section: **complete**
- Searchable responsible person picker with contact auto-fill: **complete**
- Contact import from device contacts with fuzzy merge: **complete**
- Account deletion (App Store guideline 5.1.1(v)): **complete**
- Web forms opened prefilled on the official site (EGTF book-out, PPR, out-of-hours): **prototype**
- Per-flight document choice in the Crew/Passengers rows: **complete**
- Move My Data (encrypted, Android-compatible) and GDPR JSON export: **built, not yet verified on device** (see `designs/future/move-my-data.md`)

## References

- [flight-import.md](./flight-import.md) — the import methods and how they share code
- [API](./api.md) — backend endpoints the app calls
- [flyfun-common auth](../../flyfun-common/designs/auth.md) — OAuth flow (iOS variant with `?platform=ios`)
- [RZUtilsSwift](../../rzutils/designs/rzutils-swift.md) — `CodableSecureStorage` for keychain
