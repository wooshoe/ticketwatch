"""Bounded, polite HTTP fetching with retries, backoff and redirect domain checks."""
from __future__ import annotations

import logging
import re
import time
from typing import Callable, Optional
from urllib.parse import urljoin, urlparse

import requests

log = logging.getLogger("ticketwatch.http")


class FetchError(RuntimeError):
    """A source could not be read. Never interpreted as a sale, removal or price change."""


_SECRET_PARAMS = re.compile(r"(apikey|api_key|token|key)=([^&\s]+)", re.I)


def redact(text: str) -> str:
    return _SECRET_PARAMS.sub(r"\1=***", str(text))


class HttpClient:
    def __init__(self, settings: dict, session: Optional[requests.Session] = None,
                 sleep: Callable[[float], None] = time.sleep):
        http = settings.get("http", {})
        self.timeout = http.get("timeout_seconds", 20)
        self.max_retries = http.get("max_retries", 3)
        self.backoff = http.get("backoff_base_seconds", 2)
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", settings.get("user_agent", "TicketWatch/1.0"))
        self.sleep = sleep

    def get(self, url: str, params: Optional[dict] = None,
            allowed_hosts: Optional[list] = None, max_redirects: int = 5) -> requests.Response:
        """GET with retries on network errors, 429 and 5xx. Redirects are followed manually
        and every hop must stay on an allowed host."""
        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._get_following(url, params, allowed_hosts, max_redirects)
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise FetchError(f"HTTP {resp.status_code} from {redact(resp.url)}")
                if resp.status_code >= 400:
                    # 4xx other than 429 are not retried (blocked, missing, bad key).
                    raise FetchError(f"HTTP {resp.status_code} from {redact(resp.url)}")
                return resp
            except FetchError as e:
                last_err = e
                if "HTTP 4" in str(e) and "429" not in str(e):
                    break
            except requests.RequestException as e:
                last_err = FetchError(f"{type(e).__name__} fetching {redact(url)}")
            if attempt < self.max_retries:
                delay = self.backoff * (2 ** attempt)
                log.warning("retrying %s in %ss (%s)", redact(url), delay, redact(last_err))
                self.sleep(delay)
        raise last_err if isinstance(last_err, FetchError) else FetchError(redact(str(last_err)))

    def _get_following(self, url, params, allowed_hosts, max_redirects):
        current, cur_params = url, params
        for _ in range(max_redirects + 1):
            self._check_host(current, allowed_hosts)
            resp = self.session.get(current, params=cur_params, timeout=self.timeout,
                                    allow_redirects=False)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                current = urljoin(current, resp.headers["Location"])
                cur_params = None
                continue
            return resp
        raise FetchError(f"too many redirects from {redact(url)}")

    @staticmethod
    def _check_host(url: str, allowed_hosts: Optional[list]):
        parsed = urlparse(url)
        if parsed.scheme != "https":
            raise FetchError(f"refusing non-https URL {redact(url)}")
        if allowed_hosts is None:
            return
        host = (parsed.hostname or "").lower()
        if not any(host == d or host.endswith("." + d) for d in allowed_hosts):
            raise FetchError(f"unapproved destination {host}; review before fetching")
