# Agent Instructions — crossingdawn007/SoulSync

This repository is a **fork** of Nezreka/SoulSync kept in sync by forklift. Everything between the two markers below is generated from `.forklift/registry.yaml`: edit the registry and re-run `forklift render` rather than editing the block. Prose outside the markers is hand-maintained and preserved byte-for-byte.

<!-- GENERATED:FORKLIFT_START -->
<!-- Do not edit this block: `forklift render` regenerates it. The tables come from .forklift/registry.yaml; the situation playbook comes from templates/situations.yaml. -->
## Fork Identity & Remotes
- **Fork remote/branch**: `fork/main`
- **Upstream remote/branch**: `origin/main`
- **Expected fork commits**: `13`

## Fork-Owned Features
These are the paths this fork owns; prefer ours when they conflict with upstream, and register any new fork-owned path in `.forklift/registry.yaml` before relying on it.

| Feature | Description | Owned Paths |
| --- | --- | --- |
| fork-build | Fork-only container image workflow and Dockerfile wiring (ffmpeg + vendored lucidadl). Builds and publishes only from main, and refuses a commit that does not include upstream/main. | `.github/workflows/fork-publish.yml`<br>`Dockerfile` |
| jellyfin-stream | Stream Jellyfin library tracks when their media file is not mounted locally. | `core/jellyfin_client.py`<br>`tests/test_jellyfin_stream_url.py` |
| admin-download-permissions | Allow an admin profile to download tracks. | `core/permissions.py`<br>`tests/test_profile_security_sept24.py` |
| lucidadl-download-source | Vendored lucidadl package and the Lucida download source plugin. | `core/lucida_clearance.py`<br>`core/lucida_client.py`<br>`core/lucida_search.py`<br>`pyproject.toml`<br>`tests/search/test_search_basic.py`<br>`tests/streaming/test_prepare.py`<br>`tests/test_lucida_client.py`<br>`tests/test_lucida_settings.py`<br>`vendor/lucidadl/**` |
| cyan-dl-download-source | Headless native Python cyan_dl Amazon Music download source (sealed envelope + ffmpeg decryption). | `core/acquisition/capabilities.py`<br>`core/cyan_dl.py`<br>`core/cyan_dl_client.py`<br>`core/downloads/track_link.py`<br>`tests/test_cyan_dl_client.py`<br>`tests/test_settings_downloads_sources.py` |
| download-source-wiring | Shared SoulSync wiring (backend registries, source policy, settings, WebUI labels/panels) for the fork's added download sources. | `core/connection_test.py`<br>`core/download_orchestrator.py`<br>`core/download_plugins/registry.py`<br>`core/downloads/candidate_pool.py`<br>`core/downloads/failed_blocklist.py`<br>`core/downloads/live_detail.py`<br>`core/downloads/source_policy.py`<br>`core/downloads/track_hint.py`<br>`core/downloads/validation.py`<br>`core/help/health.py`<br>`core/imports/lossless_check.py`<br>`core/imports/side_effects.py`<br>`core/search/basic.py`<br>`core/search/by_id.py`<br>`core/streaming/prepare.py`<br>`tests/search/test_search_by_id.py`<br>`tests/test_download_plugin_conformance.py`<br>`web_server.py`<br>`webui/src/features/downloads/inspector-columns.tsx`<br>`webui/src/features/downloads/inspector-listen.ts`<br>`webui/src/features/downloads/inspector.ts`<br>`webui/src/features/settings/guard/manifest.json`<br>`webui/src/features/settings/shell.ts`<br>`webui/src/features/settings/tabs/downloads/sources-view.tsx`<br>`webui/src/features/settings/tabs/downloads/words.ts`<br>`webui/src/features/settings/tabs/source-panels.tsx`<br>`webui/src/features/settings/tabs/sources-model.ts`<br>`webui/src/features/settings/tabs/sources.test.tsx`<br>`webui/src/routes/active-downloads/-adl.helpers.ts`<br>`webui/src/routes/dashboard/-dash.services.test.ts`<br>`webui/src/routes/dashboard/-dash.services.ts`<br>`webui/src/routes/library/-ui/interactive-search.tsx`<br>`webui/src/shell/service-switch.ts`<br>`webui/src/shell/track-detail.ts` |
## Feature Semantics

What each feature changes, why, and what a rebase must preserve.

### fork-build
Fork-only container image workflow and Dockerfile wiring (ffmpeg + vendored lucidadl). Builds and publishes only from main, and refuses a commit that does not include upstream/main.
- **Upstream behavior:** Upstream's publish workflow only runs in Nezreka/SoulSync; the fork workflow replaces it for the fork.
- **Invariants:**
  - The fork image is built from main, never from an ad-hoc feature branch.
  - A build fails unless upstream/main is an ancestor of the built commit.
  - Both main and immutable commit-SHA tags are pushed to GHCR.

`.github/workflows/fork-publish.yml` runs on pushes to `main` and on workflow_dispatch.
It checks out full history, fetches Nezreka/SoulSync main, and fails unless that upstream
tip is an ancestor of the built commit. It then builds linux/amd64 and pushes both
`ghcr.io/crossingdawn007/soulsync:<sha>` and `:main`. `Dockerfile` installs ffmpeg and the
vendored lucidadl package.

### jellyfin-stream
Stream Jellyfin library tracks when their media file is not mounted locally.
- **Upstream behavior:** Previously Jellyfin library tracks without mounted media had no stream URL.
- **Test command:** `python3 -m pytest -q`

