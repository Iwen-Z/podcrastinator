"""Read-only RSS checks. Opening a channel never makes an upstream request."""

import asyncio
import logging
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

import feedparser
import requests

from core.storage import StorageManager
from services.fetcher import audio_entries

HOUR = 3600


@dataclass
class Snapshot:
    ids: set[str] | None = None
    etag: str | None = None
    modified: str | None = None
    next_check: float = 0
    failures: int = 0


def retry_delay(value: str) -> float:
    try:
        if value.isdecimal():
            return float(value)
        return parsedate_to_datetime(value).timestamp() - time.time()
    except (TypeError, ValueError, OverflowError):
        return 0


def check(url: str, previous: Snapshot) -> Snapshot:
    headers = {"User-Agent": "Podcrastinator/1.0 (RSS reader)"}
    if previous.etag:
        headers["If-None-Match"] = previous.etag
    if previous.modified:
        headers["If-Modified-Since"] = previous.modified
    delay = HOUR
    try:
        response = requests.get(url, headers=headers, timeout=(5, 20))
        if response.status_code in (429, 503):
            delay = max(delay, retry_delay(response.headers.get("Retry-After", "")))
        response.raise_for_status()
        if response.status_code == 304:
            ids = previous.ids
            etag = response.headers.get("ETag", previous.etag)
            modified = response.headers.get("Last-Modified", previous.modified)
        else:
            feed = feedparser.parse(response.content)
            if not feed.version:
                raise ValueError("Not a feed")
            ids = {episode_id for episode_id, _, _ in audio_entries(feed)}
            etag = response.headers.get("ETag")
            modified = response.headers.get("Last-Modified")
        return Snapshot(ids, etag, modified, time.monotonic() + delay)
    except Exception as error:
        # Keep conditional headers and previous results; do not log private feed URLs.
        failures = min(previous.failures + 1, 5)
        delay = max(delay, min(24, 2 ** failures) * HOUR)
        logging.warning("RSS check deferred: %s", type(error).__name__)
        return Snapshot(previous.ids, previous.etag, previous.modified, time.monotonic() + delay, failures)


async def watch(snapshots: dict[str, Snapshot]) -> None:
    while True:
        urls = {p.rss_url for p in StorageManager.load_all_podcasts()}
        for removed in snapshots.keys() - urls:
            del snapshots[removed]
        for url in urls:
            previous = snapshots.get(url, Snapshot())
            if time.monotonic() >= previous.next_check:
                snapshots[url] = await asyncio.to_thread(check, url, previous)
        await asyncio.sleep(60)
