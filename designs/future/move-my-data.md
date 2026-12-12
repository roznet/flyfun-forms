# Move My Data: Encrypted Device Transfer + GDPR Export

> **Status: built on Android and iOS/macOS (iOS written 2026-10-02, not yet verified on a device). Server half of the GDPR export (§3) built 2026-10-02 as `GET /account/export`, see [api.md](../api.md). Written 2026-09-18, updated 2026-10-02.**
>
> Two user-facing features that share **one serializer**:
>
> 1. **Move my data** — an encrypted, password-protected file that carries a
>    pilot's people, aircraft, flights and travel documents to another device.
> 2. **Export my data** — the GDPR Art. 20 portability export, which we do not
>    currently have.
>
> They differ only in encryption and framing. Building them as one payload with
> two wrappers is the whole design.

## Related docs

- [Android app](./android-app.md) — this document is a **prerequisite** for that plan (§7)
- [iOS app](../ios-app.md) — the SwiftData models being serialized
- [API](../api.md) — where the server-side half of the GDPR export lands
- [people_import](../people_import.md) — the existing CSV format, and why it is not this

---

## 1. Why this exists

### It is the only iOS↔Android bridge

CloudKit is Apple-side. Google Drive `appDataFolder` is Google-side. Nothing
bridges them except a server we operate — which
[android-app.md §3](./android-app.md#3-gate-the-sync-model) refuses, because
holding passport numbers server-side would make us the controller and force a
rewrite of `PRIVACY.md`, the GDPR Art. 30 record and
`legal/PROCESSOR_TERMS.md`.

A file costs roughly 1% of that and breaks nothing.

### It solves three problems we have today, with no Android app in sight

- **Disaster recovery.** CloudKit is currently the *only* copy. No Apple ID, no data.
- **GDPR Art. 20.** We have `DELETE /auth/account` (Art. 17) but no portability export. See §3.
- **Android test fixtures.** Real exported files become the Android importer's test corpus on day one.

### It forces the UUID migration at the cheapest possible moment

See §7. This is the sleeper argument and the main reason to build it **before**
any Android work.

---

## 2. What we have today, and why it is not this

`Views/PeopleListView.swift:117-120` already offers "Export to CSV", paired with
`Services/PeopleCSVImporter.swift`. `CSVExportDocument` (same file, line 257)
writes one row per travel document:

```
First Name, Last Name, Gender, DoB, Nationality,
Doc Type, Doc Number, Doc Expiry, Doc Issuing State, Type
```

That is a good **seeding** format — bulk entry from a spreadsheet — but it
cannot round-trip:

| Problem | Consequence |
|---|---|
| No stable IDs | Re-importing duplicates, or falls back to name matching |
| Lossy | Drops `phone`, `email`, `address`, `placeOfBirth` |
| People only | No aircraft, flights, trips, or crew/passenger assignments |

**Keep the CSV for what it is good at.** The transfer format is a separate
thing, and the two should not be merged.

---

## 3. The GDPR gap

Art. 20 requires a copy of the user's personal data in a *structured, commonly
used, machine-readable* format. We do not have one. The data lives in two
places, so the export has two halves.

### Server half: built (2026-10-02)

`GET /account/export` in `src/flightforms/api/account_export.py`; the table below was the plan, and the endpoint also covers `user_preferences`, OAuth grants and forms' `cost_ledger` rows. Design and choices are in [api.md](../api.md#get-accountexport). Original notes:

`flyfun-weather` already has the pattern: `src/weatherbrief/api/account_export.py`
serves `GET /account/export` as JSON with a `Content-Disposition` attachment
header, mirrors the table coverage of `_on_delete_user`, and carries an
`_EXCLUDE` list so secrets and server-internal fields never leave.

For forms the payload is small, because the server deliberately holds almost
nothing:

| Table | Source | Notes |
|---|---|---|
| `users` | `flyfun_common.db.UserRow` | Account record |
| `usage` | `db/models.py::Usage` | endpoint, airport ICAO, form id, timestamp |
| `api_tokens` | `flyfun_common.db.ApiTokenRow` | **Metadata only** — never the SHA256 hash |

Mirror `_on_delete_user` (`api/app.py:93-95`) exactly: **whatever deletion
covers, export must cover.** The two drifting apart is the classic GDPR bug.

### Device half — the same payload as "move my data"

The people, documents, aircraft, flights and trips are on the device and have
never been on the server. The app's own export *is* the device half.

**Art. 20 wants machine-readable.** An encrypted blob the user holds the
password to is arguably compliant, but a plaintext option is cleaner and avoids
the argument entirely. Hence:

| Feature | Encryption | Framing |
|---|---|---|
| Move my data | **Encrypted, password required** | "Move to another device" |
| Export my data | Plaintext JSON, clearly labelled, with a warning | "Download a copy of my data (GDPR)" |

Same serializer. Two buttons. Different wrappers.

---

## 4. Format

Flat arrays with an explicit join table — **not** a nested object graph.
Nesting forces ownership decisions and makes per-record merge awkward; flat
arrays map 1:1 onto both SwiftData objects and Room entities and merge
independently.

```json
{
  "format": "flyfun-forms/data",
  "version": 1,
  "exportedAt": "2026-09-18T14:22:03Z",
  "exportedBy": { "platform": "ios", "appVersion": "1.7" },

  "people": [
    { "id": "8f14e45f-...", "firstName": "...", "lastName": "...",
      "dateOfBirth": "1975-04-12", "sex": "Male", "placeOfBirth": "...",
      "phone": "...", "email": "...", "address": "...",
      "isUsualCrew": true,
      "updatedAt": "2026-09-12T09:01:44Z", "deletedAt": null }
  ],
  "travelDocuments": [
    { "id": "c9f0f895-...", "personId": "8f14e45f-...",
      "docType": "Passport", "docNumber": "...", "issuingCountry": "FRA",
      "expiryDate": "2031-06-30", "isActive": true,
      "updatedAt": "...", "deletedAt": null }
  ],
  "aircraft": [ /* registration, type, owner, ownerAddress, isAirplane, usualBase */ ],
  "trips":    [ /* name, createdAt, extraFields */ ],
  "flights": [
    { "id": "...", "originICAO": "EGTF", "destinationICAO": "LFRM",
      "departureInstant": "2026-09-20T08:15:00Z",
      "arrivalInstant":   "2026-09-20T10:05:00Z",
      "nature": "private", "observations": null, "contact": null,
      "legOrder": 0, "tripId": null,
      "aircraftId": "...", "responsiblePersonId": "...",
      "updatedAt": "...", "deletedAt": null }
  ],
  "flightPeople": [
    { "flightId": "...", "personId": "...", "role": "crew" }
  ]
}
```

### Two deliberate choices

**Export instants, never the legacy date+time pair.** `Models/Flight.swift:7-27`
documents the in-flight migration from `departureDate` (local midnight) +
`departureTimeUTC` to `departureInstant`. An interchange format is exactly the
wrong place to encode a representation we are actively migrating away from — and
an offset-less datetime crossing between devices in different zones is the bug
that comment block describes having already been fixed once. Export the absolute
instant with an explicit `Z`; let each platform derive its local view. This also
pushes the iOS instant migration forward rather than cementing the pair.

**Calendar days stay calendar days.** `dateOfBirth` and `expiryDate` are
`YYYY-MM-DD` with no time component. They are facts printed in a passport, not
instants; giving them a timezone is how someone ends up born a day earlier in
Sydney.

### No binary payloads

Verified 2026-09-18: nothing binary is persisted. The only `Data` field in the
models is `Trip.extraFieldsData`, which is a JSON-encoded `[String: String]`.
Scanned passport images are parsed and discarded, never stored. **A single JSON
file is sufficient** — no zip container needed.

---

## 5. Encryption

The file contains passport numbers and leaves the app sandbox — into Downloads,
a share sheet, WhatsApp, email — where it persists, gets backed up and gets
indexed. Plaintext passport data sitting in a Downloads folder is precisely the
artifact to avoid.

**Encrypted by default, password required to reopen.**

| Concern | Choice |
|---|---|
| Cipher | AES-256-GCM |
| Key derivation | PBKDF2-HMAC-SHA256, 210k iterations (Argon2id has no system implementation on iOS) |
| iOS | CryptoKit (AES-GCM) + CommonCrypto (PBKDF2) |
| Android | JDK `javax.crypto` — no Tink dependency |
| Salt / nonce | Random per export, stored in the file header |

**Passphrase UX:** the export dialog pre-fills a generated 3-word passphrase (short enough for one line and to remember; weak by design, see SECURITY_AUDIT.md N5)
in an editable field; the user keeps it or types their own (only non-blank is
required). The file is meant to be created, imported and deleted — not
archived — so a forgotten passphrase just means exporting again from the
other device.

**As built (Android, `core-logic/.../DataFileCrypto.kt`) — iOS must match byte for byte:**

- Layout: `"FFFORMS"` (ASCII) | version `0x01` | salt (16) | nonce (12) | ciphertext ‖ GCM tag (16)
- Key: PBKDF2-HMAC-SHA256, 210,000 iterations, 32-byte key (iOS: CommonCrypto `CCKeyDerivationPBKDF` — not in CryptoKit)
- Cipher: AES-256-GCM, no AAD (iOS: CryptoKit `AES.GCM.SealedBox(nonce:ciphertext:tag:)`)
- Passphrase bytes: trim surrounding whitespace, Unicode NFC, then UTF-8. Case is kept.
  Applied on both export and import (`normalisePassphrase`).

The plaintext GDPR variant (§3) is an explicit, separately-labelled action with
a clear warning, never the default.

**Wrong password must fail cleanly.** GCM authentication failure → "that
password doesn't match this file", not a parse error or a partial import.

---

### Cross-platform fixtures

`app/fixtures/move-my-data/` holds one file per platform, each with its
plaintext: `android-*` written by Android's `MoveMyDataFixturesTest`, `ios-*`
by the iOS `InterchangeFormatTests` (both writers are gated by
`WRITE_MOVE_MY_DATA_FIXTURES=1`). Each platform's tests decrypt and decode the
other's file, so a change to the byte layout, the passphrase rule or the
record shapes on one side fails the other side's tests. `reference_crypto.py`
is a third, independent implementation for checking either.

## 6. Merge semantics

Import **merges**; it never replaces. Match on `id`, then:

| Case | Action |
|---|---|
| In file, not local | Insert |
| In both | Newer `updatedAt` wins — whole record (field-level merge is overkill here) |
| Local only, not in file | **Keep.** Never delete on import |
| `deletedAt` in file, newer than local `updatedAt` | Delete locally |

That last row is why tombstones matter: without them, importing a file from a
device where an expired passport was deleted silently resurrects it.

**Show a preview before applying:**

> 12 new people · 3 updated · 1 removed · 45 unchanged

with a confirm. A blind merge over passport records destroys trust, and the
preview is nearly free once the merge is a pure function returning a diff.

### This is sync's reusable first half

Export/import with per-record merge is not a lesser cousin of sync — it is
sync's first half, and specifically the half that is pure, testable,
platform-independent logic. If Drive `appDataFolder` sync is ever added
([android-app.md §3](./android-app.md#3-gate-the-sync-model), Option B), it
becomes *"automate the file transfer"* with the merge already written and
tested.

A destructive "replace everything" import would be trivial to build and a dead
end. Do not build it.

**Write the merge as a pure function with a golden-file test corpus.** The
Kotlin port is then mechanical and verifiable — the same pattern that makes the
existing 1,631 lines of Swift tests so valuable.

---

### As built on iOS: where it differs from Android

Same rules, same counts in the preview. Flight membership is replaced wholesale on both: every flight the merge
writes takes the file's crew and passengers, emptied if the file lists
nobody for a role. Differences, all deliberate:

- **Resurrection cleans up.** When a newer live record wins over a local
  `DeletedRecord`, the import deletes that `DeletedRecord`; export also skips
  any tombstone whose uuid is live, so a file never carries both.
- **A file tombstone over a local tombstone** (counted as "removed", as on
  Android) advances the local `deletedAt` rather than adding a second row.
- **Timestamps are written to the millisecond, truncated** (never rounded up),
  so re-importing a file into the device that wrote it changes nothing.
- **An unreadable required value** (an id that is not a UUID, an instant that
  does not parse) refuses the whole file and rolls back. Android also aborts
  its transaction on an unparseable instant, but stores any string as an id.
- **Orphan travel documents** (person deleted, document left behind by a
  build before #44) are not exported, because `personId` is required. They are
  part of the local side of the merge, so a file carrying one updates it rather
  than duplicating it. Since #44 none are created: deleting a person deletes
  and tombstones their documents on both platforms (Android soft-deletes them
  at the person's `deletedAt`, and undo restores those), an import does the
  same for a person the file deletes, and iOS deletes leftover orphans at
  launch (see `ios-app.md`), so their tombstones do travel.
- **Seat order** is the index in `Flight.crew`/`passengers`. SwiftData to-many
  relationships are unordered underneath (CloudKit has no ordered relations),
  so that order is only as stable as SwiftData's array is.
- **UI:** Apple title case for labels ("Move My Data"), `fileExporter` /
  `fileImporter` on both iOS and macOS, `.ffdata` not registered as a type (the
  importer accepts any file). Wording otherwise follows `strings_settings.xml`.

### Android since the 2026-12 audit fixes

- **Tombstones are bare on export**: a deleted row goes out as
  `{ id, updatedAt: deletedAt, deletedAt }` (`Tombstones` in `Interchange.kt`),
  the iOS `DeletedRecord` shape, and a deleted flight's memberships are not
  exported. Locally the row stays (it is the tombstone), but `ScrubDao` blanks
  a person's and their documents' personal fields once the Undo snackbar is
  gone, a document's at once, whatever an import deleted, and every tombstone
  at process start. Room v3's `MIGRATION_2_3` scrubbed the older ones.
- **`chosenDocNumbers`** never keeps a number no live document holds: pruned on
  delete, renamed when a document's number is corrected, filtered when a flight
  is copied forward.
- **Future timestamps**: `InterchangeMerge.summarise` clamps any `updatedAt` /
  `deletedAt` more than a day ahead of the device clock to now, so a file from
  a phone with a wrong clock cannot win every later merge.

## 7. The stable-ID prerequisite (iOS)

The SwiftData models have **no stable external IDs**. `persistentModelID` is
local to one store on one device — the same person synced by CloudKit to an iPad
has a different one there — and `designs/ios-app.md` already records that
*"SwiftData + CloudKit doesn't support unique constraints."* The merge (§6)
matches on `id`, so without one every round trip duplicates records, "newer
wins" has nothing to compare, and deletions cannot travel.

Android already has all three (`id`, `updatedAt`, `deletedAt` as soft-delete
columns). iOS needs the equivalent, but **not** the same soft-delete mechanism.

### Two fields on every model

`Person`, `TravelDocument`, `Aircraft`, `Flight`, `Trip` gain:

| Field | Type | Notes |
|---|---|---|
| `uuid` | `UUID?` | Exported as `id`, lowercase string. Imported records keep the file's id. |
| `updatedAt` | `Date?` | Stamped on every insert and change. `nil` = "older than anything". |

Both optional, because CloudKit requires new attributes to be optional or
defaulted, and because of two traps:

- **Do not write `var uuid = UUID()`.** The declared default can be applied as
  one constant to every existing row during migration, giving them all the same
  id. Backfill instead: on every launch, give each row whose `uuid` is `nil` its
  own `UUID()` — the same "runs every launch, writes only on a real difference"
  pattern as `backfillScheduleInstants()`. Every launch, not once, because an
  older build on another device keeps creating rows without one.
- **Do not backfill `updatedAt` with "now".** That would make stale iOS data
  win over newer Android edits on the first import. Leave it `nil`; the merge
  treats a missing timestamp as the oldest possible.

`updatedAt` is stamped centrally — one observer on the context's `willSave`
that sets it on every inserted and changed model — not in each edit view, where
one would inevitably be missed. Imported records keep the file's `updatedAt`, so
the import path must write it after (or bypass) the stamping.

Two iOS devices can backfill the same pre-existing record before CloudKit
syncs; CloudKit keeps one of the two uuids. Only an export made inside that
window carries the loser, and at worst it imports as a duplicate. Accepted.

### Tombstones in their own table, not soft-delete columns

Android keeps deleted rows with `deletedAt` set and filters them everywhere.
Doing that on iOS means changing every `modelContext.delete`, every `@Query`,
every fetch, and every relationship (a flight's crew still pointing at a
deleted person) — the largest and most error-prone part of the port, for no
user-visible gain.

Instead, deletes stay real deletes, and each one leaves a row in a new synced
model:

```swift
@Model final class DeletedRecord {
    var uuid: UUID?          // the deleted record's uuid
    var kind: String = ""    // "person" | "travelDocument" | "aircraft" | "flight" | "trip"
    var deletedAt: Date?
}
```

- **Recording:** written alongside the delete, captured before the object is
  gone (its `uuid` is unreadable afterwards). A record with no `uuid` was never
  exportable, so it needs no tombstone.
- **Export:** each `DeletedRecord` becomes a minimal record in its array —
  `{ "id", "updatedAt": deletedAt, "deletedAt" }` — with the kind's required
  fields filled (`departureInstant`/`arrivalInstant` for flights, `createdAt` for
  trips: use `deletedAt`). Android's merge reads only `id` and `deletedAt` from a
  tombstone and every other field has a default, so **neither the format nor
  Android changes.**
- **Import:** a tombstone in the file whose `deletedAt` is newer than the local
  record's `updatedAt` deletes that record *and* writes a local `DeletedRecord`,
  so the deletion keeps propagating on the next export. A tombstone for an id
  already tombstoned locally is unchanged.
- **Resurrection guard:** an incoming live record whose id has a local
  `DeletedRecord` newer than its `updatedAt` is skipped, exactly as Android
  skips it against a soft-deleted row.
- **"Delete all data" is not a deletion to propagate.** `LocalDataEraser` wipes
  `DeletedRecord` along with everything else and writes no tombstones: erasing
  one device must not erase the other through the next file.
- Tombstones are tiny and never pruned for now. If that ever matters, prune
  those older than a generous horizon (a year).

### Why now, and how it is paced

These are CloudKit-synced schema changes: the CloudKit production schema must
be deployed before the release, and older builds keep syncing without knowing
the fields exist (the `departureInstant` experience). The every-launch backfill
covers rows they create; edits they make don't bump `updatedAt`, which only
makes "newer wins" less precise until users update. Start it for a feature that
pays for itself, while CloudKit is the only consumer, rather than discover it
mid-port with rows already on two platforms.

---

## 8. Privacy, legal and framing

**`PRIVACY.md` needs a paragraph.** It currently says data never leaves the
device except transiently for form generation. An export file deliberately
leaves. Document what the file contains, that it is encrypted by default, and
that the user controls where it goes.

**`legal/GDPR.md` gains a portability entry** — §3 makes Art. 20 airtight rather
than merely arguable.

**Framing matters.** An export of "people" is an export of *other people's*
passport data. Someone will eventually use it to send crew details to another
pilot.

Frame the feature as **"move my data to my other device"** and **"backup"**.
Do not build a per-person share flow, and do not place it near anything that
reads as sharing. If a pilot chooses to forward the file onward that is their
call as controller of their own records — but the app must not suggest it.

---

## 9. Phasing

| Step | Where | Effort |
|---|---|---|
| **1.** `uuid` + `updatedAt` + `DeletedRecord` tombstone table | iOS | Small in code; paced by release cadence (§7) |
| **2.** Serializer + merge as a pure function, with golden-file tests | iOS | ~½ session |
| **3.** Encryption, passphrase generation + entry UI | iOS | ~½ session |
| **4.** `fileExporter` / `fileImporter` + preview sheet | iOS | ~½ session |
| **5.** ✅ `GET /account/export` (server half) | forms server | done 2026-10-02 |
| **6.** Plaintext GDPR variant + `PRIVACY.md` / `legal/GDPR.md` updates | iOS + docs | small |
| **7.** Kotlin importer against real fixtures | Android | falls out of [android-app.md](./android-app.md) Phase 1 |

Roughly **one to two sessions on iOS** plus the migration, which is small in
code and gated by release pace.

---

## 10. References

- [Android app](./android-app.md) — the plan this unblocks
- [iOS app](../ios-app.md) — models at `Models/`, existing CSV at `Views/PeopleListView.swift:257`
- [people_import](../people_import.md) — the CSV seeding format this does not replace
- `flyfun-weather/main/src/weatherbrief/api/account_export.py` — GDPR export precedent to follow
- `src/flightforms/api/app.py:93-95` — `_on_delete_user`, the coverage the server export must mirror
- `PRIVACY.md`, `legal/GDPR.md` — documents this feature changes
