---
name: sync-upstream
description: Rebase crossingdawn007/SoulSync (soulsync-fork) fork/main against Nezreka/SoulSync (soulsync) upstream/main. Handles conflict resolution automatically for trivial cases and escalates semantic conflicts. Read this skill before running forklift sync.
---
<!-- forklift v1 -->

# Sync Upstream (soulsync-fork ← soulsync)

Rebase `fork/main` against `upstream/main` (soulsync). Run `forklift sync` to execute. This skill provides the knowledge you need to resolve conflicts correctly during the rebase.

## Script

```bash
forklift sync
```

Git operations run through the command above. You resolve conflicts using the decision tree below, then signal the script to continue or abort.

## Conflict Walk

Read a conflict from git's three-way index, not from the conflict-marker file: markers hide which side changed what and cannot show what the two sides share.

**Before the rebase starts**, reconcile the branch picture against what the registry claims — this is the macro intent every per-commit decision below serves:

```bash
git diff --stat origin/main...main
```

**Extract the three stages** of each conflicted path into a scratch directory (keep the extension — parsers key on it):

```bash
p=<conflicted-path>; ext=${p##*.}; d=$(mktemp -d)
git ls-files -u -- "$p"                 # which stages actually exist
git show :1:"$p" > "$d/base.$ext"       # common ancestor
git show :2:"$p" > "$d/ours.$ext"       # so-far-rebased series, starting from soulsync
git show :3:"$p" > "$d/theirs.$ext"     # the fork commit being replayed
```

During a rebase the roles swap: `:2:` (ours) is the rebased series, `:3:` (theirs) is your feature commit.

**Missing stages.** For add/add, delete/modify and rename conflicts a stage is absent — `git ls-files -u` lists only the stages git holds. Read an absent stage as an empty file and take the decision tree's semantic branch (escalate); never reconstruct the missing side from marker text.

**Read each side against base:**

```bash
git diff --no-index --color=never "$d/base.$ext" "$d/ours.$ext"    # upstream's change
git diff --no-index --color=never "$d/base.$ext" "$d/theirs.$ext"  # the feature's change
```

`--no-index` exits 1 when the files differ — the normal case, not an error.

**Noise filter.** When `base → ours` differs from base only in whitespace or reformatting, the hunk is a formatter artifact, not a semantic clash: keep the feature's content from `:3:`, skip ESCALATE, and prove it by compiling. When `base → ours` carries a real change to a file listed in § Owned Symbols, it is a MERGE PATH conflict: take upstream's structure and graft the named symbols into it.

**Gate each paused commit.** After resolving one commit's conflicts and before `git rebase --continue`, run the protecting tests of every feature whose owned paths you just touched:

```bash
python3 -m pytest -q <protecting_tests for the touched features>
```

A red test here names the resolution that broke the feature; waiting for the end-of-rebase suite attributes the break to dozens of commits.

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

## Tag Strategy (Remote Backup)

Use `--tag` to create lightweight annotated tags as remote backups of known-working states. These tags are pushed to fork when combined with `--push` and `--follow-tags`.

### Tag format

| Tag | Commit | Created | Purpose |
|-----|--------|---------|---------|
| `sync/base/YYYY-MM-DD` | pre-sync HEAD | Before rebase starts | Rollback point if sync fails or introduces regressions |
| `sync/YYYY-MM-DD` | post-sync HEAD | After rebase + typecheck pass | New known-working state after successful sync |
| `sync/YYYY-MM-DD-N` | — | Collision handling | If multiple syncs land on the same day, `-N` suffix increments |

### Usage

```bash
# Full sync with tags and push
forklift sync --push --tag

# Tags created locally; push separately
forklift sync --tag
# ... later ...
git push fork main --force-with-lease --follow-tags
```

### Why tags instead of just sync-state.json?

- `sync-state.json` lives at `~/.omp/forklift/soulsync-sync-state.json` — lost if the machine is replaced
- Tags on fork survive independently of local state
- Tags survive `git gc` and reflog expiry better than loose refs
- Easy historical diff: `git log --oneline sync/2026-06-01..main`

### Rollback with tags

If a pushed sync introduces regressions:

