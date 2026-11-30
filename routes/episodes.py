import subprocess
import sys

from fastapi import APIRouter, BackgroundTasks, Form, Request
from fastapi.responses import HTMLResponse

from core.models import DownloadStatus, UploadStatus
from core.storage import PODCASTS_DIR, StorageManager
from core.websites import resolve_site
from routes.views import templates, upload_context
from services.fetcher import PodcastFetcherService
from services.subtitles import fetch_subtitles
from services.uploader import PodcastUploaderService

router = APIRouter()


@router.post("/api/episodes/subtitles", response_class=HTMLResponse)
def fetch_episode_subtitles(podcast_id: str = Form(...), episode_id: str = Form(...)):
    podcast = StorageManager.get_podcast(podcast_id)
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not podcast or not meta or meta.id != episode_id:
        return HTMLResponse("Episode not found.", status_code=404)
    if meta.download_status != DownloadStatus.DOWNLOADED:
        return HTMLResponse("Download the audio first.")
    return HTMLResponse(fetch_subtitles(podcast, meta))


@router.post("/api/episodes/reveal", response_class=HTMLResponse)
def reveal_episode(request: Request, podcast_id: str = Form(...), episode_id: str = Form(...)):
    # This action opens Finder on the server machine; accept only local app clicks.
    if (request.url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or request.headers.get("HX-Request") != "true"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"):
        return HTMLResponse("Local requests only.", status_code=403)
    if sys.platform != "darwin":
        return HTMLResponse("Finder is only available on macOS.")
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if (not meta or meta.id != episode_id or meta.download_status != DownloadStatus.DOWNLOADED
            or meta.local_audio_file != "media.mp3"):
        return HTMLResponse("No downloaded audio for this episode.")
    path = StorageManager.get_episode_dir(podcast_id, episode_id) / meta.local_audio_file
    try:
        resolved = path.resolve(strict=True)
        if resolved != path.absolute() or not resolved.is_relative_to(PODCASTS_DIR.resolve()) or not resolved.is_file():
            return HTMLResponse("Local audio file unavailable.")
        subprocess.run(["/usr/bin/open", "-R", str(resolved)], check=True, timeout=5)
    except FileNotFoundError:
        return HTMLResponse("Local audio file not found.")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return HTMLResponse("Could not show the file in Finder.")
    return HTMLResponse(status_code=200)


@router.post("/api/podcast/{podcast_id}/episodes/download")
@router.post("/api/podcast/{podcast_id}/episodes/{episode_id}/download", include_in_schema=False)
async def trigger_download(podcast_id: str, episode_id: str, background_tasks: BackgroundTasks, request: Request):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("无法找到指定元数据", 404)

    if not meta.can_download:
        return HTMLResponse("Download is not available in this state.", status_code=409)
    background_tasks.add_task(PodcastFetcherService.download_episode, podcast_id, episode_id)

    # 将模型手动标记为 DOWNLOADING，并立即生成局部的 HTML HTMX 片段返回给浏览器顶替旧行
    # 在前端组件里该状态被识别后，会自动按照 hx-trigger 每 2 秒主动问我下面状态 API 轮询！
    meta.download_status = DownloadStatus.DOWNLOADING
    StorageManager.save_episode_metadata(podcast_id, meta)

    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={**upload_context(StorageManager.get_podcast(podcast_id)), "ep": meta}
    )

@router.post("/api/podcast/{podcast_id}/episodes/upload")
@router.post("/api/podcast/{podcast_id}/episodes/{episode_id}/upload", include_in_schema=False)
async def trigger_upload(podcast_id: str, episode_id: str, background_tasks: BackgroundTasks, request: Request):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("不可定位模型元数据", 404)

    podcast = StorageManager.get_podcast(podcast_id)
    site = resolve_site(podcast.website_id, podcast.target_upload_url) if podcast else None
    if not site:
        return HTMLResponse("Configure an upload website first.", status_code=409)
    if not site.login_saved:
        return HTMLResponse("Sign in to this website in Settings first.", status_code=409)
    if not meta.can_upload:
        return HTMLResponse("Episode is not ready for upload.", status_code=409)

    # 将 Playwright 唤起交给 fastapi 核心协程库的纯异步队列中，免得它挂起打断其他按钮响应
    background_tasks.add_task(PodcastUploaderService.upload_episode, podcast_id, episode_id)

    meta.upload_status = UploadStatus.UPLOADING
    meta.upload_error = None
    StorageManager.save_episode_metadata(podcast_id, meta)

    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={**upload_context(StorageManager.get_podcast(podcast_id)), "ep": meta}
    )

@router.post("/api/podcast/{podcast_id}/episodes/mark_uploaded")
@router.post("/api/podcast/{podcast_id}/episodes/{episode_id}/mark_uploaded", include_in_schema=False)
async def mark_uploaded(podcast_id: str, episode_id: str, request: Request):
    import datetime
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("无法找到指定元数据", 404)

    if meta.busy or meta.upload_status == UploadStatus.UPLOADED:
        return HTMLResponse("Cannot mark this episode done in its current state.", status_code=409)
    meta.upload_status = UploadStatus.UPLOADED
    meta.uploaded_at = datetime.datetime.now().isoformat()
    meta.upload_error = None
    StorageManager.save_episode_metadata(podcast_id, meta)

    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={**upload_context(StorageManager.get_podcast(podcast_id)), "ep": meta}
    )

@router.post("/api/podcast/{podcast_id}/episodes/confirm_unpublished")
@router.post("/api/podcast/{podcast_id}/episodes/{episode_id}/confirm_unpublished", include_in_schema=False)
async def confirm_unpublished(podcast_id: str, episode_id: str, request: Request):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("Episode not found.", status_code=404)
    if meta.stage != UploadStatus.NEEDS_REVIEW.value or meta.busy:
        return HTMLResponse("This episode is not awaiting review.", status_code=409)
    meta.upload_status = UploadStatus.NOT_UPLOADED
    meta.upload_error = None
    meta.uploaded_at = None
    StorageManager.save_episode_metadata(podcast_id, meta)
    return templates.TemplateResponse(request, "components/episode_row.html", {
        **upload_context(StorageManager.get_podcast(podcast_id)), "ep": meta,
    })


# 被 HTMX 被动每隔几秒轮询使用的接口，一旦上面的 task 在幕后结束写了盘，这里扫到变化就会吐出最终的静态 html 按钮，并终止自己
@router.get("/api/podcast/{podcast_id}/episodes/status")
@router.get("/api/podcast/{podcast_id}/episodes/{episode_id}/status", include_in_schema=False)
async def episode_status(request: Request, podcast_id: str, episode_id: str):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse('Episode not found.', status_code=404)
    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={**upload_context(StorageManager.get_podcast(podcast_id)), "ep": meta}
    )
