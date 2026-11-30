# Changelog

## 0.1.0 — first source release

- Manage RSS subscriptions locally, preview Radio France shows, and download audio and publisher-provided timed subtitles without an upload account.
- Optionally publish one episode at a time using a saved website workflow. Interrupted or unconfirmed submissions require manual review before retrying.
- Channel creation and renaming reject conflicting media directories. URL-shaped episode identifiers work with download, upload and status controls without changing stored media paths.
- Manual sync distinguishes failures from a feed with no new episodes. Console controls load locally rather than from a CDN.

**Verification:** 18 offline regression tests passed. Installation, RSS sync and download were checked with a local test feed in a fresh Python 3.11.15 environment. A live upload to a third-party website was not revalidated for this release.

**Scope:** single user, single process, localhost only. Finder integration requires macOS. Upload workflows depend on the target site's current form and a valid login. See [setup and backups](Readme.md#-setup--running).
