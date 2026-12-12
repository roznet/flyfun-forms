"""Pydantic models for API request/response."""

import re
from datetime import date

from pydantic import BaseModel, field_validator, model_validator
from typing import Optional, Union

# Used with fullmatch: `$` alone would let a trailing newline through, and `\d`
# matches non-ASCII digits.
_ICAO_RE = re.compile(r"[A-Z]{4}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# A real 24-hour clock time, so "99:99" is a 422 here rather than a 500 in a filler.
_TIME_RE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def _validate_icao(v: str) -> str:
    v = v.upper()
    if not _ICAO_RE.fullmatch(v):
        raise ValueError("Invalid ICAO code")
    return v


def _validate_date(v: str) -> str:
    # The message never includes the value: dates of birth go through here,
    # and an unvalidated one used to reach the fillers' strptime, whose
    # ValueError (value included) ended up in the server log.
    if not _DATE_RE.fullmatch(v):
        raise ValueError("Date must be YYYY-MM-DD")
    try:
        date.fromisoformat(v)
    except ValueError:
        raise ValueError("Date must be a valid YYYY-MM-DD date") from None
    return v


def _validate_optional_date(v: Optional[str]) -> Optional[str]:
    """Like _validate_date, but None and "" (field left blank) pass through."""
    return _validate_date(v) if v else v


def _validate_time(v: str) -> str:
    if not _TIME_RE.fullmatch(v):
        raise ValueError("Time must be a valid HH:MM (00:00-23:59)")
    return v


class FlightData(BaseModel):
    origin: str
    destination: str
    departure_date: str  # YYYY-MM-DD
    departure_time_utc: str  # HH:MM
    arrival_date: str  # YYYY-MM-DD
    arrival_time_utc: str  # HH:MM
    nature: str = "private"
    contact: Optional[str] = None

    @field_validator("departure_date", "arrival_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        return _validate_date(v)

    @field_validator("departure_time_utc", "arrival_time_utc")
    @classmethod
    def validate_time(cls, v: str) -> str:
        return _validate_time(v)


class AircraftData(BaseModel):
    registration: str
    type: str
    owner: Optional[str] = None
    owner_address: Optional[str] = None
    is_airplane: bool = True
    usual_base: Optional[str] = None


class PersonData(BaseModel):
    function: Optional[str] = None  # Pilot, Captain, Crew
    first_name: str
    last_name: str
    dob: Optional[str] = None  # YYYY-MM-DD
    nationality: Optional[str] = None  # ISO alpha-3
    id_number: Optional[str] = None
    id_type: Optional[str] = None  # Passport, Identity card
    id_issuing_country: Optional[str] = None
    id_expiry: Optional[str] = None
    sex: Optional[str] = None
    place_of_birth: Optional[str] = None
    address: Optional[str] = None

    @field_validator("dob", "id_expiry")
    @classmethod
    def validate_dates(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_date(v)


class ConnectingFlightData(BaseModel):
    origin: str
    destination: str
    departure_date: str
    departure_time_utc: str
    arrival_date: str
    arrival_time_utc: str

    @field_validator("departure_date", "arrival_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        return _validate_date(v)

    @field_validator("departure_time_utc", "arrival_time_utc")
    @classmethod
    def validate_time(cls, v: str) -> str:
        return _validate_time(v)


class ReturnFlightData(ConnectingFlightData):
    """The flight coming back to the airport after a departure (book-outs)."""
    people_on_board: Optional[int] = None


class GenerateRequest(BaseModel):
    airport: str
    form: str

    @field_validator("airport")
    @classmethod
    def validate_airport(cls, v: str) -> str:
        return _validate_icao(v)

    flight: FlightData
    aircraft: AircraftData
    crew: list[PersonData]
    passengers: list[PersonData] = []
    connecting_flight: Optional[ConnectingFlightData] = None
    return_flight: Optional[ReturnFlightData] = None
    extra_fields: Optional[dict[str, Union[str, dict[str, str]]]] = None
    observations: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _drop_incomplete_connecting_flight(cls, data):
        # Older app builds auto-detect a nearby flight as the connecting leg
        # and may forward empty time strings when those fields are unset on
        # the source flight. Treat that as no connecting flight rather than
        # failing the whole request.  Same for the return flight.
        if isinstance(data, dict):
            for key in ("connecting_flight", "return_flight"):
                cf = data.get(key)
                if isinstance(cf, dict):
                    if not cf.get("departure_time_utc") or not cf.get("arrival_time_utc"):
                        data[key] = None
        return data


class ValidationError(BaseModel):
    field: str
    error: str
    value: Optional[str] = None


class ValidateResponse(BaseModel):
    valid: bool
    errors: list[ValidationError] = []


class EmailConfig(BaseModel):
    to: list[str] = []
    cc: list[str] = []


class FormInfo(BaseModel):
    id: str
    label: str
    version: str
    required_fields: dict
    extra_fields: list[dict] = []
    max_crew: int
    max_passengers: int
    has_connecting_flight: bool
    # The client should send the flight coming back to the airport (book-outs)
    has_return_flight: bool = False
    time_reference: str
    send_to: Optional[str] = None
    email: Optional[EmailConfig] = None
    # "document" is a generated file (/generate); "web" is an official web
    # page the client opens and prefills (/prefill).
    kind: str = "document"
    # "departure" / "arrival" when the form only applies to one side
    direction: Optional[str] = None


class AirportInfo(BaseModel):
    icao: str
    name: str
    forms: list[str]


class AirportDetail(BaseModel):
    icao: str
    name: str
    forms: list[FormInfo]


class PrefixInfo(BaseModel):
    prefix: str
    country: str
    forms: list[str]


class DefaultFormInfo(BaseModel):
    forms: list[str]


class AirportsResponse(BaseModel):
    airports: list[AirportInfo]
    prefixes: list[PrefixInfo]
    defaults: list[DefaultFormInfo] = []


class FillField(BaseModel):
    # The page's input name — also the key a direct form POST would send
    name: str
    value: str
    type: str = "text"  # "text" or "checkbox" ("true" / "false")


class FillPlan(BaseModel):
    """How to prefill an official web form: its page, and a value per input."""
    form: str
    label: str
    url: str
    # CSS selector of the <form> to fill, for pages holding several forms
    scope: Optional[str] = None
    # Shown to the pilot next to the page (e.g. which time reference it uses)
    note: Optional[str] = None
    fields: list[FillField]


class EmailTextRequest(BaseModel):
    airport: str
    form: str

    @field_validator("airport")
    @classmethod
    def validate_airport(cls, v: str) -> str:
        return _validate_icao(v)

    origin: str
    destination: str
    departure_date: str  # YYYY-MM-DD
    registration: str
    aircraft_type: Optional[str] = None

    @field_validator("departure_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        return _validate_date(v)


class EmailTextResponse(BaseModel):
    subject_en: str
    body_en: str
    subject_local: str
    body_local: str
    # ISO 639-1 code for the airport's local language ("fr", "de", "it",
    # …), or "" when the airport is in an English-speaking country / no
    # local mapping. Clients use this to pick body_local vs body_en
    # against the user's spoken languages.
    local_language: str = ""
