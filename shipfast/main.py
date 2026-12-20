"""T10: End-to-end ShipFast pipeline CLI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from shipfast.api import ApiClient
from shipfast.cleaning import clean_shipments
from shipfast.events import delivery_metrics, read_events
from shipfast.load import load_shipments
from shipfast.report import carrier_report

SHIPMENT_COLUMNS = [
    "shipment_id",
    "customer_phone",
    "carrier_code",
    "origin_city",
    "dest_city",
    "created_at",
    "promised_date",
    "weight_kg",
    "cost",
    "currency",
    "status",
    "updated_at",
]

REJECT_COLUMNS = ["row", "shipment_id", "reason"]

METRIC_COLUMNS = [
    "shipment_id",
    "created_at",
    "promised_date",
    "delivered_at",
    "transit_hours",
    "on_time",
]

REPORT_COLUMNS = [
    "carrier_code",
    "carrier_name",
    "shipments",
    "delivered",
    "on_time_rate",
    "avg_transit_hours",
    "revenue_usd",
]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ShipFast data pipeline.")
    parser.add_argument("--data", required=True, help="Path to input data directory")
    parser.add_argument("--out", required=True, help="Path to output directory")
    parser.add_argument("--api-url", required=True, help="Base URL for ShipFast API")
    parser.add_argument("--api-key", required=True, help="API key for ShipFast API")
    parser.add_argument("--dsn", default=None, help="Optional PostgreSQL DSN")
    return parser.parse_args(argv)


def _format_datetime_col(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce")
    return dt.dt.strftime("%Y-%m-%d %H:%M:%S").fillna("")


def _format_date_col(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce")
    return dt.dt.strftime("%Y-%m-%d").fillna("")


def _format_float_col(series: pd.Series, decimals: int) -> pd.Series:
    fmt = f"{{:.{decimals}f}}"

    def _fmt(val):
        if pd.isna(val) or val is None or val == "":
            return ""
        return fmt.format(float(val))

    return series.map(_fmt)


def _format_bool_col(series: pd.Series) -> pd.Series:
    def _fmt(val):
        if pd.isna(val) or val is None or val == "":
            return ""
        if isinstance(val, bool):
            return "true" if val else "false"
        text = str(val).strip().lower()
        if text in {"true", "1"}:
            return "true"
        if text in {"false", "0"}:
            return "false"
        return ""

    return series.map(_fmt)


def write_clean_shipments_csv(clean: pd.DataFrame, path: Path) -> None:
    df = clean.reindex(columns=SHIPMENT_COLUMNS).copy()
    for col in ["created_at", "updated_at"]:
        if col in df.columns:
            df[col] = _format_datetime_col(df[col])
    if "promised_date" in df.columns:
        df["promised_date"] = _format_date_col(df["promised_date"])
    if "weight_kg" in df.columns:
        df["weight_kg"] = _format_float_col(df["weight_kg"], 3)
    if "cost" in df.columns:
        df["cost"] = _format_float_col(df["cost"], 2)
    df = df.fillna("")
    df.to_csv(path, index=False)


def write_rejects_csv(rejects: pd.DataFrame, path: Path) -> None:
    df = rejects.reindex(columns=REJECT_COLUMNS).copy()
    df = df.fillna("")
    df.to_csv(path, index=False)


def write_delivery_metrics_csv(metrics: pd.DataFrame, path: Path) -> None:
    df = metrics.reindex(columns=METRIC_COLUMNS).copy()
    for col in ["created_at", "delivered_at"]:
        if col in df.columns:
            df[col] = _format_datetime_col(df[col])
    if "promised_date" in df.columns:
        df["promised_date"] = _format_date_col(df["promised_date"])
    if "transit_hours" in df.columns:
        df["transit_hours"] = _format_float_col(df["transit_hours"], 2)
    if "on_time" in df.columns:
        df["on_time"] = _format_bool_col(df["on_time"])
    df = df.fillna("")
    df.to_csv(path, index=False)


def write_carrier_report_csv(report: pd.DataFrame, path: Path) -> None:
    df = report.reindex(columns=REPORT_COLUMNS).copy()
    if "on_time_rate" in df.columns:
        df["on_time_rate"] = _format_float_col(df["on_time_rate"], 4)
    for col in ["avg_transit_hours", "revenue_usd"]:
        if col in df.columns:
            df[col] = _format_float_col(df[col], 2)
    df = df.fillna("")
    df.to_csv(path, index=False)


def run_pipeline(
    data_dir: str | Path,
    out_dir: str | Path,
    api_url: str,
    api_key: str,
    dsn: str | None = None,
) -> dict:
    data_path = Path(data_dir)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # 1. Read reference data and shipments, then clean (T4)
    carriers = json.loads((data_path / "carriers.json").read_text(encoding="utf-8"))
    cities = json.loads((data_path / "cities.json").read_text(encoding="utf-8"))
    raw_shipments = pd.read_csv(data_path / "shipments.csv", dtype=str, keep_default_na=False)
    rows_read = len(raw_shipments)

    clean, rejects = clean_shipments(raw_shipments, carriers, cities)

    # 2. Read events (T5) and compute delivery metrics (T6)
    events, event_stats = read_events(data_path / "events")
    metrics = delivery_metrics(clean, events)

    # 3 & 4. Fetch rates & customers via API (T7), then build carrier report (T8)
    client = ApiClient(base_url=api_url, api_key=api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)
    customers = client.get_all_customers()

    # 5. Optional PostgreSQL load (T9)
    if dsn:
        load_shipments(clean, dsn)

    # Write CSV outputs
    write_clean_shipments_csv(clean, out_path / "clean_shipments.csv")
    write_rejects_csv(rejects, out_path / "rejects.csv")
    write_delivery_metrics_csv(metrics, out_path / "delivery_metrics.csv")
    write_carrier_report_csv(report, out_path / "carrier_report.csv")

    # Build rejects_by_reason only for reasons that occur
    rejects_by_reason: dict[str, int] = {}
    if len(rejects) > 0 and "reason" in rejects.columns:
        counts = rejects["reason"].value_counts()
        for reason, count in counts.items():
            if int(count) > 0:
                rejects_by_reason[str(reason)] = int(count)

    summary = {
        "rows_read": int(rows_read),
        "clean": int(len(clean)),
        "rejected": int(len(rejects)),
        "rejects_by_reason": rejects_by_reason,
        "events": event_stats,
        "customers": int(len(customers)),
    }

    (out_path / "summary.json").write_text(
        json.dumps(summary, indent=2),
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    run_pipeline(
        data_dir=args.data,
        out_dir=args.out,
        api_url=args.api_url,
        api_key=args.api_key,
        dsn=args.dsn,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())