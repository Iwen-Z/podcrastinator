from fastapi.templating import Jinja2Templates

from core.models import PodcastConfig
from core.websites import resolve_site

templates = Jinja2Templates(directory="templates")


def upload_context(podcast: PodcastConfig | None):
    return {"podcast": podcast, "upload_site": resolve_site(podcast.website_id, podcast.target_upload_url) if podcast else None}
