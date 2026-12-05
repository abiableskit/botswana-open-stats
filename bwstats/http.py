"""Polite HTTP client: one session, fixed user agent, robots.txt check, rate limit, retries."""

from __future__ import annotations

import time
import urllib.robotparser
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "bwstats/0.1 (open-data research; contact: set BWSTATS_CONTACT)"


class PoliteClient:
    def __init__(self, base_url: str, delay: float = 1.5, timeout: float = 60, contact: str | None = None):
        self.base_url = base_url.rstrip("/") + "/"
        self.delay = delay
        self.timeout = timeout
        self._last = 0.0
        self.session = requests.Session()
        ua = USER_AGENT if not contact else USER_AGENT.replace("set BWSTATS_CONTACT", contact)
        self.session.headers["User-Agent"] = ua
        retry = Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.robots = urllib.robotparser.RobotFileParser()
        try:
            r = self.session.get(urljoin(self.base_url, "robots.txt"), timeout=timeout)
            self.robots.parse(r.text.splitlines() if r.ok else [])
        except requests.RequestException:
            self.robots.parse([])  # unreachable robots.txt -> treat as allow-all

    def allowed(self, url: str) -> bool:
        return self.robots.can_fetch(self.session.headers["User-Agent"], url)

    def same_site(self, url: str) -> bool:
        return urlparse(url).netloc == urlparse(self.base_url).netloc

    def get(self, url: str, **kw) -> requests.Response:
        if not self.allowed(url):
            raise PermissionError(f"robots.txt disallows {url}")
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.session.get(url, timeout=self.timeout, **kw)
        finally:
            self._last = time.monotonic()
        try:
            r.raise_for_status()
        except requests.HTTPError:
            r.close()  # with stream=True the connection would otherwise stay checked out
            raise
        return r