```bash
# Find the last good pre-sync tag
git tag -l 'sync/base/*' | sort | tail -1
# Reset to it
git reset --hard sync/base/2026-06-01
# Force push the rollback
git push fork main --force-with-lease
```

## Post-Rebase Checklist

After all conflicts are resolved and compilation passes, perform these bookkeeping steps before force-pushing:

- **Converge the commit count and the generated docs in one step.** Run
  ```bash
  forklift sync --rebaseline
  ```
  It records the fork's commit count in `.forklift/registry.yaml`, re-renders every generated
  artifact the registry describes (SKILL.md, `AGENT.md`, the fork-commits table in
  `.forklift/README.md`), and lands them as one atomic commit — the count it records is the value the
  range will have once that commit lands, so `forklift doctor` check 5 passes afterwards.
  Do **not** hand-edit `expected_fork_commit_count` and do **not** re-render into a second
  commit: the count is self-referencing, and a second render leaves the fork doc one behind.
  If you already committed something by hand, run `forklift sync --rebaseline-only` — it
  converges the bookkeeping without fetching or rebasing.
- **Update feature registry.** If new files were added, removed, or moved, update `.forklift/registry.yaml` and re-run the rebaseline above (it re-renders).
- **Update divergence list.** If a previously divergent file is now owned by soulsync-fork, update both lists.

## Feature Stack

These are soulsync-fork-owned files. Conflicts here prefer ours unless upstream's change is semantic.

| Feature | Owned files |
|---------|------------|
| fork-build | `.github/workflows/fork-publish.yml`, `Dockerfile` |
| jellyfin-stream | `core/jellyfin_client.py`, `tests/test_jellyfin_stream_url.py` |
| admin-download-permissions | `core/permissions.py`, `tests/test_profile_security_sept24.py` |
| lucidadl-download-source | `core/lucida_clearance.py`, `core/lucida_client.py`, `core/lucida_search.py`, `pyproject.toml`, `tests/search/test_search_basic.py`, `tests/streaming/test_prepare.py`, `tests/test_lucida_client.py`, `tests/test_lucida_settings.py`, `vendor/lucidadl/**` |
| cyan-dl-download-source | `core/acquisition/capabilities.py`, `core/cyan_dl.py`, `core/cyan_dl_client.py`, `core/downloads/track_link.py`, `tests/test_cyan_dl_client.py`, `tests/test_settings_downloads_sources.py` |
| download-source-wiring | `core/connection_test.py`, `core/download_orchestrator.py`, `core/download_plugins/registry.py`, `core/downloads/candidate_pool.py`, `core/downloads/failed_blocklist.py`, `core/downloads/live_detail.py`, `core/downloads/source_policy.py`, `core/downloads/track_hint.py`, `core/downloads/validation.py`, `core/help/health.py`, `core/imports/lossless_check.py`, `core/imports/side_effects.py`, `core/search/basic.py`, `core/search/by_id.py`, `core/streaming/prepare.py`, `tests/search/test_search_by_id.py`, `tests/test_download_plugin_conformance.py`, `web_server.py`, `webui/src/features/downloads/inspector-columns.tsx`, `webui/src/features/downloads/inspector-listen.ts`, `webui/src/features/downloads/inspector.ts`, `webui/src/features/settings/guard/manifest.json`, `webui/src/features/settings/shell.ts`, `webui/src/features/settings/tabs/downloads/sources-view.tsx`, `webui/src/features/settings/tabs/downloads/words.ts`, `webui/src/features/settings/tabs/source-panels.tsx`, `webui/src/features/settings/tabs/sources-model.ts`, `webui/src/features/settings/tabs/sources.test.tsx`, `webui/src/routes/active-downloads/-adl.helpers.ts`, `webui/src/routes/dashboard/-dash.services.test.ts`, `webui/src/routes/dashboard/-dash.services.ts`, `webui/src/routes/library/-ui/interactive-search.tsx`, `webui/src/shell/service-switch.ts`, `webui/src/shell/track-detail.ts` |

> **Note:** The § Owned Symbols table below is generally more current than this § Feature Stack, because new shared-file symbols are registered immediately while high-level feature rows may lag. After any feature merge, audit both tables.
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

## Owned Symbols in Shared Files

When a conflict occurs in a file shared with upstream, the Feature Stack tells you "prefer ours"
but doesn't tell you *which lines are ours*. This section lists the exact symbols each feature
owns inside shared files.

