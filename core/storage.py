import datetime
import email.utils
import json
import logging
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from core.models import DownloadStatus, EpisodeMetadata, PodcastConfig, UploadStatus

DATA_DIR = Path("data")
PODCASTS_DIR = DATA_DIR / "podcasts"
CONFIG_FILE = DATA_DIR / "podcasts_config.json"
# Single-worker console: serialize writers; readers see complete files via replace().
_config_write_lock = Lock()


class ChannelIdConflict(ValueError):
    """The requested ID would reuse a channel or its media directory."""


def _write_json_atomic(destination: Path, data: object) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent,
            prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as output:
            temp_path = Path(output.name)
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        temp_path.replace(destination)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _write_podcast_config(podcasts: list[PodcastConfig]) -> None:
    _write_json_atomic(CONFIG_FILE, [p.model_dump() for p in podcasts])


class StorageManager:
    """提供统一的持久层访问，所有依赖 `data/` 目录的读写均在这里抽象。"""

    @staticmethod
    def _sanitize_id(raw_id: str) -> str:
        # 移除不可用于文件夹名称的特殊字符，保留字母数字和服务符
        safe_id = re.sub(r'[^a-zA-Z0-9_\-]', '_', raw_id)
        # 防止名称过长
        return safe_id[-100:]

    @staticmethod
    def _get_podcast_dir(podcast_id: str) -> Path:
        return PODCASTS_DIR / StorageManager._sanitize_id(podcast_id)

    @staticmethod
    def _get_episode_dir(podcast_id: str, episode_id: str) -> Path:
        pod_dir = StorageManager._get_podcast_dir(podcast_id)
        safe_ep_id = StorageManager._sanitize_id(episode_id)
        return pod_dir / "episodes" / safe_ep_id

    # --- 播客级配置 CRUD ---

    @staticmethod
    def load_all_podcasts() -> list[PodcastConfig]:
        try:
            with CONFIG_FILE.open(encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("Expected a list of podcasts")
            return [PodcastConfig.model_validate(item) for item in data]
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            # Validation errors may include private feed URLs; report only the path.
            raise RuntimeError(
                f"Cannot read podcast configuration: {CONFIG_FILE}. "
                "Check the file or restore it from backup before continuing."
            ) from None

    @staticmethod
    def get_podcast(podcast_id: str) -> PodcastConfig | None:
        for p in StorageManager.load_all_podcasts():
            if p.id == podcast_id:
                return p
        return None

    @staticmethod
    def _check_destination(podcasts: list[PodcastConfig], new_id: str, old_id: str | None):
        # Keep the existing on-disk mapping, including on case-insensitive volumes.
        key = StorageManager._sanitize_id(new_id).lower()
        if not key or any(p.id != old_id and StorageManager._sanitize_id(p.id).lower() == key for p in podcasts):
            raise ChannelIdConflict('This ID is already in use. Choose another.')
        destination = StorageManager._get_podcast_dir(new_id)
        if os.path.lexists(destination) and (old_id is None or destination != StorageManager._get_podcast_dir(old_id)):
            raise ChannelIdConflict('This folder already contains channel data. Choose another ID.')

    @staticmethod
    def save_podcast(podcast: PodcastConfig, *, create_only: bool = False):
        with _config_write_lock:
            podcasts = StorageManager.load_all_podcasts()
            existing = not create_only and any(p.id == podcast.id for p in podcasts)
            StorageManager._check_destination(podcasts, podcast.id, podcast.id if existing else None)
            for i, p in enumerate(podcasts):
                if p.id == podcast.id:
                    podcasts[i] = podcast
                    break
            else:
                podcasts.append(podcast)
            _write_podcast_config(podcasts)

    @staticmethod
    def update_podcast(old_id: str, new_podcast: PodcastConfig):
        with _config_write_lock:
            podcasts = StorageManager.load_all_podcasts()
            if not any(p.id == old_id for p in podcasts):
                raise KeyError(old_id)
            StorageManager._check_destination(podcasts, old_id, old_id)
            StorageManager._check_destination(podcasts, new_podcast.id, old_id)
            old_dir = StorageManager._get_podcast_dir(old_id)
            new_dir = StorageManager._get_podcast_dir(new_podcast.id)
            moved = old_dir != new_dir and old_dir.exists()
            if moved:
                old_dir.rename(new_dir)
            try:
                _write_podcast_config([new_podcast if p.id == old_id else p for p in podcasts])
            except OSError:
                if moved:
                    new_dir.rename(old_dir)
                raise

    @staticmethod
    def delete_podcast(podcast_id: str):
        with _config_write_lock:
            podcasts = [p for p in StorageManager.load_all_podcasts() if p.id != podcast_id]
            _write_podcast_config(podcasts)

        # 同时删除物理缓存，需谨慎，或者留着由用户自己删
        # 暂时只删列表，物理文件做软保留，这有助于安全

    # --- 各分集级的 CRUD ---

    @staticmethod
    def recover_interrupted_episodes(podcast_id: str) -> None:
        """Run before accepting work in the single-worker console. Never replay tasks."""
        episodes = StorageManager._get_podcast_dir(podcast_id) / "episodes"
        if episodes.is_symlink() or episodes.parent.is_symlink():
            return
        for path in episodes.glob("*/metadata.json"):
            try:
                if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
                episode = EpisodeMetadata.model_validate(data)
            except (ValueError, OSError):
                logging.warning("Skipping unreadable episode metadata during startup: %s", path)
                continue
            if not episode.busy:
                continue
            if episode.download_status == DownloadStatus.DOWNLOADING:
                data["download_status"] = DownloadStatus.DOWNLOAD_FAILED.value
            if episode.upload_status == UploadStatus.UPLOADING:
                data["upload_status"] = UploadStatus.NEEDS_REVIEW.value
                data["upload_error"] = "Upload interrupted. Check the website before taking further action."
            _write_json_atomic(path, data)

    @staticmethod
    def get_all_episodes(podcast_id: str) -> list[EpisodeMetadata]:
        episodes_dir = StorageManager._get_podcast_dir(podcast_id) / "episodes"
        if not episodes_dir.exists():
            return []

        eps = []
        for ep_dir in episodes_dir.iterdir():
            if ep_dir.is_dir():
                meta_file = ep_dir / "metadata.json"
                if meta_file.exists():
                    try:
                        with open(meta_file, encoding="utf-8") as f:
                            eps.append(EpisodeMetadata(**json.load(f)))
                    except Exception as e:
                        print(f"Error loading {meta_file}: {e}")

        def _parse_pub_date(date_str: str) -> datetime.datetime:
            if not date_str:
                return datetime.datetime.min.replace(tzinfo=datetime.UTC)
            try:
                return email.utils.parsedate_to_datetime(date_str)
            except Exception:
                # 兼容非常规时间的保底处理
                return datetime.datetime.min.replace(tzinfo=datetime.UTC)

        # 按照发布时间倒序排列（从最新到最旧）
        eps.sort(key=lambda x: _parse_pub_date(x.published_at), reverse=True)
        return eps

    @staticmethod
    def load_episode_metadata(podcast_id: str, episode_id: str) -> EpisodeMetadata | None:
        meta_file = StorageManager._get_episode_dir(podcast_id, episode_id) / "metadata.json"
        if meta_file.exists():
            try:
                with open(meta_file, encoding="utf-8") as f:
                    return EpisodeMetadata(**json.load(f))
            except (OSError, ValueError, TypeError):
                logging.warning("Cannot read episode metadata: %s", meta_file)
        return None

    @staticmethod
    def save_episode_metadata(podcast_id: str, metadata: EpisodeMetadata):
        ep_dir = StorageManager._get_episode_dir(podcast_id, metadata.id)
        ep_dir.mkdir(parents=True, exist_ok=True)

        # 为了可读性和以后其他平台可能需要，将正文纯文本单独写出来供核查
        if metadata.description_text:
            (ep_dir / metadata.local_description_file).write_text(metadata.description_text, encoding="utf-8")

        # 每次覆盖保存 metadata.json
        meta_file = ep_dir / "metadata.json"
        _write_json_atomic(meta_file, metadata.model_dump())

    @staticmethod
    def get_episode_dir(podcast_id: str, episode_id: str) -> Path:
        """用于外部获取真实的下载存储基础路径"""
        return StorageManager._get_episode_dir(podcast_id, episode_id)
