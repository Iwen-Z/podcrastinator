import enum
from pydantic import BaseModel

class DownloadStatus(str, enum.Enum):
    NOT_DOWNLOADED = "not_downloaded"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    DOWNLOAD_FAILED = "download_failed"

class UploadStatus(str, enum.Enum):
    NOT_UPLOADED = "not_uploaded"
    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    UPLOAD_FAILED = "upload_failed"
    NEEDS_REVIEW = "needs_review"

class EpisodeMetadata(BaseModel):
    id: str  # 唯一标识符，通常是 RSS guid
    title: str
    published_at: str
    audio_url: str
    subtitle_url: str | None = None
    duration_seconds: int | None = None
    cover_url: str | None = None
    description_html: str = ""
    description_text: str = ""

    # 跟踪状态机
    download_status: DownloadStatus = DownloadStatus.NOT_DOWNLOADED
    upload_status: UploadStatus = UploadStatus.NOT_UPLOADED

    # 追溯时间节点
    downloaded_at: str | None = None
    uploaded_at: str | None = None
    upload_error: str | None = None

    # 本地相对文件路径（相对于当前 metadata.json 的目录）
    local_audio_file: str | None = None
    local_cover_file: str | None = None
    local_description_file: str = "description.txt"

    @property
    def duration_label(self) -> str:
        if self.duration_seconds is None:
            return ""
        minutes, seconds = divmod(self.duration_seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"

class PodcastConfig(BaseModel):
    id: str
    title: str
    desc: str = ""
    rss_url: str
    target_upload_url: str = ""
    website_id: str = ""
