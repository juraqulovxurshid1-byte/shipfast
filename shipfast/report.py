"""T8: carrier report."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pandas as pd

REPORT_COLUMNS = [
    "carrier_code",
    "carrier_name",
    "shipments",
    "delivered",
    "on_time_rate",
    "avg_transit_hours",
    "revenue_usd",
]


def _is_missing(value: Any) -> bool:
    """Return True if value is None or a pandas/float NaN/NaT."""
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _to_date(value: Any) -> dt.date:
    """Extract a date object from a datetime, Timestamp, or date."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, dt.date):
        return value
    raise ValueError(f"Cannot extract date from {value!r}")


def _normalize_carriers(carriers: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Return sorted (carrier_code, carrier_name) pairs from carrier dicts."""
    items = carriers.get("carriers", carriers) if isinstance(carriers, dict) else carriers
    normalized: list[tuple[str, str]] = []
    for entry in items:
        code = str(entry.get("code", "")).strip().upper()
        name = str(entry.get("name", "")).strip()
        if code:
            normalized.append((code, name))
    normalized.sort(key=lambda pair: pair[0])
    return normalized


def _build_metrics_lookup(metrics: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """Map shipment_id -> delivery metric fields for fast lookup."""
    if metrics is None or metrics.empty:
        return {}
    lookup: dict[str, dict[str, Any]] = {}
    for row in metrics.to_dict(orient="records"):
        sid = str(row.get("shipment_id", "")).strip()
        if sid:
            lookup[sid] = {
                "delivered_at": row.get("delivered_at"),
                "transit_hours": row.get("transit_hours"),
                "on_time": row.get("on_time"),
            }
    return lookup


def _compute_revenue_usd(row: dict[str, Any], get_rate) -> float:
    """Compute shipment revenue in USD using get_rate(created_at.date(), currency)."""
    cost = row.get("cost")
    if _is_missing(cost):
        return 0.0
    currency = str(row.get("currency", "")).strip().upper()
    day = _to_date(row.get("created_at"))
    rate = float(get_rate(day, currency))
    return float(cost) / rate


def carrier_report(
    clean: pd.DataFrame,
    metrics: pd.DataFrame,
    carriers: list[dict],
    get_rate,
) -> pd.DataFrame:
    """T8. One row per carrier in carriers.json, sorted by carrier_code. get_rate(date, currency) -> float."""
    carrier_pairs = _normalize_carriers(carriers)
    metrics_by_sid = _build_metrics_lookup(metrics)

    grouped_rows: dict[str, list[dict[str, Any]]] = {code: [] for code, _ in carrier_pairs}

    if clean is not None and not clean.empty:
        for row in clean.to_dict(orient="records"):
            status = str(row.get("status", "")).strip().lower()
            if status == "cancelled":
                continue
            code = str(row.get("carrier_code", "")).strip().upper()
            if code in grouped_rows:
                grouped_rows[code].append(row)

    report_rows: list[dict[str, Any]] = []
    for code, name in carrier_pairs:
        shipments_for_carrier = grouped_rows[code]
        shipment_count = len(shipments_for_carrier)

        delivered_count = 0
        transit_values: list[float] = []
        on_time_known = 0
        on_time_hits = 0
        revenue_sum = 0.0

        for row in shipments_for_carrier:
            sid = str(row.get("shipment_id", "")).strip()
            m = metrics_by_sid.get(sid, {})

            delivered_at = m.get("delivered_at")
            if not _is_missing(delivered_at):
                delivered_count += 1

            transit = m.get("transit_hours")
            if not _is_missing(transit):
                transit_values.append(float(transit))

            on_time_val = m.get("on_time")
            if not _is_missing(on_time_val):
                on_time_known += 1
                if bool(on_time_val):
                    on_time_hits += 1

            revenue_sum += _compute_revenue_usd(row, get_rate)

        on_time_rate = round(on_time_hits / on_time_known, 4) if on_time_known > 0 else None
        avg_transit_hours = (
            round(sum(transit_values) / len(transit_values), 2) if transit_values else None
        )
        revenue_usd = round(revenue_sum, 2) if shipment_count > 0 else 0.0

        report_rows.append(
            {
                "carrier_code": code,
                "carrier_name": name,
                "shipments": shipment_count,
                "delivered": delivered_count,
                "on_time_rate": on_time_rate,
                "avg_transit_hours": avg_transit_hours,
                "revenue_usd": revenue_usd,
            }
        )

    return pd.DataFrame(report_rows, columns=REPORT_COLUMNS)