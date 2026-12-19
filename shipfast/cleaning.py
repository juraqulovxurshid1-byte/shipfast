"""T4: shipment cleaning."""
from __future__ import annotations

import json
import pathlib

import pandas as pd
import datetime as dt

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight  # noqa: F401

CLEAN_COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
                 "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]


def load_reference(data_dir) -> tuple[list[dict], dict]:
    """Given: returns (carriers, cities) from carriers.json and cities.json."""
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    """Given: every column as a string, empty cells as "" (not NaN)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")

def _build_carrier_set(carriers: list[dict]) -> set[str]:
    valid_codes: set[str] = set()
    for item in carriers:
        code = str(item.get("code", "")).strip().upper()
        if code:
            valid_codes.add(code)
    return valid_codes


def _build_city_lookup(cities: dict) -> dict[str, str]:
    alias_to_canonical: dict[str, str] = {}
    for canonical, aliases in cities.items():
        canon_clean = str(canonical).strip()
        if not canon_clean:
            continue
        alias_to_canonical[canon_clean.casefold()] = canon_clean
        for alias in aliases or []:
            alias_clean = str(alias).strip().casefold()
            if alias_clean:
                alias_to_canonical[alias_clean] = canon_clean
    return alias_to_canonical

def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    valid_carriers = _build_carrier_set(carriers)
    city_lookup = _build_city_lookup(cities)

    rejects_rows: list[dict] = []
    latest_by_id: dict[str, tuple[int, dict, dt.datetime]] = {}

    for row_idx, record in enumerate(raw.to_dict(orient="records")):
        ship_id = str(record.get("shipment_id", "")).strip()
        if not ship_id:
            rejects_rows.append({"row": row_idx, "shipment_id": "", "reason": "MISSING_ID"})
            continue

        try:
            upd_dt = parse_datetime(record.get("updated_at", ""))
            sort_key = upd_dt if upd_dt is not None else dt.datetime.min
        except ValueError:
            sort_key = dt.datetime.min

        existing = latest_by_id.get(ship_id)
        if existing is None or sort_key >= existing[2]:
            latest_by_id[ship_id] = (row_idx, record, sort_key)

    valid_statuses = {"created", "in_transit", "delivered", "cancelled", "lost"}
    clean_rows: list[dict] = []

    for ship_id, (row_idx, record, _) in latest_by_id.items():
        # 1. BAD_DATE: created_at, promised_date, updated_at
        try:
            created_at = parse_datetime(record.get("created_at", ""))
            promised_date = parse_date(record.get("promised_date", ""))
            updated_at = parse_datetime(record.get("updated_at", ""))
            if created_at is None or promised_date is None or updated_at is None:
                raise ValueError("Missing required date/datetime")
        except ValueError:
            rejects_rows.append({"row": row_idx, "shipment_id": ship_id, "reason": "BAD_DATE"})
            continue

        # 2. BAD_WEIGHT
        try:
            weight_val = parse_weight(record.get("weight_kg", ""))
            if weight_val is None or weight_val <= 0:
                raise ValueError("Invalid weight")
        except ValueError:
            rejects_rows.append({"row": row_idx, "shipment_id": ship_id, "reason": "BAD_WEIGHT"})
            continue

        # 3. BAD_COST
        try:
            cost_val = parse_amount(record.get("cost", ""))
            currency_val = str(record.get("currency", "")).strip().upper()
            if cost_val is None or cost_val < 0 or not currency_val:
                raise ValueError("Invalid cost or currency")
        except ValueError:
            rejects_rows.append({"row": row_idx, "shipment_id": ship_id, "reason": "BAD_COST"})
            continue

        # 4. UNKNOWN_CARRIER
        carrier_code = str(record.get("carrier_code", "")).strip().upper()
        if not carrier_code or carrier_code not in valid_carriers:
            rejects_rows.append({"row": row_idx, "shipment_id": ship_id, "reason": "UNKNOWN_CARRIER"})
            continue

        # 5. UNKNOWN_CITY
        origin_key = str(record.get("origin_city", "")).strip().casefold()
        dest_key = str(record.get("dest_city", "")).strip().casefold()
        origin_city = city_lookup.get(origin_key)
        dest_city = city_lookup.get(dest_key)
        if not origin_city or not dest_city:
            rejects_rows.append({"row": row_idx, "shipment_id": ship_id, "reason": "UNKNOWN_CITY"})
            continue

        # 6. BAD_STATUS
        raw_status = str(record.get("status", "")).strip().lower().replace("-", "_").replace(" ", "_")
        if raw_status == "canceled":
            raw_status = "cancelled"
        if raw_status not in valid_statuses:
            rejects_rows.append({"row": row_idx, "shipment_id": ship_id, "reason": "BAD_STATUS"})
            continue

        phone_val = normalize_phone(record.get("customer_phone", ""))
        clean_rows.append({
            "shipment_id": ship_id,
            "customer_phone": phone_val,
            "carrier_code": carrier_code,
            "origin_city": origin_city,
            "dest_city": dest_city,
            "created_at": created_at,
            "promised_date": promised_date,
            "weight_kg": weight_val,
            "cost": cost_val,
            "currency": currency_val,
            "status": raw_status,
            "updated_at": updated_at,
        })

    clean_df = pd.DataFrame(clean_rows, columns=CLEAN_COLUMNS)
    if not clean_df.empty:
        clean_df = clean_df.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)

    rejects_df = pd.DataFrame(rejects_rows, columns=["row", "shipment_id", "reason"])
    if not rejects_df.empty:
        rejects_df = rejects_df.sort_values("row", kind="mergesort").reset_index(drop=True)

    return clean_df, rejects_df