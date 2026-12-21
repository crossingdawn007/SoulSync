"""Lucida download source: in-process search + the vendored ``lucida`` CLI.

lucida.to is searched through lucidadl's client (see
:mod:`core.lucida_search`) and downloaded by shelling out to the ``lucida``
console script installed from the vendored package. Cloudflare clearance is
minted by FlareSolverr (:mod:`core.lucida_clearance`), never by a browser here.

Status is reported through the download engine records, exactly like the
Deezer client, so the orchestrator's generic status / cancel / cleanup paths
work unchanged.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from core.download_plugins.base import DownloadSourcePlugin
from core.download_plugins.types import AlbumResult, DownloadStatus, TrackResult
from core.lucida_clearance import ensure_clearance
from core.lucida_search import search as lucida_search
from utils.logging_config import get_logger

logger = get_logger("lucida_download")

#: Extensions the CLI may leave under the staging dir (organize mode).
_AUDIO_SUFFIXES = {
    '.flac', '.mp3', '.m4a', '.aac', '.ogg', '.opus', '.wav', '.aiff', '.alac',
}


class LucidaDownloadClient(DownloadSourcePlugin):
    """Download source backed by the vendored lucidadl CLI."""

    def __init__(self, download_path: str = None):
        from core.settings import config_manager

        self._config = config_manager
        self.download_path = Path(
            download_path
            or config_manager.get('soulseek.download_path', './downloads')
        )
        self._home = Path(config_manager.get('lucida.home', '/app/data/lucidadl'))
        self._flaresolverr = config_manager.get('lucida.flaresolverr_url', '')
        self._service = config_manager.get('lucida.service', 'qobuz')

        # Engine reference is populated by the orchestrator at registration.
        self._engine = None
        self._binary = shutil.which('lucida') or 'lucida'
        self.shutdown_check = None

        logger.info(
            "Lucida download client initialized (download path: %s, home: %s)",
            self.download_path,
            self._home,
        )

    # ─── Configuration / lifecycle ──────────────────────────────

    def reload_settings(self) -> None:
        """Re-read cached config after a Settings save (orchestrator loop)."""
        self.download_path = Path(self._config.get('soulseek.download_path', './downloads'))
        self._home = Path(self._config.get('lucida.home', '/app/data/lucidadl'))
        self._flaresolverr = self._config.get('lucida.flaresolverr_url', '')
        self._service = self._config.get('lucida.service', 'qobuz')
        self._binary = shutil.which('lucida') or 'lucida'

    def is_configured(self) -> bool:
        return bool(self._flaresolverr)

    def check_connection_sync(self) -> bool:
        """Probe FlareSolverr: it is the only remote dependency we can test
        cheaply, and without it every lucida request fails anyway."""
        if not self._flaresolverr:
            return False
        try:
            import httpx

            with httpx.Client(timeout=10) as client:
                response = client.post(
                    self._flaresolverr.rstrip('/') + '/v1',
                    json={'cmd': 'sessions.list'},
                )
            return response.status_code == 200
        except Exception:  # noqa: BLE001 - an unreachable probe is False, not an error
            return False

    async def check_connection(self) -> bool:
        from core.async_utils import run_blocking

        return await run_blocking(self.check_connection_sync)

    # ─── Search ─────────────────────────────────────────────────

    async def search(
        self, query: str, timeout: int = None, progress_callback=None
    ) -> Tuple[List[TrackResult], List[AlbumResult]]:
        hits = await lucida_search(
            query, 20, self._service, self._home, self._flaresolverr
        )

        tracks: List[TrackResult] = []
        albums: List[AlbumResult] = []
        for hit in hits:
            url = hit.get('url') or ''
            if not url:
                continue
            title = hit.get('title') or ''
            artist = hit.get('artist') or None
            album = hit.get('album') or None
            if hit.get('kind') == 'album':
                albums.append(
                    AlbumResult(
                        username='lucida',
                        album_path=f"{url}||{album or title}",
                        album_title=album or title,
                        artist=artist,
                        track_count=0,
                        total_size=0,
                        tracks=[],
                        # lucida search reports no codec/bitrate; over-claiming
                        # is what the quality guard exists to catch.
                        dominant_quality='unknown',
                    )
                )
            else:
                duration_s = hit.get('duration_s')
                tracks.append(
                    TrackResult(
                        username='lucida',
                        filename=f"{url}||{title}||track",
                        size=0,
                        bitrate=None,
                        duration=(duration_s * 1000 if duration_s else None),
                        quality='unknown',
                        free_upload_slots=0,
                        upload_speed=0,
                        queue_length=0,
                        artist=artist,
                        title=title or None,
                        album=album,
                    )
                )
        return tracks, albums

    # ─── Download ──────────────────────────────────────────────

    def set_engine(self, engine) -> None:
        """The download engine hands itself over at registration."""
        self._engine = engine

    async def download(
        self, username: str, filename: str, file_size: int = 0
    ) -> Optional[str]:
        """Start a download. Returns the engine download id immediately."""
        parts = filename.split('||')
        url = parts[0]
        title = parts[1] if len(parts) > 1 else ''
        kind = parts[2] if len(parts) > 2 and parts[2] else 'track'

        if self._engine is None:
            # Raise rather than return None so the orchestrator's
            # download_with_fallback surfaces a real warning and tries the
            # next source.
            raise RuntimeError("Lucida client has no engine reference - cannot dispatch download")

        return self._engine.worker.dispatch(
            source_name='lucida',
            target_id=url,
            display_name=title or url,
            original_filename=filename,
            impl_callable=self._download_sync,
            extra_record_fields={
                'url': url,
                'kind': kind,
                'size': file_size,
                'error': None,
            },
            thread_name=f'lucida-dl-{kind}',
        )

    def _download_sync(self, download_id: str, url: str, display_name: str) -> Optional[str]:
        """Run the CLI into a staging dir and publish the audio paths."""
        record = self._engine.get_record('lucida', download_id) if self._engine else None
        kind = (record or {}).get('kind', 'track')

        if not ensure_clearance(self._home, self._flaresolverr):
            self._set_error(
                download_id,
                'lucida: no Cloudflare clearance (FlareSolverr unreachable or '
                'it returned no cf_clearance cookie)',
            )
            return None

        staging = self.download_path / 'lucida' / download_id
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)

        env = dict(os.environ)
        env['LUCIDADL_HOME'] = str(self._home)
        env.pop('DISPLAY', None)

        proc = subprocess.Popen(
            [self._binary, kind, url, '-o', str(staging), '--organize', '-j', '1'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        )

        # communicate(), not wait(): the CLI writes progress to stderr, and an
        # unread pipe would deadlock a long download once it fills.
        progress_set = False
        stdout = stderr = ''
        while True:
            try:
                stdout, stderr = proc.communicate(timeout=5)
                break
            except subprocess.TimeoutExpired:
                if not progress_set:
                    if self._engine is not None:
                        self._engine.update_record('lucida', download_id, {'progress': 50})
                    progress_set = True
                if self._is_cancelled(download_id):
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        proc.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        proc.kill()
                        proc.communicate()
                    # The worker keeps the record's Cancelled state.
                    return None

        rc = proc.returncode
        if rc != 0:
            tail = (stderr or stdout or '').strip()[:600]
            self._set_error(download_id, f'lucida {kind} failed ({rc}): {tail}')
            return None

        files = sorted(
            path
            for path in staging.rglob('*')
            if path.is_file() and path.suffix.lower() in _AUDIO_SUFFIXES
        )
        if not files:
            self._set_error(download_id, 'lucida reported success but wrote no audio')
            return None

        artists_dir = staging / 'Artists'
        # A track is what the player streams: its file_path must be the audio
        # file, not the organised folder. Albums keep the folder so the
        # importer sees the whole release.
        if kind == 'album' and artists_dir.is_dir():
            result = str(artists_dir)
        else:
            result = str(files[0])
        if self._engine is not None:
            self._engine.update_record(
                'lucida',
                download_id,
                {
                    'file_path': result,
                    'audio_files': [str(path) for path in files],
                    'progress': 100,
                },
            )
        return result

    # ─── Engine record helpers ─────────────────────────────────

    def _set_error(self, download_id: str, message: str) -> None:
        """Set the engine record's `error` slot. No-op without a record."""
        if self._engine is None:
            return
        self._engine.update_record('lucida', download_id, {'error': message})

    def _is_cancelled(self, download_id: str) -> bool:
        if self._engine is None:
            return False
        record = self._engine.get_record('lucida', download_id)
        return record is not None and record.get('state') == 'Cancelled'

    def _record_to_status(self, record: dict) -> DownloadStatus:
        return DownloadStatus(
            id=record['id'],
            filename=record['filename'],
            username=record['username'],
            state=record['state'],
            progress=record['progress'],
            size=record.get('size', 0),
            transferred=record.get('transferred', 0),
            speed=record.get('speed', 0),
            file_path=record.get('file_path'),
            error=record.get('error'),
        )

    async def get_all_downloads(self) -> List[DownloadStatus]:
        if self._engine is None:
            return []
        return [
            self._record_to_status(record)
            for record in self._engine.iter_records_for_source('lucida')
        ]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        if self._engine is None:
            return None
        record = self._engine.get_record('lucida', download_id)
        return self._record_to_status(record) if record is not None else None

    async def cancel_download(
        self, download_id: str, username: str = None, remove: bool = False
    ) -> bool:
        if self._engine is None:
            return False
        if self._engine.get_record('lucida', download_id) is None:
            return False
        self._engine.update_record('lucida', download_id, {'state': 'Cancelled'})
        if remove:
            self._engine.remove_record('lucida', download_id)
        return True

    async def clear_all_completed_downloads(self) -> bool:
        if self._engine is None:
            return True
        terminal = {'Completed, Succeeded', 'Cancelled', 'Errored', 'Aborted'}
        for record in list(self._engine.iter_records_for_source('lucida')):
            if record.get('state') in terminal:
                self._engine.remove_record('lucida', record['id'])
        return True
