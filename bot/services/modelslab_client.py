from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import requests


class ModelsLabError(Exception):
    pass


@dataclass
class ModelsLabResult:
    status: str
    payload: dict[str, Any]


class ModelsLabClient:
    BASE_URL = "https://modelslab.com/api/v6"

    def __init__(
        self,
        api_key: str,
        request_timeout_seconds: int,
        fetch_poll_interval_seconds: int,
        fetch_poll_attempts: int,
    ):
        self.api_key = api_key
        self.timeout = request_timeout_seconds
        self.fetch_poll_interval_seconds = fetch_poll_interval_seconds
        self.fetch_poll_attempts = fetch_poll_attempts

    def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.BASE_URL}{endpoint}"
        body = {"key": self.api_key, **payload}
        response = requests.post(url, json=body, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data
        raise ModelsLabError("Invalid response from ModelsLab.")

    def call_tool(self, endpoint: str, payload: dict[str, Any], fetch_kind: str) -> ModelsLabResult:
        data = self._post(endpoint, payload)
        status = (data.get("status") or "").lower()

        if status == "success":
            return ModelsLabResult(status="success", payload=data)
        if status == "error":
            msg = data.get("message") or data.get("messege") or "Unknown ModelsLab error"
            raise ModelsLabError(str(msg))
        if status == "processing":
            request_id = data.get("id")
            if not request_id:
                raise ModelsLabError("Processing response missing request id.")
            fetched = self._poll_fetch(fetch_kind=fetch_kind, request_id=str(request_id))
            return ModelsLabResult(status="success", payload=fetched)

        # Some endpoints may return success payload without status.
        if "output" in data:
            return ModelsLabResult(status="success", payload=data)

        raise ModelsLabError(data.get("message") or "Unexpected ModelsLab response.")

    def _poll_fetch(self, fetch_kind: str, request_id: str) -> dict[str, Any]:
        fetch_endpoint = f"/{fetch_kind}/fetch/{request_id}"
        for _ in range(self.fetch_poll_attempts):
            data = self._post(fetch_endpoint, {})
            status = (data.get("status") or "").lower()
            if status == "success":
                return data
            if status == "error":
                msg = data.get("message") or data.get("messege") or "Fetch failed"
                raise ModelsLabError(str(msg))
            time.sleep(self.fetch_poll_interval_seconds)

        raise ModelsLabError("Timed out waiting for ModelsLab result.")
