"""Fetch publisher-provided timed captions; never transcribe or fetch audio."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import requests

from core.models import EpisodeMetadata, PodcastConfig
from core.storage import StorageManager


def rss_subtitle_url(entry, feed_url: str) -> str | None:
    sources = [entry.get('podcast_transcript'), *entry.get('links', [])]
    for source in sources:
        if not isinstance(source, dict):
            continue
        link = source.get('url') or source.get('href')
        if not link:
            continue
        url = urljoin(feed_url, link)
        mime = source.get('type', '').split(';')[0].lower()
        if urlsplit(url).scheme in ('http', 'https') and (
            mime in ('text/vtt', 'application/srt', 'application/x-subrip')
            or urlsplit(url).path.lower().endswith(('.vtt', '.srt'))
            or (source is sources[0] and mime == 'application/json')
        ):
            return url
    return None


def timestamp(ms: int) -> str:
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02},{millis:03}'


def parse_clock(clock: str) -> int:
    parts = clock.replace(',', '.').split(':')
    seconds = float(parts[-1]) + 60 * int(parts[-2])
    if len(parts) == 3:
        seconds += 3600 * int(parts[0])
    return round(1000 * seconds)


def as_srt(raw: bytes) -> str:
    text = raw.decode('utf-8-sig').strip().replace('\r\n', '\n').replace('\r', '\n')
    cues = []
    if text.startswith('{'):
        try:
            document = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError('Invalid transcript JSON') from error
        for cue in document.get('transcript', document.get('segments', [])) or []:
            if not isinstance(cue, dict):
                continue
            start = cue.get('start', cue.get('startTime'))
            end = cue.get('end', cue.get('endTime'))
            if isinstance(start, (int, float)) and isinstance(end, (int, float)) and isinstance(cue.get('text'), str):
                cues.append((round(start * 1000), round(end * 1000), cue['text'].strip()))
    else:
        clock = r'((?:\d+:)?\d{2}:\d{2}[.,]\d{3})'
        timing = re.compile(clock + r'\s+-->\s+' + clock + r'(?:\s+.*)?')
        for block in re.split(r'\n[ \t]*\n', text):
            lines = block.splitlines()
            for i, line in enumerate(lines[:2]):
                match = timing.fullmatch(line.strip())
                if match:
                    cues.append((parse_clock(match[1]), parse_clock(match[2]), '\n'.join(lines[i+1:]).strip()))
                    break
    result = []
    for start, end, caption in cues:
        if end > start >= 0 and caption:
            result.append(f'{len(result)+1}\n{timestamp(start)} --> {timestamp(end)}\n{caption}\n')
    return '\n'.join(result)


def fetch_subtitles(podcast: PodcastConfig, episode: EpisodeMetadata) -> str:
    directory = StorageManager.get_episode_dir(podcast.id, episode.id)
    dest = directory / 'media.srt'
    tmp = None
    try:
        if dest.is_file() and dest.stat().st_size:
            return 'Subtitles already saved.'
        urls = [episode.subtitle_url] if episode.subtitle_url else []
        if urlsplit(podcast.rss_url).hostname in ('radiofrance-podcast.net', 'www.radiofrance.fr', 'podcast.radiofrance.fr'):
            try:
                guid = UUID(episode.id)
            except ValueError:
                pass
            else:
                urls.append(f'https://www.radiofrance.fr/transistor/aod/{guid}/transcript')
        for url in dict.fromkeys(urls):
            with requests.get(url, stream=True, timeout=(5, 15)) as response:
                if response.status_code in (204, 404, 410):
                    continue
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw) > 8 * 1024 * 1024:
                        raise ValueError('Caption file too large')
            srt = as_srt(bytes(raw))
            if not srt:
                continue
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as output:
                tmp = Path(output.name)
                output.write(srt)
            tmp.replace(dest)
            return 'Saved media.srt.'
        return 'No timed subtitles available.'
    except (OSError, ValueError, TypeError, OverflowError, requests.RequestException):
        return 'Could not fetch subtitles. Try again later.'
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