`core/jellyfin_client.py` builds a Jellyfin stream URL fallback when a library track has no
mounted media file. `tests/test_jellyfin_stream_url.py` pins the URL shape.

### admin-download-permissions
Allow an admin profile to download tracks.
- **Test command:** `python3 -m pytest -q`

`core/permissions.py` grants the download permission to admin profiles.

### lucidadl-download-source
Vendored lucidadl package and the Lucida download source plugin.
- **Upstream behavior:** Adds a new lucida download source and search provider alongside upstream sources.
- **Invariants:**
  - The vendored lucidadl tree stays intact and excluded from ruff.
  - Lucida search results are tagged source='lucida' and settings persist in the lucida section.
  - Lucida installs remain playable through the normal streaming path.
- **Test command:** `python3 -m pytest -q`

Vendored `vendor/lucidadl` plus the `core/lucida_client.py` DownloadSourcePlugin
(`source='lucida'`), clearing/search helpers, and the upstream `pyproject.toml` ruff exclusion
that keeps lint out of the vendored package.

### cyan-dl-download-source
Headless native Python cyan_dl Amazon Music download source (sealed envelope + ffmpeg decryption).
- **Upstream behavior:** Adds a new Amazon Music track download source; upstream had no native cyan_dl source.
- **Invariants:**
  - cyan_dl requires no browser and no credentials; it writes only to SoulSync's local download_path.
  - Amazon track URLs route to cyan_dl while preserving the full URL host.
  - Protocol endpoints/pubkey constants must be updated together when cyan-dl rotates them.
- **Test command:** `python3 -m pytest -q`

`core/cyan_dl.py` implements the cyan-dl sealed P-256 ECDH/HKDF/AES-GCM request and
five-layer response envelope plus range downloads. `core/cyan_dl_client.py` implements the
DownloadSourcePlugin (`source='cyan_dl'`), writing local FLACs via ffmpeg decryption and
tagging. `core/downloads/track_link.py` parses pasted Amazon Music /tracks/<ASIN> URLs and
maps them to cyan_dl.

### download-source-wiring
Shared SoulSync wiring (backend registries, source policy, settings, WebUI labels/panels) for the fork's added download sources.
- **Upstream behavior:** Extends upstream's source enums/policies/UI to include fork-added sources.
- **Invariants:**
  - Both lucida and cyan_dl remain registered across source policy and capability lists.
  - WebUI source settings/panels and guard manifest entries stay in sync with the backend.
  - Running Python conformance and source tests plus WebUI tests covers the shared wiring.
- **Test command:** `python3 -m pytest -q`

Shared upstream files modified to register, route, validate, display, and configure the
fork's download sources (lucida and cyan_dl): plugin registry/capabilities, source policy,
candidate pools, failure blocklists, health/connection tests, lossless checks, import side
effects, search/stream preparation, Flask routes, WebUI source panels/labels/tests and the
settings-guard manifest.


## Verification Commands
- **Typecheck**: `python3 -m compileall -q core web_server.py`
- **Test**: `python3 -m pytest -q`
- **Lint**: `git diff --check`

## Divergences & Intentional Removals
**Divergences (upstream-owned, take upstream):**

None registered.

**Intentional removals (deleted on purpose):**

None registered.

## Fork Maintenance Situations
The person asking for work on this fork describes **what they want**, not how the harness works. Match their request to a situation below, read that procedure, and follow it. Never ask them which command to run, which registry field to fill, or which files a feature owns — that is the procedure's work, not theirs.

| They say something like | What you do | Where the procedure is |
| --- | --- | --- |
| "set this fork up", "make this repo fork-aware", "we are forking this project" | draft the registry, install the harness, and hand back the worklist of what still needs claiming | the `forklift-init` skill |
| "I just added a feature", "make sure my new code survives the next sync" | register the feature so the next rebase cannot drop it | the `forklift-maintain` skill, § *Register a feature* |
| "sync with upstream", "pull in upstream's changes", "rebase onto upstream" | size the conflict surface, rebase, resolve, gate, and push | the `sync-upstream` skill |
| "is the fork healthy", "what drifted", "does the registration still match the code" | audit the registration against the tree and report the findings | the `forklift-doctor` skill |
| "the rebase went wrong", "features got dropped", "the history is too tangled to rebase" | triage the history and rebuild it topically | the `forklift-maintain` skill, § *Rebuilding the history* |
<!-- GENERATED:FORKLIFT_END -->

## Repository Specific Notes

## SoulSync fork rules

- The fork tracks the latest upstream **stable release** via `origin/main` (Nezreka/SoulSync).
  `main` is the only integration branch; feature branches and `fix/oidc-admin-groups` are not
  published. Rebase with `forklift sync` after checking the latest release tag/release page.
- Upstream PR #2903 (OIDC admin-group promotion) is already in 3.7.5; do NOT re-add fork commit
  71e3350 / fix/oidc-admin-promotion.
- Upstream `main` may sit on a release while `release-3.7.x` branches and `dev` advance; target
  `origin/main` for releases unless the user explicitly asks for a dev cut.
- Shared integration files are owned by `download-source-wiring`; source-specific files stay in
  `lucidadl-download-source` and `cyan-dl-download-source`. Keep changes in own files where
  possible; when resolving a conflict in shared wiring, preserve both sources' registrations.
- `fork-publish.yml` intentionally requires `upstream/main` to be an ancestor of HEAD. When
  pushing after a sync, push `fork main`; the helper guard rejects stale builds.
- Never push fork commits to `origin` (Nezreka/SoulSync); push only to `fork`.
