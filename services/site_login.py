"""Interactive logins use a fresh, visible browser, never a personal profile."""

import asyncio
import json
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from playwright.async_api import BrowserContext, async_playwright

from core.websites import Website, origin


class LoginWindow:
    def __init__(self):
        self.site_id: str | None = None
        self.context: BrowserContext | None = None
        self.stack = AsyncExitStack()
        self.lock = asyncio.Lock()

    async def close(self):
        self.site_id = None
        self.context = None
        await self.stack.aclose()

    async def start(self, site: Website):
        if self.context and self.context.pages and self.site_id != site.id:
            raise ValueError('Finish or cancel the open login window first.')
        await self.close()
        try:
            pw = await self.stack.enter_async_context(async_playwright())
            browser = await pw.chromium.launch(headless=False)
            self.stack.push_async_callback(browser.close)
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(site.origin, wait_until='domcontentloaded')
            self.context = context
            self.site_id = site.id
        except BaseException:
            await self.close()
            raise

    async def save(self, site: Website):
        if not self.context or self.site_id != site.id or not self.context.pages:
            raise ValueError('Open a login window first.')
        if not any(origin(page.url) == site.origin for page in self.context.pages):
            raise ValueError('Finish signing in and return to the configured website first.')
        state = await self.context.storage_state()
        host = urlsplit(site.origin).hostname or ''
        # Never persist a third-party identity provider's login from an SSO redirect.
        cookies = [c for c in state.get('cookies', []) if (domain := c.get('domain')) and
                   (host == domain.lstrip('.') or (domain.startswith('.') and host.endswith(domain)))]
        origins = [o for o in state.get('origins', []) if o.get('origin') == site.origin]
        if not cookies and not any(o.get('localStorage') for o in origins):
            raise ValueError('No site storage found. Finish signing in before saving.')
        destination = site.login_file
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with NamedTemporaryFile(dir=destination.parent, mode='w', delete=False) as output:
            temp = Path(output.name)  # NamedTemporaryFile is created with owner-only permissions.
            try:
                json.dump({'cookies': cookies, 'origins': origins}, output)
                output.flush()
                temp.replace(destination)
            finally:
                temp.unlink(missing_ok=True)
        await self.close()


login_window = LoginWindow()
