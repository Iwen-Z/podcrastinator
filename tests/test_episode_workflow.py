from pathlib import Path
from shutil import copytree
from unittest.mock import AsyncMock, MagicMock

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from core.models import DownloadStatus, EpisodeMetadata, PodcastConfig, UploadStatus
from core.storage import StorageManager
from core.websites import Step, Website, save_site
from services.fetcher import PodcastFetcherService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    # config.py creates directories on import; import app/uploader only after isolation.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PYTHON_DOTENV_DISABLED', '1')
    for key in ('DOWNLOAD_DIR', 'STORAGE_STATE_PATH', 'STATE_FILE', 'PODCAST_RSS_URL', 'TARGET_UPLOAD_URL'):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def podcast(monkeypatch):
    from services import fetcher

    url = 'https://example.invalid/feed.xml'
    response = MagicMock(url=url, headers={'Content-Type': 'application/rss+xml'},
                         content=(ROOT / 'tests/fixtures/feed.xml').read_bytes())
    response.__enter__.return_value = response
    monkeypatch.setattr(fetcher.requests, 'get', lambda *args, **kwargs: response)
    channel = PodcastConfig(id='demo', title='Demo', rss_url=url)
    StorageManager.save_podcast(channel)
    return channel


def test_resync_preserves_existing_episode(podcast):
    episode, = PodcastFetcherService.sync_episodes(podcast)
    episode.upload_status = UploadStatus.UPLOADED
    StorageManager.save_episode_metadata(podcast.id, episode)

    assert PodcastFetcherService.sync_episodes(podcast) == []
    saved, = StorageManager.get_all_episodes(podcast.id)
    assert saved.id == 'episode-one'
    assert saved.upload_status == UploadStatus.UPLOADED


def test_unconfirmed_submission_requires_review(podcast, monkeypatch):
    from services import uploader

    site = Website(id='demo-site', name='Demo site', origin='https://example.invalid', steps=[
        Step(action='audio', selector='#audio'), Step(action='submit', selector='#submit'),
        Step(action='success', selector='#success'),
    ])
    save_site(site)
    site.login_file.parent.mkdir(parents=True)
    site.login_file.write_text('{}')
    podcast.website_id = site.id
    podcast.target_upload_url = site.origin + '/upload'
    StorageManager.save_podcast(podcast)
    episode, = PodcastFetcherService.sync_episodes(podcast)
    episode.download_status = DownloadStatus.DOWNLOADED
    episode.local_audio_file = 'media.mp3'
    StorageManager.save_episode_metadata(podcast.id, episode)
    (StorageManager.get_episode_dir(podcast.id, episode.id) / 'media.mp3').touch()

    browser = MagicMock()
    monkeypatch.setattr(uploader, 'sync_playwright', browser)
    chromium = browser.return_value.__enter__.return_value.chromium
    page = chromium.launch.return_value.new_context.return_value.new_page.return_value
    page.url = podcast.target_upload_url
    controls = {f'css={step.selector}': MagicMock() for step in site.steps}
    page.locator.side_effect = controls.__getitem__
    controls['css=#success'].wait_for.side_effect = uploader.BrowserTimeout('No confirmation')

    uploader.PodcastUploaderService.upload_episode(podcast.id, episode.id)

    controls['css=#submit'].click.assert_called_once_with()
    controls['css=#success'].wait_for.assert_called_once()
    saved = StorageManager.load_episode_metadata(podcast.id, episode.id)
    assert saved is not None and saved.upload_status == UploadStatus.NEEDS_REVIEW
    assert not saved.can_upload


def test_startup_recovers_interrupted_tasks_once(podcast, monkeypatch):
    import app as console

    monkeypatch.setattr(console, 'watch', AsyncMock())
    for key, download, upload in [
        ('fetch', DownloadStatus.DOWNLOADING, UploadStatus.NOT_UPLOADED),
        ('publish', DownloadStatus.DOWNLOADED, UploadStatus.UPLOADING),
        ('done', DownloadStatus.DOWNLOADED, UploadStatus.UPLOADED),
    ]:
        StorageManager.save_episode_metadata(podcast.id, EpisodeMetadata(
            id=key, title=key, audio_url='', published_at='', download_status=download, upload_status=upload,
        ))
    done = StorageManager.get_episode_dir(podcast.id, 'done') / 'metadata.json'
    done_before = done.stat()
    broken = StorageManager.get_episode_dir(podcast.id, 'broken') / 'metadata.json'
    broken.parent.mkdir()
    broken.write_bytes(b'{')

    with TestClient(console.app):
        fetch = StorageManager.load_episode_metadata(podcast.id, 'fetch')
        publish = StorageManager.load_episode_metadata(podcast.id, 'publish')
        assert fetch and fetch.download_status == DownloadStatus.DOWNLOAD_FAILED and fetch.can_download
        assert publish and publish.upload_status == UploadStatus.NEEDS_REVIEW and not publish.can_upload
        assert publish.upload_error and not publish.busy

    # The second startup should not schedule another write for any of these episodes.
    def unexpected_write(*args):
        pytest.fail('Unexpected rewrite on restart')

    monkeypatch.setattr('core.storage._write_json_atomic', unexpected_write)
    with TestClient(console.app):
        assert done.stat().st_mtime_ns == done_before.st_mtime_ns
        assert broken.read_bytes() == b'{'


def test_status_returns_requested_polling_row(podcast):
    copytree(ROOT / 'templates', 'templates')
    from app import app

    episode = EpisodeMetadata(id='active', title='Active episode', audio_url='', published_at='',
                              download_status=DownloadStatus.DOWNLOADING)
    StorageManager.save_episode_metadata(podcast.id, episode)
    url = f'/api/podcast/{podcast.id}/episodes/{episode.id}/status'
    # No lifespan context: this route does not need the live feed watcher.
    response = TestClient(app).get(url, headers={'HX-Request': 'true'})

    assert response.status_code == 200
    fragment = BeautifulSoup(response.text, 'html.parser')
    row, = fragment.find_all(recursive=False)
    assert row.name == 'tr' and row.get('hx-get') == '/api/podcast/demo/episodes/status?episode_id=active'
    title = row.select_one('.td-title strong')
    badge = row.select_one('.badge')
    assert title is not None and title.get_text(strip=True) == episode.title
    assert badge is not None and badge.get_text(strip=True) == 'Downloading'