## Upstream Divergences (take upstream)

These soulsync files exist but soulsync-fork intentionally doesn't override them. Always take upstream:

> **WARNING:** The divergence list exists because these files are considered upstream-owned. If you add an soulsync-fork feature that modifies one of these files, the feature will be silently lost on the next sync (the decision tree will "prefer upstream"). You must either:
> 1. Move the feature out of these files, or
> 2. Add the file to the Feature Stack registry and change the divergence list entry to note the dual ownership.

## Obsoleted Fixes

No upstream-obsoleted fixes are currently tracked.

## Intentional Removals (deleted vs upstream)

These upstream paths are intentionally absent from soulsync-fork. `forklift sync --verify` fails if any other upstream file goes missing.

None registered.

## Escalation Format

When escalating, output exactly:

```
ESCALATE
file: <path>
reason: <one sentence: what upstream changed and which soulsync-fork feature it affects>
upstream: <brief description of upstream's version>
ours: <brief description of soulsync-fork's version>
question: adapt our feature to upstream's change, or drop the upstream change?
```

## Sync Options

`forklift sync` supports additional flags beyond the basic rebase:

| Flag | Behavior |
|------|----------|
| `--push` | Push fork/main after successful rebase |
| `--dry-run` | Preview-only: shows what would happen without modifying `main` |
| `--continue` | Resume a previously started rebase (run checks, push) |
| `--verify` | Run post-rebase verification suite (conflict markers, symbols, typecheck) |
| `--rebaseline` | After the rebase: record the fork's commit count, re-render the generated artifacts and land them as one atomic commit (the bookkeeping an agent used to do by hand) |
| `--rebaseline-only` | Converge the commit count and the generated artifacts on their own — never fetches, never rebases |
| `--tag` | Create lightweight tags for pre-sync and post-sync commits as remote backups (pushed with `--follow-tags` when `--push` is also set) |

## After Resolution

Once all conflicts are resolved:

- **Verify no conflict markers remain:**
  ```bash
  git grep -n '<<<<<<<'
  ```

- **Run the type check (not just lint):**
  ```bash
  python3 -m compileall -q core web_server.py
  ```
  This catches structural breakage (truncated objects, orphaned references) that lint misses. Ignore pre-existing errors in dependency directories or upstream-owned files.

- **Run the full verification suite — this is the check that matters:**
  ```bash
  forklift sync --verify
  ```
  It gates on exit code and covers, in order: conflict markers, symbol health,
  commit survival, protecting tests (feature behavioral contracts), **feature
  coverage** (every behavioral feature names a `protecting_tests` entry),
  **import liveness** (every owned source has at least one importer), footprint,
  type check, and the deletion audit.

  Import liveness is the check that catches a feature whose files are present and
  registered but whose wiring was dropped: nothing imports it, so its own file
  still greps fine while the capability is dead.

- **Verify soulsync-fork-owned symbols survive:** prefer `forklift sync --verify`'s
  symbol-health step over ad-hoc greps; the § Owned Symbols table is partly
  auto-derived and its entries are local variable names, so a hand grep against it
  proves nothing about a feature's reachability.

- **Verify no commits were silently dropped:**
  ```bash
  git rev-list --count origin/main..main
  ```
  Compare against `expected_fork_commit_count` in the registry. Treat a moved
  number as a *symptom only*: it names no feature. When it moves, use the
  per-feature coverage and liveness results to find which capability actually
  stopped running.

- Verify `git merge-base --is-ancestor origin/main main` and that `main` is still based on the
  latest stable release (`git ls-remote --tags origin | sort -V | tail`).
- Run the Python source/conformance tests and WebUI settings/dashboard tests before pushing
  `fork main`; then update the arr-stack SoulSync chart digest in PR #102 (or a follow-up PR)
  after the fork-publish workflow succeeds.

- **Update .forklift/README.md § Last Sync Point.**

- **Push:**
  ```bash
  git push fork main --force-with-lease
  ```
  If the push fails with `remote: fatal: did not receive expected object <sha>`,
  see § Push Failure: Fork-Network Missing Objects below.

## Pre-Rebase Registry Validation

