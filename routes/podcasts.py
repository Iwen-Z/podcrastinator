import asyncio

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core.models import DownloadStatus, PodcastConfig, UploadStatus
from core.storage import ChannelIdConflict, StorageManager
from core.websites import resolve_site, websites
from radio_france import feed_key as radio_france_feed_key
from routes.views import templates, upload_context
from services.fetcher import FeedSyncError, PodcastFetcherService, fetch_feed

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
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
        context={"stats": stats, "radio_france_count": sum(bool(radio_france_feed_key(p.rss_url)) for p in podcasts)}
    )

@router.get("/podcast/{podcast_id}", response_class=HTMLResponse)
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
    return {**upload_context(podcast), "episodes": eps, "pending": pending, "snapshot": snapshot}

@router.get("/podcast/{podcast_id}/edit", response_class=HTMLResponse)
async def edit_podcast_page(request: Request, podcast_id: str):
    podcast = StorageManager.get_podcast(podcast_id)
    if not podcast:
        return RedirectResponse("/")
    return templates.TemplateResponse(request, "edit_podcast.html", {"podcast": podcast, "sites": websites()})

@router.post("/podcast/{podcast_id}/edit")
async def save_edited_podcast(
    request: Request,
    podcast_id: str,
    id: str = Form(...),
    title: str = Form(...),
    desc: str = Form(""),
    rss_url: str = Form(...),
    target_upload_url: str = Form(""),
    website_id: str = Form("")
):
    new_pod = PodcastConfig(id=id, title=title, desc=desc, rss_url=rss_url, target_upload_url=target_upload_url.strip(), website_id=website_id)
    if website_id and not resolve_site(website_id, new_pod.target_upload_url):
        return templates.TemplateResponse(request, "edit_podcast.html", {
            "podcast": StorageManager.get_podcast(podcast_id), "draft": new_pod, "sites": websites(),
            "site_error": "Select a website whose origin matches the upload page URL.",
        }, status_code=422)
    try:
        StorageManager.update_podcast(old_id=podcast_id, new_podcast=new_pod)
    except ChannelIdConflict as error:
        return templates.TemplateResponse(request, "edit_podcast.html", {
            "podcast": StorageManager.get_podcast(podcast_id), "draft": new_pod, "sites": websites(),
            "id_error": str(error),
        }, status_code=409)
    except KeyError:
        return HTMLResponse(status_code=404)
    return RedirectResponse(f"/podcast/{id}", status_code=303)

@router.post("/podcast/{podcast_id}/delete")
async def delete_podcast(podcast_id: str):
    StorageManager.delete_podcast(podcast_id)
    return RedirectResponse("/", status_code=303)

@router.get("/new", response_class=HTMLResponse)
async def new_podcast_page(request: Request):
    return templates.TemplateResponse(request, "edit_podcast.html", {"podcast": None, "sites": websites()})

@router.post("/new")
async def create_new_podcast(
    request: Request,
    id: str = Form(...),
    title: str = Form(...),
    desc: str = Form(""),
    rss_url: str = Form(...),
    target_upload_url: str = Form(""),
    website_id: str = Form("")
):
    new_pod = PodcastConfig(id=id, title=title, desc=desc, rss_url=rss_url, target_upload_url=target_upload_url.strip(), website_id=website_id)
    if website_id and not resolve_site(website_id, new_pod.target_upload_url):
        return templates.TemplateResponse(request, "edit_podcast.html", {
            "podcast": None, "draft": new_pod, "sites": websites(),
            "site_error": "Select a website whose origin matches the upload page URL.",
        }, status_code=422)
    try:
        StorageManager.save_podcast(new_pod, create_only=True)
    except ChannelIdConflict as error:
        return templates.TemplateResponse(
            request, "edit_podcast.html",
            {"podcast": None, "draft": new_pod, "sites": websites(), "id_error": str(error)},
            status_code=409,
        )
    return RedirectResponse(f"/podcast/{id}", status_code=303)

@router.post("/api/podcast/{podcast_id}/sync")
async def sync_podcast(request: Request, podcast_id: str):
    podcast = StorageManager.get_podcast(podcast_id)
    if not podcast:
        return HTMLResponse(status_code=404)
    added = []
    error_message = None
    try:
        feed = await asyncio.to_thread(fetch_feed, podcast.rss_url)
        # The channel can be edited or removed while the upstream request is pending.
        current = StorageManager.get_podcast(podcast_id)
        if not current:
            return HTMLResponse(status_code=404)
        if current.rss_url != podcast.rss_url:
            raise FeedSyncError('Feed URL changed. Sync again.')
        added = PodcastFetcherService.sync_episodes(current, feed)
    except FeedSyncError as error:
        error_message = str(error)
    context = episode_context(request, podcast)
    # Return the error fragment as a normal HTMX swap, keeping existing rows visible.
    return templates.TemplateResponse(request, "components/sync_result.html", {
        **context, "sync_result": True, "added": len(added), "sync_error": error_message,
    })
