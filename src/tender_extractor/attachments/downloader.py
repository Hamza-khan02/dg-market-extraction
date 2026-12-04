"""Attachment download with cache, retries and safety limits.

* only ``http``/``https`` URLs
* size cap (streamed, so an oversized file is abandoned early)
* retries with back-off for network errors and 5xx/429; 4xx fails at once
* files are cached on disk by URL hash, so a rerun downloads nothing
* a short pause between requests to the same host
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..settings import Settings

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


@dataclass
class FetchResult:
    url: str
    path: Path | None = None
    status: str = "failed"        # ok | failed | skipped
    detail: str = ""
    from_cache: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "ok" and self.path is not None


class Fetcher:
    def __init__(self, settings: Settings | None = None, client: httpx.Client | None = None):
        self.settings = settings or Settings()
        self.folder = self.settings.download_dir
        self._client = client
        self._last_hit: dict[str, float] = {}
        self._failed: dict[str, str] = {}
        self._lock = threading.Lock()

    # -- helpers ---------------------------------------------------------------
    def cache_path(self, url: str) -> Path:
        name = urlsplit(url).path.rsplit("/", 1)[-1]
        ext = re.search(r"\.([A-Za-z0-9]{2,5})$", name)
        suffix = "." + ext.group(1).lower() if ext else ".bin"
        return self.folder / (hashlib.sha1(url.encode("utf-8")).hexdigest() + suffix)

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(follow_redirects=True, timeout=self.settings.download_timeout,
                                        headers={"User-Agent": USER_AGENT})
        return self._client

    def _pause(self, host: str) -> None:
        with self._lock:
            wait = self.settings.request_pause - (time.monotonic() - self._last_hit.get(host, 0.0))
            if wait > 0:
                time.sleep(wait)
            self._last_hit[host] = time.monotonic()

    # -- public ----------------------------------------------------------------
    def fetch(self, url: str) -> FetchResult:
        if not url or urlsplit(url).scheme not in ("http", "https"):
            return FetchResult(url, status="failed", detail="unsupported or missing URL")
        target = self.cache_path(url)
        if target.is_file() and target.stat().st_size > 0:
            return FetchResult(url, target, "ok", "cached", from_cache=True)
        if url in self._failed:
            return FetchResult(url, status="failed", detail=self._failed[url])
        if self.settings.offline:
            return FetchResult(url, status="skipped", detail="offline mode and file not in cache")

        detail = "not attempted"
        for attempt in range(1, self.settings.download_retries + 1):
            self._pause(urlsplit(url).netloc)
            try:
                with self.client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        body = response.read()[:300].decode("utf-8", "replace")
                        code = re.search(r"<Code>([^<]+)</Code>", body)
                        detail = f"HTTP {response.status_code}" + (f" ({code.group(1)})" if code else "")
                        if response.status_code < 500 and response.status_code != 429:
                            break                      # permanent: do not retry
                        raise httpx.TransportError(detail)
                    self.folder.mkdir(parents=True, exist_ok=True)
                    partial = target.with_suffix(target.suffix + ".part")
                    size = 0
                    with open(partial, "wb") as fh:
                        for chunk in response.iter_bytes(65536):
                            size += len(chunk)
                            if size > self.settings.download_max_bytes:
                                raise ValueError(f"file larger than {self.settings.download_max_bytes} bytes")
                            fh.write(chunk)
                    if size == 0:
                        raise httpx.TransportError("empty response")
                    partial.replace(target)
                    return FetchResult(url, target, "ok", f"{size} bytes")
            except ValueError as exc:                  # size cap: permanent
                detail = str(exc)
                break
            except (httpx.HTTPError, OSError) as exc:
                detail = detail if detail.startswith("HTTP") else f"{type(exc).__name__}: {exc}"
                time.sleep(min(2 ** attempt, 8))
        for leftover in self.folder.glob(target.name + ".part") if self.folder.is_dir() else []:
            leftover.unlink(missing_ok=True)
        self._failed[url] = detail
        return FetchResult(url, status="failed", detail=detail)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
