"""Lucida download source: search mapping and the CLI download path.

The CLI is faked with a small shell script so the test exercises the real
engine worker (records, terminal states) without lucida.to or FlareSolverr.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from core.download_engine import DownloadEngine
from core.download_plugins.types import AlbumResult, TrackResult
from core.lucida_client import LucidaDownloadClient

TERMINAL = {'Completed, Succeeded', 'Cancelled', 'Errored', 'Aborted'}


def _client(tmp_path: Path, engine: DownloadEngine, binary: Path) -> LucidaDownloadClient:
    client = LucidaDownloadClient.__new__(LucidaDownloadClient)
    client.download_path = tmp_path / 'downloads'
    client._home = tmp_path / 'lucidadl'
    client._flaresolverr = 'http://flaresolverr:8191'
    client._service = 'qobuz'
    client._engine = engine
    client._binary = str(binary)
    client.shutdown_check = None
    return client


def _script(tmp_path: Path, body: str) -> Path:
    path = tmp_path / 'lucida'
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)
    return path


def _wait_for(engine: DownloadEngine, download_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = engine.get_record('lucida', download_id)
        if record is not None and record.get('state') in TERMINAL:
            return record
        time.sleep(0.02)
    raise AssertionError(f'download {download_id} did not finish; last={engine.get_record("lucida", download_id)}')


def test_search_maps_lucida_hits_to_track_and_album_results(tmp_path, monkeypatch):
    async def fake_search(query, limit, service, home, flaresolverr_url, strict=False):
        return [
            {
                'service': 'lucida',
                'kind': 'album',
                'external_id': 'album-1',
                'url': 'https://open.qobuz.com/album/album-1',
                'title': 'Album Title',
                'artist': 'Artist',
                'album': 'Album Title',
                'duration_s': None,
            },
            {
                'service': 'lucida',
                'kind': 'track',
                'external_id': 'track-1',
                'url': 'https://open.qobuz.com/track/track-1',
                'title': 'Track Title',
                'artist': 'Artist',
                'album': 'Album Title',
                'duration_s': 204,
            },
        ]

    monkeypatch.setattr('core.lucida_client.lucida_search', fake_search)
    client = _client(tmp_path, DownloadEngine(), tmp_path / 'unused')

    tracks, albums = asyncio.run(client.search('query'))

    assert len(tracks) == 1 and len(albums) == 1
    assert isinstance(tracks[0], TrackResult)
    assert tracks[0].username == 'lucida'
    assert tracks[0].quality == 'unknown'
    assert tracks[0].duration == 204_000
    assert tracks[0].filename == 'https://open.qobuz.com/track/track-1||Track Title||track'
    assert isinstance(albums[0], AlbumResult)
    assert albums[0].album_title == 'Album Title'
    assert albums[0].dominant_quality == 'unknown'


def test_download_runs_the_cli_and_completes_the_engine_record(tmp_path, monkeypatch):
    monkeypatch.setattr('core.lucida_client.ensure_clearance', lambda *a, **k: True)
    binary = _script(
        tmp_path,
        'out=""; while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2;; *) shift;; esac; done\n'
        'mkdir -p "$out/Artists/A/B" && printf audio > "$out/Artists/A/B/01.flac"\n',
    )
    engine = DownloadEngine()
    client = _client(tmp_path, engine, binary)

    download_id = asyncio.run(
        client.download('lucida', 'https://open.qobuz.com/track/track-1||Title||track')
    )
    record = _wait_for(engine, download_id)

    assert record['state'] == 'Completed, Succeeded'
    assert record['file_path'].endswith('/Artists')
    assert [Path(p).name for p in record['audio_files']] == ['01.flac']


def test_download_reports_cli_stderr_on_failure(tmp_path, monkeypatch):
    monkeypatch.setattr('core.lucida_client.ensure_clearance', lambda *a, **k: True)
    binary = _script(tmp_path, 'echo "Cloudflare not cleared" >&2; exit 1\n')
    engine = DownloadEngine()
    client = _client(tmp_path, engine, binary)

    download_id = asyncio.run(
        client.download('lucida', 'https://open.qobuz.com/track/track-2||Title||track')
    )
    record = _wait_for(engine, download_id)

    assert record['state'] == 'Errored'
    assert 'Cloudflare not cleared' in (record.get('error') or '')


def test_download_without_clearance_spawns_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr('core.lucida_client.ensure_clearance', lambda *a, **k: False)
    marker = tmp_path / 'ran'
    binary = _script(tmp_path, f'touch "{marker}"\n')
    engine = DownloadEngine()
    client = _client(tmp_path, engine, binary)

    download_id = asyncio.run(
        client.download('lucida', 'https://open.qobuz.com/track/track-3||Title||track')
    )
    record = _wait_for(engine, download_id)

    assert record['state'] == 'Errored'
    assert 'clearance' in (record.get('error') or '').lower()
    assert not marker.exists()
