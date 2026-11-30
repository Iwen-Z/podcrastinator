"""Resolve a user-selected Radio France show, not a mirrored catalogue."""

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import requests
from bs4 import BeautifulSoup
from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from core.models import PodcastConfig
from core.storage import ChannelIdConflict, StorageManager

ROOT = 'https://www.radiofrance.fr'
PATH = '/networks/radio-france'
FEED_HOSTS = {'radiofrance-podcast.net', 'podcast.radiofrance.fr', 'www.radiofrance.fr'}
STATIONS = {'franceculture': 'France Culture', 'franceinter': 'France Inter', 'francemusique': 'France Musique',
            'franceinfo': 'franceinfo', 'francebleu': 'ici', 'fip': 'FIP', 'mouv': 'Mouv’', 'radiofrance': 'Radio France'}
router = APIRouter(prefix=PATH)
views = Jinja2Templates(directory='templates')


@dataclass(frozen=True)
class Show:
    title: str
    station: str
    page: str
    feed: str
    description: str


def feed_key(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        if parsed.scheme in ('http', 'https') and parsed.netloc.lower() in FEED_HOSTS:
            return parsed.netloc.lower() + parsed.path.rstrip('/') + ('?' + parsed.query if parsed.query else '')
    except ValueError:
        pass
    return ''


def show_page(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        if (parsed.scheme == 'https' and parsed.netloc.lower() in ('radiofrance.fr', 'www.radiofrance.fr')
                and re.fullmatch(r'/[a-z0-9-]+/podcasts/[a-z0-9-]+/?', parsed.path)):
            return ROOT + parsed.path.rstrip('/')
    except ValueError:
        pass
    raise ValueError('Paste a Radio France show page, not an episode, station, or RSS link.')


def lookup(url: str) -> Show:
    page = show_page(url)
    for _ in range(4):
        with requests.get(page, timeout=(4, 10), allow_redirects=False, stream=True) as response:
            if response.is_redirect:
                page = show_page(urljoin(page, response.headers['Location']))
                continue
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content) > 5_000_000:
                    raise ValueError('This show page is too large to preview.')
        soup = BeautifulSoup(bytes(content), 'html.parser')
        title = soup.select_one('h1')
        rss = soup.select_one('link[rel~="alternate"][type="application/rss+xml"][href]')
        feed = urljoin(page, str(rss.get('href', ''))) if rss else ''
        if not title or not title.get_text(strip=True) or not feed_key(feed):
            raise ValueError('No official podcast RSS feed was found on this page.')
        station = urlsplit(page).path.split('/')[1]
        desc = soup.select_one('meta[property="og:description"]')
        return Show(title.get_text(' ', strip=True), STATIONS.get(station, station), page, feed,
                    str(desc.get('content', '')) if desc else '')
    raise ValueError('The show page redirected too many times.')


def group_page(request: Request, *, url: str = '', show: Show | None = None, error: str = '', status: int = 200):
    members = [p for p in StorageManager.load_all_podcasts() if feed_key(p.rss_url)]
    match = next((p for p in members if show and feed_key(p.rss_url) == feed_key(show.feed)), None)
    return views.TemplateResponse(request, 'radio_france.html', {
        'members': members, 'show': show, 'existing': match, 'url': url, 'error': error,
    }, status_code=status)


@router.get('')
async def network(request: Request):
    return group_page(request)


@router.post('/preview')
@router.post('/add')
async def import_show(request: Request, url: str = Form(...), expected_feed: str = Form('')):
    try:
        show = await asyncio.to_thread(lookup, url)
    except requests.RequestException:
        return group_page(request, url=url, error='Could not load this show. Check the link and try again.', status=502)
    except ValueError as error:
        return group_page(request, url=url, error=str(error), status=422)

    if request.url.path == PATH + '/preview':
        return group_page(request, url=show.page, show=show)
    # Resolve the page again; never subscribe to a feed supplied only by the browser.
    if expected_feed != show.feed:
        return group_page(request, url=show.page, show=show, error='Review the current feed before adding it.', status=409)
    channels = StorageManager.load_all_podcasts()
    existing = next((p for p in channels if feed_key(p.rss_url) == feed_key(show.feed)), None)
    if existing:
        return RedirectResponse('/podcast/' + existing.id, status_code=303)
    slug = urlsplit(show.page).path.rsplit('/', 1)[1].replace('-', '_')[:75]
    channel_id = slug or f'rf_{uuid4().hex}'
    while True:
        try:
            StorageManager.save_podcast(PodcastConfig(
                id=channel_id, title=show.title, rss_url=show.feed, desc=show.description,
            ), create_only=True)
            break
        except ChannelIdConflict:
            channel_id = f'rf_{uuid4().hex}'
    return RedirectResponse('/podcast/' + channel_id, status_code=303)