`forklift sync` validates every file touched by fork commits against the registry *before* starting the rebase. If any file is unregistered (not in features or divergences), the script aborts:

```
ERROR: Unregistered file in fork commit <sha>: <path>
  This file is not in the registry's § features or § divergences.
  Add it to the registry, then regenerate SKILL.md and re-run.
```

This prevents silent loss of features on the next sync.

## Post-Rebase Automated Verification

Run `forklift sync --verify` after a completed rebase to run the full verification suite:

| Check | Method | Fail behavior |
|-------|--------|---------------|
| Conflict markers | `git grep -n '<<<<<<<' -- 'core/**/*.py' 'tests/**/*.py' 'web_server.py' 'webui/src/**/*.ts' 'webui/src/**/*.tsx' 'webui/src/**/*.json' 'Dockerfile' '.github/workflows/*.yml'` | Hard fail |
| Symbol health | `grep` each soulsync-fork-owned symbol from § Owned Symbols | Report PASS/MISSING |
| Commit survival | `git rev-list --count origin/main..main` | Report expected vs actual |
| Protecting tests | `python3 -m pytest -q <protecting_tests>` per registered file | Hard fail |
| Feature coverage | every behavioral feature declares `protecting_tests` | Hard fail |
| Import liveness | owned sources resolved against parsed import specifiers | Hard fail |
| Type check | `python3 -m compileall -q core web_server.py` | Report pass/fail |

Output is a structured JSON block plus human-readable summary.

## Push Failure: Fork-Network Missing Objects

**Symptom:**
```
remote: fatal: did not receive expected object 2a0da9f7653a83fa51b38b36436aea2eb3dc7fe8
error: remote unpack failed: index-pack failed
```

**Root cause:** GitHub fork networks share an object database between the parent repo
and the fork. During push negotiation,
the fork advertises objects it can see through the alternate as `have`, so the client
builds a thin pack with deltas against those bases. But when `receive-pack` runs
server-side it looks up the bases in the *fork's own* object DB (which doesn't see
through the alternate during writes) and finds them missing → unpack failure.

Typically triggered after the parent repo is repacked, force-pushed, or GC'd in a way
that orphans objects from the fork's view but leaves stale `have` advertisements.

**Fix:** push each missing object as a temporary ref on fork, forcing the fork to
copy it into its own object database. Loop until the target push succeeds, then delete
the temp refs.

```bash
for i in $(seq 1 15); do
  out=$(git push fork main --force-with-lease 2>&1)
  missing=$(echo "$out" | grep -oE 'expected object [0-9a-f]{40}' | awk '{print $3}' | head -1)
  [ -z "$missing" ] && { echo "$out" | tail -3; break; }
  echo "Pinning missing object: $missing"
  git fetch origin "$missing" 2>&1 | tail -1
  git push fork "$missing:refs/heads/_owns_${missing:0:8}" 2>&1 | tail -1
done

# Cleanup
refs=$(git ls-remote fork '_owns_*' | awk '{print $2}' | sed 's|refs/heads/||')
[ -n "$refs" ] && git push fork --delete $refs
```

Each iteration unblocks one delta base. Three to five iterations is typical for a
multi-week sync gap; sometimes only one. The temporary `_owns_<sha8>` branches are
harmless if forgotten but should be deleted when the push completes.

## Rollback

If the rebase introduces regressions, `forklift sync` records the pre-sync HEAD in `~/.omp/forklift/soulsync-sync-state.json` before touching git.

**Automatic revert (recommended):**
```bash
forklift sync --revert
```
This resets `fork/main` to the exact pre-sync commit without touching the reflog.
It only works if the last sync was not yet marked `completed`; completed syncs must be reverted manually to avoid accidentally discarding upstream changes.

**Check sync history:**
```bash
forklift sync --status
```
Shows the last sync attempt, pre-sync HEAD, upstream base, and last 5 log entries from `~/.omp/forklift/soulsync-sync-log.jsonl`.

**Manual fallback:**
```bash
git rebase --abort          # during rebase
git reset --hard ORIG_HEAD  # after a bad rebase completed (if you didn't push)
git push fork main --force-with-lease
```

The append-only log at `~/.omp/forklift/soulsync-sync-log.jsonl` records every attempt, so you can correlate regression patterns with specific upstream bases.
