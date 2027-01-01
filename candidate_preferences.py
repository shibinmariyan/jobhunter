"""Candidate-owned private preferences and search configuration."""
import re
from decimal import Decimal, InvalidOperation

from resume_location import FIELDS, configured_location, country_options, resume_location

WORK_TYPES = ("remote", "hybrid", "onsite")
EMPLOYMENT_TYPES = ("full_time", "part_time", "contract", "internship")
VISA_OPTIONS = ("unspecified", "authorized", "sponsorship_required", "sponsorship_preferred")
MAX_VISAS = 30


def defaults(registry, config=None):
    config = config or {}
    region = config.get("region") or resume_location(registry)["region"]
    return {
        "region": region,
        "locations": config.get("locations", []),
        "include_current_region": config.get("include_current_region", True),
        "all_locations": config.get("all_locations", bool(config and not config.get("region") and not config.get("locations"))),
        "work_types": config.get("work_types", list(WORK_TYPES) if not config or config.get("include_remote") else ["hybrid", "onsite"]),
        "employment_types": config.get("employment_types", list(EMPLOYMENT_TYPES)),
        "currency": config.get("currency", ""),
        "current_ctc": None,
        "expected_ctc": config.get("expected_ctc"),
        "visas": config.get("visas", []),
        "visa_option": config.get("visa_option", "unspecified"),
        "visa_notes": "",
    }


def choices(values, allowed, label):
    if not isinstance(values, list) or not values or any(value not in allowed for value in values):
        raise ValueError(f"Choose at least one valid {label}.")
    return [value for value in allowed if value in values]


def amount(value):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError("Enter a valid annual CTC amount.")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Enter a valid annual CTC amount.") from None
    if not number.is_finite() or not 0 <= number <= 1_000_000_000_000 or number.as_tuple().exponent < -2:
        raise ValueError("Enter an annual CTC between 0 and 1 trillion, with at most two decimal places.")
    return float(number)


def visa_countries(entries):
    """Validate the visa status for each country; visa_option covers all other countries."""
    names = {option["code"]: option["name"] for option in country_options()}
    if not isinstance(entries, list) or len(entries) > MAX_VISAS:
        raise ValueError(f"Add up to {MAX_VISAS} visa countries.")
    visas = {}
    for entry in entries:
        code, status, kind = (str(entry.get(key) or "").strip() for key in ("country_code", "status", "visa_type"))
        code = code.lower()
        if code not in names:
            raise ValueError("Choose a country for each visa entry.")
        if code in visas:
            raise ValueError(f"{names[code]} is listed twice under visas. Keep one entry for each country.")
        if status not in VISA_OPTIONS[1:]:
            raise ValueError(f"Choose your work authorization for {names[code]}.")
        if len(kind) > 80:
            raise ValueError("Visa type must be under 80 characters.")
        visas[code] = {"country": names[code], "country_code": code, "status": status, "visa_type": kind}
    return list(visas.values())


def validate(registry, data):
    manual = {key: data.get("region", {}).get(key, "").strip() for key in FIELDS}
    manual = {key: value for key, value in manual.items() if value}
    region, source = configured_location(registry, manual)
    if region.get("country_code") and not re.fullmatch("[A-Za-z]{2}", region["country_code"]):
        raise ValueError("Country code must contain two letters.")
    if "country_code" in region:
        region["country_code"] = region["country_code"].lower()
    if any(len(value) > 120 for value in region.values()):
        raise ValueError("Location fields must be under 120 characters.")
    locations = list(dict.fromkeys(value.strip() for value in data["locations"] if value.strip()))
    if len(locations) > 50 or any(len(value) > 120 for value in locations):
        raise ValueError("Enter up to 50 expected locations of 120 characters each.")
    include_current = data["include_current_region"]
    unrestricted = data["all_locations"]
    if not isinstance(include_current, bool) or not isinstance(unrestricted, bool):
        raise ValueError("Choose valid location preferences.")
    if not unrestricted and not locations and (not include_current or source in {"missing", "conflicting"}):
        raise ValueError("Enter your current or expected location, or allow all locations.")
    work_types = choices(data["work_types"], WORK_TYPES, "work arrangement")
    employment = choices(data["employment_types"], EMPLOYMENT_TYPES, "employment type")
    currency = data["currency"].strip().upper()
    current, expected = amount(data.get("current_ctc")), amount(data.get("expected_ctc"))
    if currency and not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("Enter a three-letter currency code, such as INR, USD or EUR.")
    if (current is not None or expected is not None) and not currency:
        raise ValueError("Choose a currency for your CTC amounts.")
    visa = data["visa_option"]
    if visa not in VISA_OPTIONS:
        raise ValueError("Choose a valid visa preference.")
    notes = data.get("visa_notes", "").strip()
    if len(notes) > 1000:
        raise ValueError("Visa notes must be under 1,000 characters.")
    return {"region": region, "locations": locations, "include_current_region": include_current,
            "all_locations": unrestricted, "work_types": work_types, "employment_types": employment,
            "currency": currency, "current_ctc": current, "expected_ctc": expected,
            "visas": visa_countries(data.get("visas", [])), "visa_option": visa, "visa_notes": notes}


def apply(config, preferences):
    """Copy discovery preferences; exclude current pay and private visa notes."""
    return {**config, **{key: preferences[key] for key in (
        "region", "locations", "include_current_region", "all_locations", "work_types",
        "employment_types", "currency", "expected_ctc", "visa_option")},
        # Preferences saved before visas were set for each country have no list.
        "visas": preferences.get("visas", []),
        "include_remote": "remote" in preferences["work_types"]}
