import asyncio
import os
from contextlib import asynccontextmanager, suppress

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from config import config
from core.models import PodcastConfig
from core.storage import StorageManager
from radio_france import router as radio_france_router
from routes.episodes import router as episodes_router
from routes.podcasts import router as podcasts_router
from services.feed_watch import watch
from services.site_login import login_window
from website_settings import router as website_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # App startup logic: 自动载入旧系统的配置信息
    podcasts = StorageManager.load_all_podcasts()
    if not podcasts and config.podcast_rss_url:
        default_podcast = PodcastConfig(
            id="default_podcast",
            title="主频道同步器 (Default)",
            rss_url=config.podcast_rss_url,
            target_upload_url=config.target_upload_url
        )
        StorageManager.save_podcast(default_podcast)
        podcasts = [default_podcast]
    for podcast in podcasts:
        StorageManager.recover_interrupted_episodes(podcast.id)
    app.state.feed_snapshots = {}
    checker = asyncio.create_task(watch(app.state.feed_snapshots))
    try:
        yield
    finally:
        checker.cancel()
        with suppress(asyncio.CancelledError):
            await checker
        await login_window.close()

app = FastAPI(lifespan=lifespan)

app.include_router(website_router)
app.include_router(radio_france_router)

# 如果本地想存放静态封面可启用这个，不过这次 MVP 暂直接渲染
try:
    os.makedirs("static", exist_ok=True)
except OSError as error:
    raise RuntimeError("Cannot initialize the static directory.") from error
app.mount("/static", StaticFiles(directory="static"), name="static")

app.include_router(podcasts_router)
app.include_router(episodes_router)

if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
