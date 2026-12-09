"""Tests for document fillers — PDF, French customs PDF, XLSX.

Each test generates a real document from the production template and verifies
the output is valid and contains expected data.
"""

import re
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader
from openpyxl import load_workbook

from flightforms.api.models import GenerateRequest
from flightforms.fillers.pdf_filler import (
    fill_pdf,
    _parse_date,
    _resolve_field_pattern,
    _template_font_sizes,
)
from flightforms.fillers.french_customs_filler import fill_french_customs, _suffix
from flightforms.fillers.xlsx_filler import fill_xlsx
from flightforms.registry import MappingRegistry
from tests.conftest import (
    MAPPINGS_DIR,
    TEMPLATES_DIR,
    StubAirportResolver,
    make_aircraft,
    make_crew_member,
    make_flight,
    make_passenger,
    make_pilot,
    make_second_passenger,
)


# ── Helper functions ──────────────────────────────────────────────────────────

class TestParseDatePdf:
    def test_simple(self):
        assert _parse_date("2099-06-15", "%d/%m/%Y") == "15/06/2099"

    def test_day_month_year(self):
        result = _parse_date("2099-01-03", "%d %B %Y")
        assert "3" in result and "January" in result and "2099" in result


class TestResolveFieldPattern:
    def test_zero_based(self):
        assert _resolve_field_pattern("FieldRow{i}", 0) == "FieldRow0"
        assert _resolve_field_pattern("FieldRow{i}", 2) == "FieldRow2"

    def test_one_based(self):
        assert _resolve_field_pattern("FieldRow{n}", 0) == "FieldRow1"
        assert _resolve_field_pattern("FieldRow{n}", 2) == "FieldRow3"

    def test_both(self):
        assert _resolve_field_pattern("F{i}_R{n}", 1) == "F1_R2"


class TestFrenchCustomsSuffix:
    def test_first_row(self):
        assert _suffix(0) == ""

    def test_second_row(self):
        assert _suffix(1) == "_2"

    def test_third_row(self):
        assert _suffix(2) == "_3"


# ── PDF filler (LSGS) ────────────────────────────────────────────────────────

