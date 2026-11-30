from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from playwright.async_api import Error as BrowserError

from core.websites import ACTIONS, Step, Website, origin, save_site, websites
from services.site_login import login_window

router = APIRouter(prefix='/settings/websites')
views = Jinja2Templates(directory='templates')


@router.get('')
async def list_sites(request: Request):
    return views.TemplateResponse(request, 'websites.html', {'sites': websites(), 'active': login_window.site_id})


@router.post('/{key}/login/{action}')
async def manage_login(request: Request, key: str, action: str):
    if (request.url.hostname not in ('localhost', '127.0.0.1', '::1')
            or request.headers.get('origin') != str(request.base_url).rstrip('/')):
        raise HTTPException(403, 'Use Settings on the local app to manage logins.')
    site = next((s for s in websites() if s.id == key), None)
    if not site or action not in ('start', 'save', 'cancel', 'clear'):
        raise HTTPException(404, 'Website or login action not found.')
    async with login_window.lock:
        try:
            if action == 'start':
                await login_window.start(site)
            elif action == 'save':
                await login_window.save(site)
            else:
                if login_window.site_id == site.id:
                    await login_window.close()
                if action == 'clear':
                    site.login_file.unlink(missing_ok=True)
        except (ValueError, BrowserError, OSError) as error:
            message = str(error) if isinstance(error, ValueError) else 'Could not complete this action. Check Chromium is installed and try again.'
            return views.TemplateResponse(request, 'websites.html', {
                'sites': websites(), 'active': login_window.site_id, 'login_error': message,
            }, status_code=400)
    return RedirectResponse('/settings/websites', status_code=303)


@router.get('/{key}')
async def edit_site(request: Request, key: str):
    site = next((s for s in websites() if s.id == key), None)
    if key != 'new' and not site:
        raise HTTPException(404, 'Website not found')
    draft = site or Website(id='', name='', origin='', steps=[Step(action=a, selector='') for a in ('audio', 'title', 'submit', 'success')])
    return views.TemplateResponse(request, 'website_form.html', {'site': draft, 'actions': ACTIONS})


@router.post('/{key}')
async def save_website(request: Request, key: str):
    existing = next((s for s in websites() if s.id == key), None)
    if key != 'new' and not existing:
        raise HTTPException(404, 'Website not found')
    form = await request.form()
    kinds = [str(v) for v in form.getlist('action')]
    selectors = [str(v).strip() for v in form.getlist('selector')]
    site = Website(id=existing.id if existing else '', name=str(form.get('name', '')).strip(),
                   origin=str(form.get('origin', '')).strip(),
                   steps=[Step(action=a, selector=s) for a, s in zip(kinds, selectors, strict=False)])
    error = ''
    if not site.name or not origin(site.origin):
        error = 'Enter a name and a valid website URL.'
    elif existing and origin(site.origin) != existing.origin:
        error = 'Create a separate website for a different origin.'
    elif len(kinds) != len(selectors):
        error = 'Choose an action and a CSS selector for every step.'
    else:
        error = site.workflow_error
    if error:
        return views.TemplateResponse(request, 'website_form.html', {'site': site, 'actions': ACTIONS, 'error': error}, status_code=422)
    site.origin = origin(site.origin)
    site.id = site.id or uuid4().hex
    save_site(site)
    return RedirectResponse('/settings/websites', status_code=303)
