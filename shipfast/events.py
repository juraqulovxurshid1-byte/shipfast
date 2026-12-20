"""T5–T6: tracking events and delivery metrics."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pandas as pd

from .parsing import parse_datetime

VALID_TYPES = {
    "picked_up",
    "in_transit",
    "out_for_delivery",
    "failed_attempt",
    "delivered",
}
REQUIRED_FIELDS = ("event_id", "shipment_id", "type", "ts")
EVENT_COLS = ["event_id", "shipment_id", "type", "ts"]
METRIC_COLS = ["shipment_id", "delivered_at", "transit_hours", "on_time"]


def _as_naive_dt(val) -> dt.datetime | None:
    if val is None or pd.isna(val):
        return None
    if isinstance(val, pd.Timestamp):
        return val.to_pydatetime().replace(tzinfo=None)
    if isinstance(val, dt.datetime):
        return val.replace(tzinfo=None)
    parsed = pd.to_datetime(val, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.to_pydatetime().replace(tzinfo=None)


def _as_date(val) -> dt.date | None:
    if val is None or pd.isna(val):
        return None
    if isinstance(val, dt.date) and not isinstance(val, dt.datetime):
        return val
    parsed = pd.to_datetime(val, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    """T5. Read every *.jsonl file in folder -> (events DataFrame, stats dict)."""
    folder_path = Path(folder)
    files = sorted(folder_path.glob("*.jsonl"), key=lambda p: p.name)

    seen_ids: set[str] = set()
    rows: list[dict] = []
    lines_count = 0
    bad_lines = 0
    duplicates = 0

    for path in files:
        with path.open("r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue

                lines_count += 1

                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue

                if not isinstance(obj, dict):
                    bad_lines += 1
                    continue

                missing_or_empty = False
                for field in REQUIRED_FIELDS:
                    v = obj.get(field)
                    if v is None or str(v).strip() == "":
                        missing_or_empty = True
                        break
                if missing_or_empty:
                    bad_lines += 1
                    continue

                event_type = str(obj["type"]).strip()
                if event_type not in VALID_TYPES:
                    bad_lines += 1
                    continue

                try:
                    ts = parse_datetime(str(obj["ts"]).strip())
                except ValueError:
                    bad_lines += 1
                    continue

                if ts is None:
                    bad_lines += 1
                    continue

                event_id = str(obj["event_id"]).strip()
                if event_id in seen_ids:
                    duplicates += 1
                    continue

                seen_ids.add(event_id)
                rows.append(
                    {
                        "event_id": event_id,
                        "shipment_id": str(obj["shipment_id"]).strip(),
                        "type": event_type,
                        "ts": ts,
                    }
                )

    events = pd.DataFrame(rows, columns=EVENT_COLS)
    if not events.empty:
        events = events.sort_values(["ts", "event_id"], kind="mergesort").reset_index(drop=True)

    stats = {
        "files": len(files),
        "lines": lines_count,
        "bad_lines": bad_lines,
        "duplicates": duplicates,
        "events": len(rows),
    }
    return events, stats


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """T6. One row per clean shipment: shipment_id, delivered_at, transit_hours, on_time."""
    delivered_map: dict[str, list[dt.datetime]] = {}
    if events is not None and not events.empty:
        for row in events.itertuples(index=False):
            if row.type == "delivered":
                ts = _as_naive_dt(row.ts)
                if ts is not None:
                    delivered_map.setdefault(str(row.shipment_id), []).append(ts)
        for ts_list in delivered_map.values():
            ts_list.sort()

    out_rows: list[dict] = []
    if clean is not None and not clean.empty:
        for row in clean.itertuples(index=False):
            sid = str(row.shipment_id)
            status = str(getattr(row, "status", "")).strip().lower()
            created_at = _as_naive_dt(getattr(row, "created_at", None))
            promised_date = _as_date(getattr(row, "promised_date", None))

            delivered_at = None
            if status != "cancelled" and created_at is not None:
                for ts in delivered_map.get(sid, []):
                    if ts >= created_at:
                        delivered_at = ts
                        break

            transit_hours = None
            on_time = None
            if delivered_at is not None and created_at is not None:
                transit_hours = round((delivered_at - created_at).total_seconds() / 3600, 2)
                if promised_date is not None:
                    on_time = delivered_at.date() <= promised_date

            out_rows.append(
                {
                    "shipment_id": sid,
                    "delivered_at": delivered_at,
                    "transit_hours": transit_hours,
                    "on_time": on_time,
                }
            )

    metrics = pd.DataFrame(out_rows, columns=METRIC_COLS)
    if not metrics.empty:
        metrics = metrics.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)
    return metrics