class TestPdfFillerLSGS:
    @pytest.fixture
    def registry(self):
        return MappingRegistry(str(MAPPINGS_DIR), str(TEMPLATES_DIR))

    @pytest.fixture
    def resolver(self):
        return StubAirportResolver()

    def _generate(self, registry, resolver, flatten=False) -> bytes:
        mapping = registry.get_form("LSGS", "lsgs")
        request = GenerateRequest(
            airport="LSGS",
            form="lsgs",
            flight=make_flight(origin="ZZZZ", destination="LSGS"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
            passengers=[make_passenger()],
        )
        return fill_pdf(
            registry.get_template_path(mapping),
            mapping,
            request,
            resolver,
            flatten=flatten,
        )

    def test_output_is_valid_pdf(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        assert len(pdf_bytes) > 0
        reader = PdfReader(BytesIO(pdf_bytes))
        assert len(reader.pages) >= 1

    def test_output_flattened(self, registry, resolver):
        reader = PdfReader(BytesIO(self._generate(registry, resolver, flatten=True)))
        # No form left to edit (the template's non-field annotations stay)...
        assert "/AcroForm" not in reader.trailer["/Root"]
        for page in reader.pages:
            for annot in page.get("/Annots", []):
                assert annot.get_object()["/Subtype"] != "/Widget"
        # ...and the values are painted on the page
        text = reader.pages[0].extract_text()
        assert "ZZ-TST" in text
        assert "Kowalski" in text

    def test_fields_filled(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver, flatten=False)
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        # Registration should appear in the field values
        reg_field = fields.get("Text7")
        if reg_field:
            val = reg_field.get("/V", "")
            assert "ZZ-TST" in str(val)

    def test_direction_arrival(self, registry, resolver):
        """When destination == airport, direction should be inbound."""
        mapping = registry.get_form("LSGS", "lsgs")
        request = GenerateRequest(
            airport="LSGS",
            form="lsgs",
            flight=make_flight(origin="ZZZZ", destination="LSGS"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        # Just verify it doesn't crash; direction logic is internal
        result = fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        assert len(result) > 0

    def test_direction_departure(self, registry, resolver):
        mapping = registry.get_form("LSGS", "lsgs")
        request = GenerateRequest(
            airport="LSGS",
            form="lsgs",
            flight=make_flight(origin="LSGS", destination="ZZZZ"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        result = fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        assert len(result) > 0

    def test_multiple_crew_and_passengers(self, registry, resolver):
        mapping = registry.get_form("LSGS", "lsgs")
        request = GenerateRequest(
            airport="LSGS",
            form="lsgs",
            flight=make_flight(origin="ZZZZ", destination="LSGS"),
            aircraft=make_aircraft(),
            crew=[make_pilot(), make_crew_member()],
            passengers=[make_passenger(), make_second_passenger()],
        )
        result = fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        assert len(result) > 0


# ── French customs PDF ────────────────────────────────────────────────────────

class TestFrenchCustomsFiller:
    @pytest.fixture
    def registry(self):
        return MappingRegistry(str(MAPPINGS_DIR), str(TEMPLATES_DIR))

    @pytest.fixture
    def resolver(self):
        return StubAirportResolver()

    def _generate(self, registry, resolver, flatten=False) -> bytes:
        mapping = registry.get_form("LFAC", "french_customs")
        request = GenerateRequest(
            airport="LFAC",
            form="french_customs",
            flight=make_flight(origin="ZZZZ", destination="LFAC"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
            passengers=[make_passenger(), make_second_passenger()],
        )
        return fill_french_customs(
            registry.get_template_path(mapping),
            mapping,
            request,
            resolver,
            flatten=flatten,
        )

    def test_output_is_valid_pdf(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        reader = PdfReader(BytesIO(pdf_bytes))
        assert len(reader.pages) >= 1

    def test_flattened(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver, flatten=True)
        reader = PdfReader(BytesIO(pdf_bytes))
        # Flattened PDF should have no widget annotations on pages
        for page in reader.pages:
            annots = page.get("/Annots", [])
            assert len(annots) == 0
        assert "/AcroForm" not in reader.trailer["/Root"]
        # Both pages share one /Resources: page 2's fields must not replace
        # page 1's values
        text = reader.pages[0].extract_text()
        assert "ZZ-TST" in text
        assert "Kowalski" in text

    def test_combined_person_list(self, registry, resolver):
        """Crew + passengers should be combined — 1 crew + 2 pax = 3 people."""
        mapping = registry.get_form("LFAC", "french_customs")
        request = GenerateRequest(
            airport="LFAC",
            form="french_customs",
            flight=make_flight(origin="ZZZZ", destination="LFAC"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
            passengers=[make_passenger(), make_second_passenger()],
        )
        # Just verify it generates without error for 3 people
        result = fill_french_customs(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        assert len(result) > 0

    def test_departure_direction(self, registry, resolver):
        mapping = registry.get_form("LFAC", "french_customs")
        request = GenerateRequest(
            airport="LFAC",
            form="french_customs",
            flight=make_flight(origin="LFAC", destination="ZZZZ"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        result = fill_french_customs(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        assert len(result) > 0


# ── PDF filler (LFQA customs) ────────────────────────────────────────────────

class TestPdfFillerLFQA:
    @pytest.fixture
    def registry(self):
        return MappingRegistry(str(MAPPINGS_DIR), str(TEMPLATES_DIR))

    @pytest.fixture
    def resolver(self):
        return StubAirportResolver()

    def _generate(self, registry, resolver, origin="ZZZZ", destination="LFQA") -> bytes:
        mapping = registry.get_form("LFQA", "lfqa")
        request = GenerateRequest(
            airport="LFQA",
            form="lfqa",
            flight=make_flight(origin=origin, destination=destination),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
            passengers=[make_passenger()],
            observations="Fictional test observation",
        )
        return fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )

    def test_output_is_valid_pdf(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        reader = PdfReader(BytesIO(pdf_bytes))
        assert len(reader.pages) >= 1

    def test_arrival_mark(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver, origin="ZZZZ", destination="LFQA")
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert fields["DEMANDE DARRIVEE"].get("/V") == "X"
        assert fields["DEMANDE DE DEPART"].get("/V") in ("", None)

    def test_departure_mark(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver, origin="LFQA", destination="ZZZZ")
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert fields["DEMANDE DE DEPART"].get("/V") == "X"
        assert fields["DEMANDE DARRIVEE"].get("/V") in ("", None)

    def test_arrival_fills_arrival_side_only(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver, origin="ZZZZ", destination="LFQA")
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert "ZZ-TST" in str(fields["ARRIVALAIRCRAFTREG"].get("/V", ""))
        assert fields.get("DEPARTUREAIRCRAFTREG", {}).get("/V") is None

    def test_departure_fills_departure_side_only(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver, origin="LFQA", destination="ZZZZ")
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert "ZZ-TST" in str(fields["DEPARTUREAIRCRAFTREG"].get("/V", ""))
        assert fields.get("ARRIVALAIRCRAFTREG", {}).get("/V") is None

    def test_crew_filled(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert str(fields["NOM NAMERow1"].get("/V", "")) == "Kowalski"
        assert str(fields["PRENOMRow1"].get("/V", "")) == "Zara"

    def test_passenger_filled(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert str(fields["NOM NAMERow1_2"].get("/V", "")) == "Petrova"
        assert str(fields["PRENOMRow1_2"].get("/V", "")) == "Lina"

    def test_observations_filled(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert str(fields["OBSERVATIONS"].get("/V", "")) == "Fictional test observation"

    def test_airport_icao_filled(self, registry, resolver):
        pdf_bytes = self._generate(registry, resolver)
        reader = PdfReader(BytesIO(pdf_bytes))
        fields = reader.get_fields() or {}
        assert str(fields["AIRPORTICAO"].get("/V", "")) == "LFQA"


# ── XLSX filler (GAR) ─────────────────────────────────────────────────────────

class TestXlsxFiller:
    @pytest.fixture
    def registry(self):
        return MappingRegistry(str(MAPPINGS_DIR), str(TEMPLATES_DIR))

    @pytest.fixture
    def resolver(self):
        return StubAirportResolver()

    def _generate(self, registry, resolver) -> bytes:
        mapping = registry.get_form("EGKA", "gar")
        request = GenerateRequest(
            airport="EGKA",
            form="gar",
            flight=make_flight(origin="ZZZZ", destination="EGKA"),
            aircraft=make_aircraft(),
            crew=[make_pilot(), make_crew_member()],
            passengers=[make_passenger()],
            extra_fields={
                "reason_for_visit": "Based",
                "responsible_person": {"name": "Zara Kowalski", "address": "7 Birch Lane"},
            },
        )
        return fill_xlsx(
            registry.get_template_path(mapping), mapping, request, resolver
        )

    def test_output_is_valid_xlsx(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        assert "GAR" in wb.sheetnames

    def test_header_direction(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        assert ws["B2"].value == "ARRIVAL"

    def test_header_departure_direction(self, registry, resolver):
        mapping = registry.get_form("EGKA", "gar")
        request = GenerateRequest(
            airport="EGKA",
            form="gar",
            flight=make_flight(origin="EGKA", destination="ZZZZ"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
            extra_fields={
                "reason_for_visit": "Based",
                "responsible_person": {"name": "Zara Kowalski", "address": "7 Birch Lane"},
            },
        )
        xlsx_bytes = fill_xlsx(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        assert ws["B2"].value == "DEPARTURE"

    def test_registration_filled(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        assert ws["B5"].value == "ZZ-TST"

    def test_crew_rows(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        # Crew starts at row 9, columns E=last_name, F=first_name
        assert ws["E9"].value == "Kowalski"
        assert ws["F9"].value == "Zara"
        assert ws["E10"].value == "Bergström"
        assert ws["F10"].value == "Tariq"

    def test_passenger_rows(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        # Passengers start at row 20
        assert ws["E20"].value == "Petrova"
        assert ws["F20"].value == "Lina"

    def test_extra_field_choice(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        assert ws["B6"].value == "Based"

    def test_extra_field_person_address(self, registry, resolver):
        xlsx_bytes = self._generate(registry, resolver)
        wb = load_workbook(BytesIO(xlsx_bytes))
        ws = wb["GAR"]
        # responsible_person address maps to D6
        assert ws["D6"].value == "7 Birch Lane"

    def test_formula_like_input_stays_text(self, registry, resolver):
        """A field starting with "=" is written as text, never as a formula."""
        mapping = registry.get_form("EGKA", "gar")
        pilot = make_pilot().model_copy(update={"first_name": '=HYPERLINK("http://x.test","y")'})
        request = GenerateRequest(
            airport="EGKA",
            form="gar",
            flight=make_flight(origin="ZZZZ", destination="EGKA"),
            aircraft=make_aircraft(),
            crew=[pilot],
            extra_fields={
                "reason_for_visit": "Based",
                "responsible_person": {"name": "Zara Kowalski", "address": "=1+1"},
            },
        )
        wb = load_workbook(BytesIO(fill_xlsx(
            registry.get_template_path(mapping), mapping, request, resolver
        )))
        ws = wb["GAR"]
        for ref, expected in (("F9", '=HYPERLINK("http://x.test","y")'), ("D6", "=1+1")):
            assert ws[ref].value == expected
            assert ws[ref].data_type == "s", ref

    def test_no_extra_fields(self, registry, resolver):
        """Generation should work even without extra fields."""
        mapping = registry.get_form("EGKA", "gar")
        request = GenerateRequest(
            airport="EGKA",
            form="gar",
            flight=make_flight(origin="ZZZZ", destination="EGKA"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        result = fill_xlsx(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        assert len(result) > 0


class TestLocalTimeConversion:
    """Forms printing local time must convert the date along with the time.

    A UTC evening slot falls on the next day in Europe/Paris, and a customs
    pre-notification carrying a local time against the UTC date misdates the
    flight by a day.
    """

    @pytest.fixture
    def registry(self):
        return MappingRegistry(str(MAPPINGS_DIR), str(TEMPLATES_DIR))

    @pytest.fixture
    def resolver(self):
        return StubAirportResolver()

    def _late_flight(self):
        """Arrives 23:50Z on 1 June — 01:50 on 2 June in Paris (CEST)."""
        flight = make_flight(origin="ZZZZ", destination="LFRM")
        flight.departure_date = "2099-06-01"
        flight.departure_time_utc = "22:00"
        flight.arrival_date = "2099-06-01"
        flight.arrival_time_utc = "23:50"
        return flight

    def _fill_lfrm(self, registry, resolver, flight):
        mapping = registry.get_form("LFRM", "lfrm")
        request = GenerateRequest(
            airport="LFRM",
            form="lfrm",
            flight=flight,
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        pdf_bytes = fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        return PdfReader(BytesIO(pdf_bytes)).get_fields() or {}

    def test_date_rolls_with_time_across_midnight(self, registry, resolver):
        fields = self._fill_lfrm(registry, resolver, self._late_flight())
        assert fields["ARRIVAL_LOCAL_TIME"].get("/V") == "01:50"
        assert fields["ARRIVAL_DATE"].get("/V") == "02/06/2099"

    def test_date_unchanged_when_conversion_stays_in_day(self, registry, resolver):
        # 10:45Z on 15 June is 12:45 the same day in Paris
        fields = self._fill_lfrm(
            registry, resolver, make_flight(origin="ZZZZ", destination="LFRM")
        )
        assert fields["ARRIVAL_LOCAL_TIME"].get("/V") == "12:45"
        assert fields["ARRIVAL_DATE"].get("/V") == "15/06/2099"

    def test_french_customs_date_rolls_with_time(self, registry, resolver):
        mapping = registry.get_form("LFRM", "french_customs")
        request = GenerateRequest(
            airport="LFRM",
            form="french_customs",
            flight=self._late_flight(),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        pdf_bytes = fill_french_customs(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        fields = PdfReader(BytesIO(pdf_bytes)).get_fields() or {}
        assert fields["Zone de texte 12"].get("/V") == "01:50"
        assert fields["Zone de texte 10"].get("/V") == "2 June 2099"

    def test_utc_form_leaves_date_and_time_alone(self, registry, resolver):
        """A mapping without time_reference "local" must not shift anything."""
        mapping = registry.get_form("LFQA", "lfqa")
        assert mapping.time_reference == "utc"
        flight = self._late_flight()
        flight.destination = "LFQA"
        request = GenerateRequest(
            airport="LFQA",
            form="lfqa",
            flight=flight,
            aircraft=make_aircraft(),
            crew=[make_pilot()],
        )
        pdf_bytes = fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )
        fields = PdfReader(BytesIO(pdf_bytes)).get_fields() or {}
        assert fields["ARRIVALFLIGHTTIME"].get("/V") == "23:50"
        assert fields["ARRIVALFLIGHTDATE"].get("/V") == "01/06/2099"


class TestTextAppearances:
    """Text must be drawn inside its field box.

    Snapshot tests only compare field values, so nothing else in the suite
    would notice a value rendering at a size that overflows its box — the
    clipping this logic exists to prevent.
    """

    @pytest.fixture
    def registry(self):
        return MappingRegistry(str(MAPPINGS_DIR), str(TEMPLATES_DIR))

    @pytest.fixture
    def resolver(self):
        return StubAirportResolver()

    @staticmethod
    def _drawn_text(pdf_bytes: bytes) -> dict:
        """{field name: (font size, baseline offset, box height)} as drawn."""
        reader = PdfReader(BytesIO(pdf_bytes))
        drawn = {}
        for page in reader.pages:
            for annot_ref in page.get("/Annots", []) or []:
                annot = annot_ref.get_object()
                parent = annot.get("/Parent")
                name = annot.get("/T") or (
                    parent.get_object().get("/T") if parent is not None else None
                )
                ap = annot.get("/AP")
                if not name or not ap or "/N" not in ap:
                    continue
                stream = ap["/N"].get_object()
                if not hasattr(stream, "get_data"):
                    continue  # button appearance-state dictionary
                data = stream.get_data().decode("latin-1")
                size = re.search(r"/Helv\s+([\d.]+)\s+Tf", data)
                baseline = re.search(r"([-\d.]+)\s+Td", data)
                if not size or not baseline:
                    continue
                rect = annot.get("/Rect")
                height = abs(float(rect[3]) - float(rect[1]))
                drawn[name] = (float(size.group(1)), float(baseline.group(1)), height)
        return drawn

    def _fill_lfrm(self, registry, resolver) -> bytes:
        mapping = registry.get_form("LFRM", "lfrm")
        request = GenerateRequest(
            airport="LFRM",
            form="lfrm",
            flight=make_flight(origin="ZZZZ", destination="LFRM"),
            aircraft=make_aircraft(),
            crew=[make_pilot()],
            passengers=[make_passenger()],
        )
        return fill_pdf(
            registry.get_template_path(mapping), mapping, request, resolver
        )

    def test_template_font_sizes_distinguishes_fixed_from_auto(self, registry):
        mapping = registry.get_form("LFRM", "lfrm")
        sizes = _template_font_sizes(PdfReader(str(registry.get_template_path(mapping))))
        # Boxes drawn in the top block declare a fixed 12pt
        assert sizes["ARRIVAL_COUNTRY"] == 12.0
        # Table cells inherit the form-level "/Helv 0 Tf" — 0 means auto-size
        assert sizes["NOM NAMERow1"] == 0.0

    def test_every_value_is_drawn_inside_its_box(self, registry, resolver):
        """The regression guard: nothing overflows, nothing sits below the box."""
        drawn = self._drawn_text(self._fill_lfrm(registry, resolver))
        assert drawn, "no appearance streams found"
        for name, (size, baseline, height) in drawn.items():
            assert size <= height, f"{name}: {size}pt in a {height}pt box"
            assert baseline >= 0, f"{name}: baseline {baseline} is below the box"

    def test_oversized_fixed_field_is_shrunk(self, registry, resolver):
        """ARRIVAL_COUNTRY declares 12pt in a ~9.6pt box — the LFQA bug."""
        size, baseline, height = self._drawn_text(
            self._fill_lfrm(registry, resolver)
        )["ARRIVAL_COUNTRY"]
        assert height < 12, "template changed; this field is no longer oversized"
        assert size <= height - 2
        assert baseline >= 0

    def test_fitting_fixed_size_is_left_as_authored(self, registry, resolver):
        """OBSERVATIONS declares 12pt in a tall box, so it keeps that size."""
        size, _, height = self._drawn_text(
            self._fill_lfrm(registry, resolver)
        )["OBSERVATIONS"]
        assert height > 12, "template changed; this field is no longer roomy"
        assert size == 12.0

    def test_autosize_field_is_capped_at_12pt(self, registry, resolver):
        """Auto-size fields cap at 12pt even in a box with room to spare."""
        size, _, height = self._drawn_text(
            self._fill_lfrm(registry, resolver)
        )["NOM NAMERow1"]
        assert height > 14, "template changed; this row is no longer tall"
        assert size == 12.0
