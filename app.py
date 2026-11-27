import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import BackgroundTasks, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from config import config
from core.models import DownloadStatus, PodcastConfig, UploadStatus
from core.storage import PODCASTS_DIR, StorageManager
from services.feed_watch import watch
from services.fetcher import PodcastFetcherService
from services.uploader import PodcastUploaderService

@asynccontextmanager
async def lifespan(app: FastAPI):
    # App startup logic: 自动载入旧系统的配置信息
    podcasts = StorageManager.load_all_podcasts()
    if not podcasts and config.podcast_rss_url:
        StorageManager.save_podcast(PodcastConfig(
            id="default_podcast",
            title="主频道同步器 (Default)",
            rss_url=config.podcast_rss_url,
            target_upload_url=config.target_upload_url
        ))
    app.state.feed_snapshots = {}
    checker = asyncio.create_task(watch(app.state.feed_snapshots))
    try:
        yield
    finally:
        checker.cancel()
        with suppress(asyncio.CancelledError):
            await checker

app = FastAPI(lifespan=lifespan)

# 如果本地想存放静态封面可启用这个，不过这次 MVP 暂直接渲染
if not os.path.exists("static"):
    os.makedirs("static")
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    podcasts = StorageManager.load_all_podcasts()

    stats = []
    for p in podcasts:
        eps = StorageManager.get_all_episodes(p.id)
        downloaded = sum(1 for e in eps if e.download_status == DownloadStatus.DOWNLOADED)
        uploaded = sum(1 for e in eps if e.upload_status == UploadStatus.UPLOADED)
        stats.append({
            "podcast": p,
            "total_eps": len(eps),
            "downloaded": downloaded,
            "uploaded": uploaded
        })

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"stats": stats}
    )

@app.get("/podcast/{podcast_id}", response_class=HTMLResponse)
async def podcast_detail(request: Request, podcast_id: str):
    podcast = StorageManager.get_podcast(podcast_id)
    if not podcast:
        return RedirectResponse("/")

    return templates.TemplateResponse(request, "podcast.html", episode_context(request, podcast))


def episode_context(request: Request, podcast: PodcastConfig):
    eps = StorageManager.get_all_episodes(podcast.id)
    snapshot = request.app.state.feed_snapshots.get(podcast.rss_url)
    pending = None
    if snapshot and snapshot.ids is not None:
        pending = len(snapshot.ids.difference(ep.id for ep in eps))
    return {"podcast": podcast, "episodes": eps, "pending": pending, "snapshot": snapshot}

@app.get("/podcast/{podcast_id}/edit", response_class=HTMLResponse)
async def edit_podcast_page(request: Request, podcast_id: str):
    podcast = StorageManager.get_podcast(podcast_id)
    if not podcast:
        return RedirectResponse("/")
    return templates.TemplateResponse(request, "edit_podcast.html", {"podcast": podcast})

@app.post("/podcast/{podcast_id}/edit")
async def save_edited_podcast(
    podcast_id: str,
    id: str = Form(...),
    title: str = Form(...),
    desc: str = Form(""),
    rss_url: str = Form(...),
    target_upload_url: str = Form(...)
):
    new_pod = PodcastConfig(id=id, title=title, desc=desc, rss_url=rss_url, target_upload_url=target_upload_url)
    StorageManager.update_podcast(old_id=podcast_id, new_podcast=new_pod)
    return RedirectResponse(f"/podcast/{id}", status_code=303)

@app.post("/podcast/{podcast_id}/delete")
async def delete_podcast(podcast_id: str):
    StorageManager.delete_podcast(podcast_id)
    return RedirectResponse("/", status_code=303)

@app.get("/new", response_class=HTMLResponse)
async def new_podcast_page(request: Request):
    return templates.TemplateResponse(request, "edit_podcast.html", {"podcast": None})

