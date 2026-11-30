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
    def stage(self) -> str:
        # Upload outcomes survive manual publication, even without a local file.
        if self.upload_status in (UploadStatus.UPLOADED, UploadStatus.UPLOADING, UploadStatus.NEEDS_REVIEW):
            return self.upload_status.value
        if self.download_status == DownloadStatus.DOWNLOADED and self.upload_status == UploadStatus.UPLOAD_FAILED:
            return self.upload_status.value
        return self.download_status.value

    @property
    def busy(self) -> bool:
        return self.download_status == DownloadStatus.DOWNLOADING or self.upload_status == UploadStatus.UPLOADING

    @property
    def can_download(self) -> bool:
        return not self.busy and self.download_status in (DownloadStatus.NOT_DOWNLOADED, DownloadStatus.DOWNLOAD_FAILED)

    @property
    def can_upload(self) -> bool:
        return self.stage in ('downloaded', 'upload_failed')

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
