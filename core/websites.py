"""Website workflows are local configuration, not executable scripts."""

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel

FILE = Path('data/upload_websites.json')
ACTIONS = {
    'audio': 'Select audio file', 'cover': 'Select cover if available',
    'subtitles': 'Paste timed SRT if available',
    'title': 'Fill episode title', 'description': 'Fill description',
    'expand': 'Expand if next field is hidden',
    'click': 'Click button', 'check': 'Check box', 'uncheck': 'Uncheck box', 'wait': 'Wait for element',
    'submit': 'Submit', 'success': 'Wait for success message',
}


def origin(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        if parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or parsed.password:
            return ''
        port = parsed.port
        host = parsed.hostname.lower()
        if ':' in host:
            host = f'[{host}]'
        suffix = f':{port}' if port and port != (443 if parsed.scheme == 'https' else 80) else ''
        return f'{parsed.scheme}://{host}{suffix}'
    except ValueError:
        return ''


class Step(BaseModel):
    action: str
    selector: str


class Website(BaseModel):
    id: str
    name: str
    origin: str
    steps: list[Step]

    @property
    def login_file(self) -> Path:
        key = hashlib.sha256(f'{self.id}\0{self.origin}'.encode()).hexdigest()
        return FILE.parent / '.auth' / 'websites' / f'{key}.json'

    @property
    def login_saved(self) -> bool:
        return self.login_file.is_file()

    @property
    def uploads_list_url(self) -> str:
        return 'https://my.frdic.com/ting/index' if origin(self.origin) == 'https://my.frdic.com' else ''

    @property
    def workflow_error(self) -> str:
        kinds = [step.action for step in self.steps]
        if len(kinds) > 40 or any(s.action not in ACTIONS or not s.selector.strip() for s in self.steps):
            return 'Choose an action and a CSS selector for every step (up to 40 steps).'
        if kinds.count('audio') != 1 or kinds.count('submit') != 1:
            return 'Include one audio step and one Submit step.'
        if self.uploads_list_url and kinds[-1:] == ['submit'] and 'success' not in kinds:
            return ''
        if kinds.count('success') != 1 or kinds[-2:] != ['submit', 'success']:
            return 'Finish with Submit, then Wait for success message.'
        return ''

    @property
    def ready(self) -> bool:
        return not self.workflow_error


def websites() -> list[Website]:
    try:
        return [Website.model_validate(item) for item in json.loads(FILE.read_text(encoding='utf-8'))]
    except FileNotFoundError:
        return []
    except (ValueError, TypeError, OSError) as error:
        raise RuntimeError('Cannot read website settings; existing settings were not replaced.') from error


def save_site(site: Website) -> None:
    items = [s for s in websites() if s.id != site.id] + [site]
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps([s.model_dump() for s in items], indent=2, ensure_ascii=False), encoding='utf-8')
    tmp.replace(FILE)


def resolve_site(site_id: str, url: str) -> Website | None:
    if not site_id:
        return None
    return next((s for s in websites() if s.id == site_id and s.ready and s.origin == origin(url)), None)
