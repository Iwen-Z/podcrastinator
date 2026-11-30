import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from core.models import PodcastConfig
from core.storage import CONFIG_FILE, StorageManager


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def test_missing_config_allows_first_channel():
    channel = PodcastConfig(id='first', title='First', rss_url='offline.xml')
    assert StorageManager.load_all_podcasts() == []
    assert not CONFIG_FILE.exists()
    StorageManager.save_podcast(channel)
    assert StorageManager.load_all_podcasts() == [channel]


@pytest.mark.parametrize('original', [b'[', b'{}', b'[{}]', b'\xff'])
def test_invalid_config_is_never_replaced(original):
    CONFIG_FILE.parent.mkdir()
    CONFIG_FILE.write_bytes(original)
    channel = PodcastConfig(id='new', title='New', rss_url='offline.xml')
    for operation in (
        StorageManager.load_all_podcasts,
        lambda: StorageManager.save_podcast(channel),
        lambda: StorageManager.update_podcast('old', channel),
        lambda: StorageManager.delete_podcast('old'),
    ):
        with pytest.raises(RuntimeError, match='podcasts_config.json'):
            operation()
        assert CONFIG_FILE.read_bytes() == original


@pytest.mark.parametrize('failure', ['partial_write', 'replace'])
def test_failed_config_save_preserves_original(failure, monkeypatch):
    channel = PodcastConfig(id='one', title='Original', rss_url='offline.xml')
    StorageManager.save_podcast(channel)
    original = CONFIG_FILE.read_bytes()

    def fail_write(items, stream, **kwargs):
        stream.write('[{')
        raise OSError('simulated partial write')

    def fail_replace(source, target):
        assert source.parent.samefile(target.parent)
        assert target == CONFIG_FILE
        raise OSError('simulated replace failure')

    if failure == 'partial_write':
        monkeypatch.setattr(json, 'dump', fail_write)
    else:
        monkeypatch.setattr(Path, 'replace', fail_replace)

    channel.title = 'Edited'
    with pytest.raises(OSError, match='simulated'):
        StorageManager.update_podcast(channel.id, channel)
    assert CONFIG_FILE.read_bytes() == original
    assert list(CONFIG_FILE.parent.iterdir()) == [CONFIG_FILE]


def test_concurrent_edits_preserve_other_channels():
    def channel(key, title='Original'):
        return PodcastConfig(id=key, title=title, rss_url='offline.xml')

    StorageManager.save_podcast(channel('edit'))
    StorageManager.save_podcast(channel('delete'))
    additions = [channel(f'new-{i}') for i in range(6)]
    operations = [
        (StorageManager.update_podcast, ('edit', channel('edit', 'Edited'))),
        (StorageManager.delete_podcast, ('delete',)),
        *((StorageManager.save_podcast, (item,)) for item in additions),
    ]
    start = Barrier(len(operations))

    def run(operation):
        fn, args = operation
        start.wait(timeout=5)
        fn(*args)

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        list(pool.map(run, operations))

    saved = StorageManager.load_all_podcasts()
    assert sorted((p.id, p.title) for p in saved) == sorted(
        [('edit', 'Edited'), *((p.id, p.title) for p in additions)]
    )