@app.post("/new")
async def create_new_podcast(
    request: Request,
    id: str = Form(...),
    title: str = Form(...),
    desc: str = Form(""),
    rss_url: str = Form(...),
    target_upload_url: str = Form(...)
):
    new_pod = PodcastConfig(id=id, title=title, desc=desc, rss_url=rss_url, target_upload_url=target_upload_url)
    if StorageManager.get_podcast(id) is not None:
        return templates.TemplateResponse(
            request, "edit_podcast.html",
            {"podcast": None, "draft": new_pod, "id_error": "This ID is already in use. Choose another."},
            status_code=409,
        )
    StorageManager.save_podcast(new_pod)
    return RedirectResponse(f"/podcast/{id}", status_code=303)

@app.post("/api/podcast/{podcast_id}/sync")
async def sync_podcast(request: Request, podcast_id: str):
    podcast = StorageManager.get_podcast(podcast_id)
    if not podcast:
        return HTMLResponse(status_code=404)
    PodcastFetcherService.sync_episodes(podcast)
    context = episode_context(request, podcast)
    return templates.TemplateResponse(request, "components/sync_result.html", {**context, "sync_result": True})

@app.post("/api/episodes/reveal", response_class=HTMLResponse)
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


@app.post("/api/podcast/{podcast_id}/episodes/{episode_id}/download")
async def trigger_download(podcast_id: str, episode_id: str, background_tasks: BackgroundTasks, request: Request):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("无法找到指定元数据", 404)

    # 丢后台异步执行，不卡网页 HTTP 请求
    background_tasks.add_task(PodcastFetcherService.download_episode, podcast_id, episode_id)

    # 将模型手动标记为 DOWNLOADING，并立即生成局部的 HTML HTMX 片段返回给浏览器顶替旧行
    # 在前端组件里该状态被识别后，会自动按照 hx-trigger 每 2 秒主动问我下面状态 API 轮询！
    meta.download_status = DownloadStatus.DOWNLOADING
    StorageManager.save_episode_metadata(podcast_id, meta)

    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={"podcast": StorageManager.get_podcast(podcast_id), "ep": meta}
    )

@app.post("/api/podcast/{podcast_id}/episodes/{episode_id}/upload")
async def trigger_upload(podcast_id: str, episode_id: str, background_tasks: BackgroundTasks, request: Request):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("不可定位模型元数据", 404)

    # 将 Playwright 唤起交给 fastapi 核心协程库的纯异步队列中，免得它挂起打断其他按钮响应
    background_tasks.add_task(PodcastUploaderService.upload_episode, podcast_id, episode_id)

    meta.upload_status = UploadStatus.UPLOADING
    meta.upload_error = None
    StorageManager.save_episode_metadata(podcast_id, meta)

    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={"podcast": StorageManager.get_podcast(podcast_id), "ep": meta}
    )

@app.post("/api/podcast/{podcast_id}/episodes/{episode_id}/mark_uploaded")
async def mark_uploaded(podcast_id: str, episode_id: str, request: Request):
    import datetime
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    if not meta:
        return HTMLResponse("无法找到指定元数据", 404)

    meta.upload_status = UploadStatus.UPLOADED
    meta.uploaded_at = datetime.datetime.now().isoformat()
    meta.upload_error = None
    StorageManager.save_episode_metadata(podcast_id, meta)

    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={"podcast": StorageManager.get_podcast(podcast_id), "ep": meta}
    )

# 被 HTMX 被动每隔几秒轮询使用的接口，一旦上面的 task 在幕后结束写了盘，这里扫到变化就会吐出最终的静态 html 按钮，并终止自己
@app.get("/api/podcast/{podcast_id}/episodes/{episode_id}/status")
async def episode_status(request: Request, podcast_id: str, episode_id: str):
    meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
    return templates.TemplateResponse(
        request=request,
        name="components/episode_row.html",
        context={"podcast": StorageManager.get_podcast(podcast_id), "ep": meta}
    )

if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
