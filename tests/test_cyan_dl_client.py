"""Cyan-DL source: sealed envelope, Amazon link parsing, mapping and download."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from core.cyan_dl import b64url_encode, seal_decode, seal_encode
from core.cyan_dl_client import CyanDlDownloadClient
from core.download_engine import DownloadEngine
from core.downloads.track_hint import hint_from_track, track_hint_context
from core.downloads.track_link import parse_download_link, query_from_track_payload

URL = "https://music.amazon.in/tracks/B07SPVSSMW"
TERMINAL = {"Completed, Succeeded", "Cancelled", "Errored", "Aborted"}


def test_sealed_envelope_roundtrip():
    seal_key = bytes(range(32))
    tail = os.urandom(16 + (seal_key[0] & 63))
    ctx = {
        "v": 1,
        "expires": 1798635242782,
        "publicKey": b64url_encode(b"\x04" + os.urandom(64)),
        "salt": b64url_encode(os.urandom(32)),
        "iv": b64url_encode(os.urandom(60)),
        "packet": b64url_encode(seal_key + tail),
    }
    ciphertext = os.urandom(96)
    token = seal_encode(ctx, seal_key, tail, ciphertext)
    header, decoded = seal_decode(token)
    assert header == ctx
    assert decoded == ciphertext


def test_amazon_track_link_parses_for_cyan_dl():
    link = parse_download_link(URL)
    assert link is not None
    assert link.source == "cyan_dl"
    assert link.kind == "track"
    assert link.entity_id == URL
    # album pages are not wired to the downloader yet
    assert parse_download_link("https://music.amazon.in/albums/B07SNGYBSW") is None


def test_cyan_dl_metadata_builds_search_query():
    raw = {"tags": {"title": "Janavary Nilavee", "artist": "Krishnaraj & Sujatha"}}
    assert query_from_track_payload("cyan_dl", raw) == "Krishnaraj & Sujatha Janavary Nilavee"


def _fake_info():
    manifest = {
        "track_key": "a5dc893ff0831526afc5b477fa240054",
        "cdn_url": "https://example.invalid/audio.mp4",
        "init_range": "0-9",
        "media_ranges": ["10-19"],
    }
    return {
        "track": {"asin": "B07SPVSSMW"},
        "metadata": {
            "tags": {
                "title": "Janavary Nilavee",
                "artist": "Krishnaraj & Sujatha",
                "album": "En Uyir Nee Thaane",
                "album_artist": "Deva",
                "track_number": 1,
                "track_total": 5,
                "asin": "B07SPVSSMW",
            },
            "artwork_candidates": [],
        },
        "stream": {"bit_depth": 16, "sample_rate_hz": 48000, "codec": "flac"},
        "manifest": manifest,
        "region": "IN",
    }


def _client(tmp_path: Path, engine: DownloadEngine, ffmpeg: Path) -> CyanDlDownloadClient:
    client = CyanDlDownloadClient.__new__(CyanDlDownloadClient)
    client.download_path = tmp_path / "downloads"
    client._codec = "flac"
    client._quality = "best"
    client._ffmpeg = str(ffmpeg)
    client._engine = engine
    client._config = None
    client.shutdown_check = None
    return client


def _wait_for(engine: DownloadEngine, download_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = engine.get_record("cyan_dl", download_id)
        if record is not None and record.get("state") in TERMINAL:
            return record
        time.sleep(0.02)
    raise AssertionError(
        f"download {download_id} did not finish; last={engine.get_record('cyan_dl', download_id)}"
    )


def test_search_returns_exact_track_for_pasted_amazon_link(tmp_path, monkeypatch):
    monkeypatch.setattr("core.cyan_dl_client.fetch_track_info", lambda url, **kw: _fake_info())
    client = _client(tmp_path, DownloadEngine(), tmp_path / "ffmpeg")

    tracks, albums = asyncio.run(client.search(URL))

    assert albums == []
    assert len(tracks) == 1
    track = tracks[0]
    assert track.username == "cyan_dl"
    assert track.filename == f"{URL}||Janavary Nilavee||track"
    assert track.quality == "flac"
    assert track.sample_rate == 48000
    assert track.bit_depth == 16
    assert track._source_metadata["track_id"] == URL


def test_download_writes_flac_and_completes_engine_record(tmp_path, monkeypatch):
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.write_text('#!/bin/sh\nfor last; do :; done\nprintf "fLaC" > "$last"\n')
    ffmpeg.chmod(0o755)
    monkeypatch.setattr("core.cyan_dl_client.fetch_track_info", lambda url, **kw: _fake_info())

    def fake_fetch_media(manifest, destination, **kwargs):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"encrypted")
        return destination

    monkeypatch.setattr("core.cyan_dl_client.fetch_media", fake_fetch_media)
    engine = DownloadEngine()
    client = _client(tmp_path, engine, ffmpeg)

    download_id = asyncio.run(
        client.download("cyan_dl", f"{URL}||Janavary Nilavee||track")
    )
    record = _wait_for(engine, download_id)

    assert record["state"] == "Completed, Succeeded"
    assert record["file_path"].endswith("/Janavary Nilavee.flac")
    assert [Path(p).name for p in record["audio_files"]] == ["Janavary Nilavee.flac"]


def test_track_details_builds_metadata_card(tmp_path, monkeypatch):
    monkeypatch.setattr("core.cyan_dl_client.fetch_track_info", lambda url, **kw: _fake_info())
    client = _client(tmp_path, DownloadEngine(), tmp_path / "ffmpeg")

    card = client.get_track_details(URL)

    assert card is not None
    assert card["id"] == "B07SPVSSMW"
    assert card["name"] == "Janavary Nilavee"
    assert card["artists"] == [{"name": "Krishnaraj & Sujatha"}]
    assert card["album"]["name"] == "En Uyir Nee Thaane"
    assert card["external_urls"] == {"amazon": URL}


def test_search_uses_amazon_url_hint_for_text_download_query(tmp_path, monkeypatch):
    monkeypatch.setattr("core.cyan_dl_client.fetch_track_info", lambda url, **kw: _fake_info())
    client = _client(tmp_path, DownloadEngine(), tmp_path / "ffmpeg")

    with track_hint_context({"amazon_url": URL}):
        tracks, albums = asyncio.run(client.search("Krishnaraj Sujatha Janavary Nilavee"))

    assert albums == []
    assert len(tracks) == 1
    assert tracks[0]._source_metadata["track_id"] == URL


def test_hint_from_track_keeps_amazon_track_url():
    hint = hint_from_track({
        "name": "Janavary Nilavee",
        "artists": [{"name": "Krishnaraj & Sujatha"}],
        "external_urls": {"amazon": URL},
    })
    assert hint is not None
    assert hint["amazon_url"] == URL
