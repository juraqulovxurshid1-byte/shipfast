"""T7: client for the ShipFast partner API (mock_api/server.py)."""
from __future__ import annotations

import datetime as dt
import time

import requests  # noqa: F401


class ApiError(Exception):
    """Raised for API failures. `status` is the HTTP status code, or None for a timeout/connection error."""

    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self.rates_cache = {}

    def get_json(self, path, params=None):
        headers = {
            "X-API-Key": self.api_key
        }

        retry_statuses = (429, 500, 502, 503, 504)

        last_status = None
        for attempt in range(self.max_retries + 1):
            try:
                response = requests.get(
                    self.base_url + path,
                    headers=headers,
                    params=params,
                    timeout=self.timeout
                )
                last_status = response.status_code
                code = response.status_code

                if code == 200:
                    return response.json()

                if code not in retry_statuses:
                    raise ApiError(code)

                if attempt < self.max_retries:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        wait = float(retry_after)
                    else:
                        wait = self.backoff * (2 ** attempt)
                    self.sleep(wait)
            except (
                requests.exceptions.Timeout,
                requests.exceptions.ConnectionError
            ):
                last_status = None
                if attempt < self.max_retries:
                    wait = self.backoff * (2 ** attempt)
                    self.sleep(wait)

        raise ApiError(last_status, "Maximum retries exceeded")

    def get_rates(self, day: dt.date) -> dict:
        # Check whether we already have rates for this date
        if day in self.rates_cache:
            return self.rates_cache[day]

        # Try the requested date and the previous 7 days
        for days_back in range(8):
            current_day = day - dt.timedelta(days=days_back)

            try:
                data = self.get_json(
                    "/rates",
                    params={"date": current_day.isoformat()}
                )

                rates = data["rates"]

                # Cache using the original requested date
                self.rates_cache[day] = rates

                return rates

            except ApiError as error:
                if error.status == 404:
                    continue

                raise

        # No rates found within 7 days
        raise ApiError(404, "No rates available within 7 days")

    def get_rate(self, day: dt.date, currency: str) -> float:
        if currency.upper() == "USD":
            return 1.0

        rates = self.get_rates(day)

        return float(rates[currency.upper()])

    def get_all_customers(self) -> list:
        customers = []
        page = 1

        while page is not None:
            data = self.get_json(
                "/customers",
                params={"page": page}
            )

            customers.extend(data["items"])

            page = data["next_page"]

        return customers
