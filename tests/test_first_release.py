import asyncio
from pathlib import Path
from shutil import copytree
from threading import Event
from unittest.mock import AsyncMock

import pytest
import requests
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from core.storage import CONFIG_FILE, StorageManager
from services.fetcher import PodcastFetcherService

ROOT = Path(__file__).resolve().parents[1]
FEED_URL = 'https://example.invalid/feed'


@pytest.fixture
def console(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PYTHON_DOTENV_DISABLED', '1')
    monkeypatch.setenv('PODCAST_RSS_URL', '')
    copytree(ROOT / 'templates', 'templates')
    import app

    monkeypatch.setattr(app, 'watch', AsyncMock())
    with TestClient(app.app) as client:
        yield client


def channel(client, key, path='/new'):
    return client.post(path, data={'id': key, 'title': key, 'rss_url': FEED_URL}, follow_redirects=False)


def test_conflicting_channel_directories_leave_original_data(console):
    assert channel(console, '新闻').status_code == 303
    assert channel(console, 'local').status_code == 303
    original = CONFIG_FILE.read_bytes()
    markers = []
    for key in ('新闻', 'local'):
        directory = StorageManager.get_episode_dir(key, 'one')
        directory.mkdir(parents=True)
        marker = directory / 'media.mp3'
        marker.write_text(key)
        markers.append(marker)
    for path, target in [('/new', '科技'), ('/podcast/local/edit', '新闻'), ('/podcast/local/edit', '科技')]:
        response = channel(console, target, path)
        assert response.status_code == 409
        assert BeautifulSoup(response.text, 'html.parser').select_one('#id-error')
        assert CONFIG_FILE.read_bytes() == original
        assert [m.read_text() for m in markers] == ['新闻', 'local']


def feed_response(content, status=200):
    response = requests.Response()
    response.url = FEED_URL
    response.status_code = status
    response._content = content
    response._content_consumed = True
    return response


def element(document, selector):
    result = document.select_one(selector)
    assert result is not None, f'Missing {selector}'
    return result


def fragment(client):
    response = client.post('/api/podcast/demo/sync')
    assert response.status_code == 200
    return BeautifulSoup(response.text, 'html.parser')


@pytest.mark.parametrize('tag', ['guid', 'link'])
def test_url_identifier_actions_and_resync(console, monkeypatch, tag):
    assert channel(console, 'demo').status_code == 303
    key = 'https://example.invalid/shows/one?a=x+y&lang=fr#clip'
    xml = (ROOT / 'tests/fixtures/feed.xml').read_text().replace(
        '<guid isPermaLink="false">episode-one</guid>', f'<{tag}>{key.replace("&", "&amp;")}</{tag}>',
    )
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: feed_response(xml.encode()))

    def download(url, path):
        path.write_bytes(b'demo audio')
        return True

    monkeypatch.setattr(PodcastFetcherService, '_download_file', staticmethod(download))
    synced = fragment(console)
    assert 'Synced feed!' in element(synced, '#sync-status').get_text()
    download_url = element(synced, '.episode-row button[hx-post]')['hx-post']
    downloading = BeautifulSoup(console.post(download_url).text, 'html.parser')
    local = BeautifulSoup(console.get(element(downloading, 'tr')['hx-get']).text, 'html.parser')
    assert element(local, '.badge').get_text(strip=True) == 'Local'
    done = console.post(element(local, 'button[hx-post*="/mark_uploaded?"]')['hx-post'])
    assert element(BeautifulSoup(done.text, 'html.parser'), '.badge').get_text(strip=True) == 'Done'
    again = fragment(console)
    assert element(again, '.episode-row .badge').get_text(strip=True) == 'Done'
    assert 'No new episodes' in element(again, '#sync-status').get_text()
    episode, = StorageManager.get_all_episodes('demo')
    assert episode.id == key


@pytest.mark.parametrize('content,status', [(b'<html>Not a feed</html>', 200), (b'', 503)])
def test_failed_sync_keeps_episodes(console, monkeypatch, content, status):
    assert channel(console, 'demo').status_code == 303
    responses = iter([feed_response((ROOT / 'tests/fixtures/feed.xml').read_bytes()), feed_response(content, status)])
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: next(responses))
    fragment(console)
    failed = fragment(console)
    assert failed.select_one('#sync-status .badge-error')
    assert element(failed, '.episode-row strong').get_text(strip=True) == 'First episode'


def test_waiting_for_rss_does_not_block_console(console, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    assert channel(console, 'demo').status_code == 303
    entered, release = Event(), Event()

    def slow_response(*args, **kwargs):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        entered.set()
        assert release.wait(5)
        return feed_response(b'<rss version="2.0"><channel><title>Empty</title></channel></rss>')

    monkeypatch.setattr(requests, 'get', slow_response)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(fragment, console)
        try:
            assert entered.wait(3)
            assert console.get('/').status_code == 200
        finally:
            release.set()
        assert 'No new episodes' in element(pending.result(), '#sync-status').get_text()
