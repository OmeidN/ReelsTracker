"""Small HTTP helper: retries with backoff on 429/5xx and a polite delay between calls."""
from __future__ import annotations

import logging
import time

import httpx

# httpx logs every request URL at INFO, and Instagram/Meta put the access token in the query
# string. Keep those loggers quiet so tokens never reach the terminal or log files.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class ApiError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:500]}")
        self.status = status
        self.body = body


class Http:
    def __init__(self, transport: httpx.BaseTransport | None = None, min_interval: float = 0.1,
                 retries: int = 4, sleep=time.sleep):
        self.client = httpx.Client(transport=transport, timeout=30)
        self.min_interval = min_interval
        self.retries = retries
        self.sleep = sleep
        self._last = 0.0

    def request(self, method: str, url: str, **kw) -> dict:
        for attempt in range(self.retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            r = self.client.request(method, url, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < self.retries:
                    retry_after = r.headers.get("retry-after")
                    self.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt)
                    continue
            if r.status_code >= 400:
                raise ApiError(r.status_code, r.text, str(r.request.url))
            return r.json()
        raise AssertionError("unreachable")

    def get(self, url: str, **kw) -> dict:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> dict:
        return self.request("POST", url, **kw)
