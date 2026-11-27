import datetime

from playwright.sync_api import BrowserContext, sync_playwright
from playwright.sync_api import TimeoutError as BrowserTimeout

from config import config
from core.models import DownloadStatus, UploadStatus
from core.storage import StorageManager
from core.websites import origin, resolve_site


def confirm_listed(context: BrowserContext, list_url: str, title: str) -> bool:
    # Use a separate tab: refreshing the submission page could resubmit its form.
    listing = context.new_page()
    try:
        for _ in range(3):
            response = listing.goto(list_url, wait_until='domcontentloaded', timeout=15000)
            if not response or not response.ok or listing.url.split('?', 1)[0].rstrip('/') != list_url:
                return False
            try:
                listing.get_by_text(title, exact=True).first.wait_for(state='visible', timeout=4000)
                return listing.url.split('?', 1)[0].rstrip('/') == list_url
            except BrowserTimeout:
                continue
        return False
    finally:
        listing.close()


class PodcastUploaderService:
    @staticmethod
    def upload_episode(podcast_id: str, episode_id: str) -> None:
        podcast = StorageManager.get_podcast(podcast_id)
        meta = StorageManager.load_episode_metadata(podcast_id, episode_id)
        if not podcast or not meta:
            return

        stage = 'Preparing upload'
        submit_attempted = False
        try:
            site = resolve_site(podcast.website_id, podcast.target_upload_url)
            if not site:
                raise ValueError('Configure an upload website for this channel first.')
            directory = StorageManager.get_episode_dir(podcast_id, episode_id)
            audio = directory / (meta.local_audio_file or '')
            cover = directory / (meta.local_cover_file or '')
            if meta.download_status != DownloadStatus.DOWNLOADED or not audio.is_file():
                raise ValueError('Download the audio file first.')

            if not site.login_saved:
                raise ValueError('Sign in and save this website’s login in Settings first.')
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=config.playwright_headless)
                context = browser.new_context(storage_state=site.login_file)
                page = context.new_page()
                page.goto(podcast.target_upload_url, wait_until='domcontentloaded')
                for number, step in enumerate(site.steps, 1):
                    stage = f'Step {number} ({step.action})'
                    if origin(page.url) != site.origin:
                        raise ValueError('Page is not on the configured website. Check the URL and login.')
                    element = page.locator('css=' + step.selector)
                    if step.action == 'audio':
                        element.set_input_files(audio)
                    elif step.action == 'cover':
                        if cover.is_file():
                            element.set_input_files(cover)
                    elif step.action == 'subtitles':
                        subtitle_file = directory / 'media.srt'
                        if subtitle_file.is_file():
                            text = subtitle_file.read_text(encoding='utf-8-sig')
                            element.fill(text)
                            if element.input_value() != text:
                                raise ValueError('Subtitle text was not retained in the editor.')
                    elif step.action in ('title', 'description'):
                        element.fill(meta.title if step.action == 'title' else meta.description_text)
                    elif step.action == 'expand':
                        next_field = page.locator('css=' + site.steps[number].selector)
                        if not next_field.is_visible():
                            element.first.click()
                    elif step.action == 'check':
                        element.check()
                    elif step.action == 'uncheck':
                        element.uncheck()
                        if element.is_checked():
                            raise ValueError('Required checkbox is still selected; stopping before submit.')
                    elif step.action in ('wait', 'success'):
                        element.wait_for(state='visible', timeout=120000)
                    elif step.action in ('click', 'submit'):
                        if step.action == 'submit':
                            page.once('dialog', lambda dialog: dialog.accept())
                            submit_attempted = True
                        element.click()
                    else:
                        raise ValueError('Unsupported upload step.')
                if site.steps[-1].action == 'submit' and not confirm_listed(context, site.uploads_list_url, meta.title):
                    raise ValueError('Title not confirmed in the uploads list.')
                browser.close()
            meta.upload_status = UploadStatus.UPLOADED
            meta.uploaded_at = datetime.datetime.now().isoformat()
            meta.upload_error = None
        except Exception as error:
            if submit_attempted:
                meta.upload_status = UploadStatus.NEEDS_REVIEW
                meta.upload_error = 'Submission unconfirmed. Check your uploads before taking further action.'
            else:
                meta.upload_status = UploadStatus.UPLOAD_FAILED
                reason = str(error) if isinstance(error, ValueError) else type(error).__name__
                meta.upload_error = f'{stage}: {reason}. Check the workflow and the website before retrying.'
        StorageManager.save_episode_metadata(podcast_id, meta)
