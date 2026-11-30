# Podcrastinator

Recently I fell in love with [Made by Google Podcast](https://www.youtube.com/playlist?list=PL590L5WQmH8d8QFM4FvihXlU2EBtjdZIp).

I like listening while walking.  
I like transcripts.  
I like being able to tap a sentence and jump back to that exact moment.

What I do not like is manually downloading, sorting, and uploading podcast episodes one by one.

So I made Podcrastinator — a tiny tool that helps me upload one episode at a time, slowly, and listen at my own pace.

---

## 🌟 What it does

Podcrastinator has evolved into a local Web Console built to track, manage, download, and automatically transport RSS podcast episodes into private web platforms that lack public APIs.

- **Manage Subscriptions**: Add and track multiple RSS feeds from a single console.
- **Download Media Locally**: Fetch MP3 files and cover images reliably into a neatly organized folder structure.
- **Automated Web Uploading**: Leverages browser automation (Playwright) to emulate human actions—filling titles, expanding panels, waiting for dynamic uploads, and checking boxes.
- **Track Progress**: A persistent async state machine tracks every episode visually (`Pending`, `Downloading`, `Uploaded`, etc.).

## 🏗 Tech Stack
- **Backend**: FastAPI (Python 3) handling background async tasks.
- **Frontend**: Jinja2 Templates, HTMX (for fast, reactive UI interactions without writing JS), and Pico CSS (for a pure, clean, native-feeling UI).
- **Automation**: Playwright (Python).
- **Storage**: Directory & JSON-based tracking (`metadata.json`). Highly transparent and portable.

## 🚀 Setup & Running

Use Python 3.11.15 (tested) and run the following from the repository root. The console is for one local user and one server process; do not expose it to a network. No `.env`, upload account or browser installation is needed to sync and download.

1. **Install dependencies and start the console**
   ```bash
   python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   python app.py
   ```

2. **Download your first episode**
   Open `http://127.0.0.1:8000`, create a channel with an RSS link and a unique local ID, and leave the upload website blank. Open the channel, choose **Sync Feed**, then **Download** on a new episode. **Local** means the file is ready. If a suggested ID conflicts with an existing folder, choose a different ID; there is no need to move your media.

3. **Optional: configure uploads**
   With the same virtual environment active, run `python -m playwright install chromium` in a second terminal. For FrDic, see the [single-episode upload checklist](docs/frdic-upload.md).

   After starting the console, open **Settings → Add website**. Enter the site's origin (for example `https://my.frdic.com`) and build an ordered workflow using CSS selectors from its upload form. Include an audio-file step and end with **Submit → Wait for success message**. Use a success selector that only becomes visible after a successful submission. Saving a workflow does not execute it.

   In **Edit Config**, choose the website and enter the channel's exact upload page on that origin. Existing channels remain unbound until you choose a website; RSS sync and downloads do not require one. In **Settings → Websites**, click **Sign in** for that website. Complete login in the separate Chromium window, leave it open, then return to Settings and click **Save login**. Login state (cookies and local storage) is stored per site under `data/.auth/websites/`, outside Git; treat these files as credentials. **Saved** means a local copy exists, not that the session is still valid. Use **Sign in again** if it expires or **Clear login** to remove the local copy. Web uploads do not fall back to the legacy shared login.

   After uploading, **Review** means the submission was not confirmed. Check the target website before marking it done or unlocking another upload.

**Backup:** Stop the console and copy `data/` to a private location. Restore it with the console stopped. Do not share the backup: it can include private feed URLs and website login sessions.

## Development checks

Use Python 3.11.15 (the CI version). From the repository root:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.lock
python -m pytest -q tests
```

The `test` CI job runs the same pytest command. After dependency installation the suite runs offline: it uses a local RSS fixture, temporary storage and a simulated upload. No Chromium installation, website login or `.env` is needed for tests.

`requirements-dev.in` includes the runtime requirements and test tools. To refresh the pinned development dependencies intentionally, run `uv pip compile --python-version 3.11.15 --universal --no-header --no-annotate --upgrade requirements-dev.in -o requirements-dev.lock` and rerun the suite.

## 📂 Data Structure
Locally downloaded episodes are kept meticulously clean:
```text
data/
└── podcasts/
    └── [podcast_id]/
        └── episodes/
            └── [episode_id]/
                ├── metadata.json     # The source of truth state tracker
                ├── description.txt
                ├── cover.jpg
                └── media.mp3
```