"""T1–T3: parsing helpers. Rules: TASKS.md and DATASET.md."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
import re

#T1 Constants
_EMPTY_TOKENS = {"", "-", "n/a", "na", "null", "none"}
_STRIP_WORDS_RE = re.compile(r"(?:so'm|som|uzs|usd|kzt|\$)", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"[\s\u00a0\u202f\u2009]+")
_TWO_DECIMALS = Decimal("0.01")

#T2 Constants
_TASHKENT_OFFSET = dt.timezone(dt.timedelta(hours=5))
_EPOCH_RE = re.compile(r"^\d{9,11}$")
_TZ_SUFFIX_RE = re.compile(r"(?:Z|[+-]\d{2})$", re.IGNORECASE)
_NAIVE_DT_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
)

# T3 Constants
_WEIGHT_RE = re.compile(
    r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*(kg|g)?\s*$",
    re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"\d+")

def parse_amount(value) -> Decimal | None:
    """T1. A money string (or int/Decimal) -> Decimal with exactly 2 decimals, None if empty, ValueError if invalid."""
    if value is None:
        return None

    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid amount")

    if isinstance(value, int):
        return Decimal(value).quantize(_TWO_DECIMALS)

    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite Decimal is not a valid amount")
        exp = value.as_tuple().exponent
        if isinstance(exp, int) and exp < -2:
            raise ValueError("More than 2 decimal places not allowed")
        return value.quantize(_TWO_DECIMALS)

    if not isinstance(value, str):
        raise ValueError(f"Unsupported type for amount: {type(value).__name__}")

    trimmed = value.strip()
    if trimmed.lower() in _EMPTY_TOKENS:
        return None

    cleaned = _STRIP_WORDS_RE.sub("", trimmed)
    cleaned = _WHITESPACE_RE.sub("", cleaned)

    if not cleaned:
        raise ValueError(f"Invalid amount string: {value!r}")

    negative = False
    if cleaned.startswith("-"):
        negative = True
        cleaned = cleaned[1:]
    elif cleaned.startswith("+"):
        cleaned = cleaned[1:]

    if not cleaned or not re.fullmatch(r"[0-9.,]+", cleaned):
        raise ValueError(f"Invalid characters in amount: {value!r}")

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    int_raw = cleaned
    frac_raw: str | None = None

    if has_dot and has_comma:
        last_dot = cleaned.rfind(".")
        last_comma = cleaned.rfind(",")
        if last_dot > last_comma:
            dec_sep, grp_sep = ".", ","
        else:
            dec_sep, grp_sep = ",", "."

        dec_pos = cleaned.rfind(dec_sep)
        int_raw = cleaned[:dec_pos]
        frac_raw = cleaned[dec_pos + 1 :]
        if grp_sep in frac_raw:
            raise ValueError(f"Thousands separator after decimal point: {value!r}")
        int_raw = _parse_grouped_int(int_raw, grp_sep, value)
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        count = cleaned.count(sep)
        if count == 1:
            left, right = cleaned.split(sep)
            if len(right) in (1, 2) and right.isdigit():
                int_raw = _parse_plain_int(left, value)
                frac_raw = right
            elif len(right) == 3 and right.isdigit():
                int_raw = _parse_grouped_int(cleaned, sep, value)
            else:
                raise ValueError(f"Ambiguous or invalid decimal/thousands format: {value!r}")
        else:
            int_raw = _parse_grouped_int(cleaned, sep, value)
    else:
        int_raw = _parse_plain_int(cleaned, value)

    if frac_raw is not None:
        if not re.fullmatch(r"\d{1,2}", frac_raw):
            raise ValueError(f"Invalid fractional digits: {value!r}")
        num_str = f"{int_raw}.{frac_raw}"
    else:
        num_str = int_raw

    if negative:
        num_str = f"-{num_str}"

    try:
        return Decimal(num_str).quantize(_TWO_DECIMALS)
    except InvalidOperation as exc:
        raise ValueError(f"Could not parse amount: {value!r}") from exc


def _parse_plain_int(part: str, original: str) -> str:
    if not re.fullmatch(r"\d+", part):
        raise ValueError(f"Invalid integer part: {original!r}")
    return part


def _parse_grouped_int(part: str, sep: str, original: str) -> str:
    groups = part.split(sep)
    if len(groups) < 2:
        raise ValueError(f"Expected grouped integer: {original!r}")
    if not re.fullmatch(r"\d{1,3}", groups[0]):
        raise ValueError(f"Invalid leading thousands group: {original!r}")
    for grp in groups[1:]:
        if not re.fullmatch(r"\d{3}", grp):
            raise ValueError(f"Invalid thousands group: {original!r}")
    return "".join(groups)

def parse_datetime(value) -> dt.datetime | None:
    """T2. Any supported timestamp -> NAIVE datetime in Tashkent local time (UTC+5). None if empty."""
    if _is_empty_input(value):
        return None
    if not isinstance(value, str):
        raise ValueError(f"Unsupported type for datetime: {type(value).__name__}")

    text = value.strip()

    if _EPOCH_RE.fullmatch(text):
        seconds = int(text)
        utc_dt = dt.datetime.fromtimestamp(seconds, tz=dt.timezone.utc)
        return utc_dt.astimezone(_TASHKENT_OFFSET).replace(tzinfo=None)

    if _TZ_SUFFIX_RE.search(text):
        iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            aware_dt = dt.datetime.fromisoformat(iso_text)
        except ValueError as exc:
            raise ValueError(f"Invalid timezone-aware datetime: {value!r}") from exc
        if aware_dt.tzinfo is None:
            raise ValueError(f"Expected timezone info in datetime: {value!r}")
        return aware_dt.astimezone(_TASHKENT_OFFSET).replace(tzinfo=None)

    for fmt in _NAIVE_DT_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue

    raise ValueError(f"Invalid datetime: {value!r}")

def _is_empty_input(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _EMPTY_TOKENS
    return False

def parse_date(value) -> dt.date | None:
    """T2. YYYY-MM-DD, DD.MM.YYYY or MM/DD/YYYY -> date. None if empty."""
    if _is_empty_input(value):
        return None
    if not isinstance(value, str):
        raise ValueError(f"Unsupported type for date: {type(value).__name__}")

    text = value.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"Invalid date: {value!r}")


def parse_weight(value) -> float | None:
    """T3. '1.5', '1,5', '2.25 kg', '1500g' -> kilograms rounded to 3 decimals. None if empty."""
    if _is_empty_input(value):
        return None

    if isinstance(value, bool):
        raise ValueError(f"Boolean is not a valid weight: {value!r}")

    if isinstance(value, (int, float, Decimal)):
        dec_val = Decimal(str(value))
        if not dec_val.is_finite() or dec_val <= 0:
            raise ValueError(f"Weight must be a positive finite number: {value!r}")
        return round(float(dec_val), 3)

    if not isinstance(value, str):
        raise ValueError(f"Unsupported type for weight: {type(value).__name__}")

    match = _WEIGHT_RE.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid weight format: {value!r}")

    num_str, unit = match.groups()
    normalized_num = num_str.replace(",", ".")

    try:
        amount = Decimal(normalized_num)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid weight number: {value!r}") from exc

    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"Weight must be a positive finite number: {value!r}")

    if unit is not None and unit.lower() == "g":
        amount = amount / Decimal("1000")

    return round(float(amount), 3)


def normalize_phone(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (str, int, float, Decimal)):
        raw_text = str(value)
    else:
        return None

    digits = "".join(_DIGITS_RE.findall(raw_text))

    if len(digits) == 12 and digits.startswith("998"):
        return f"+{digits}"
    if len(digits) == 9:
        return f"+998{digits}"
    if len(digits) == 10 and digits.startswith("8"):
        return f"+998{digits[1:]}"

    return None