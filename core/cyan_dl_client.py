"""Cyan-DL download source: Amazon Music via cyan-dl.pages.dev, no browser.

The wire protocol lives in :mod:`core.cyan_dl`: the site's ECDH/HKDF/AES-GCM
sealed envelopes are reproduced in Python, media ranges are fetched directly
from CloudFront, and native ``ffmpeg -decryption_key`` turns the CENC MP4 into
FLAC with the site's tags and cover art.

Status is reported through the download engine records, the same way the
Lucida and Deezer clients do, so the orchestrator's status/cancel/cleanup paths
work unchanged.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any, List, Optional, Tuple

import requests

from core.async_utils import run_blocking
from core.cyan_dl import (
    BASE_URL,
    CyanDlError,
    DownloadCancelled,
    USER_AGENT,
    fetch_media,
    fetch_track_info,
    manifest_audio_size,
)
from core.download_plugins.base import DownloadSourcePlugin
from core.download_plugins.types import AlbumResult, DownloadStatus, TrackResult
from core.quality.model import AudioQuality
from utils.logging_config import get_logger

logger = get_logger("cyan_dl_download")

_SOURCE = "cyan_dl"
_SAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_ARTWORK_MAX_BYTES = 15 * 1024 * 1024


def _safe_filename(text: str, fallback: str = "track") -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", str(text or "")).strip(" .")
    return cleaned[:180] or fallback


def _metadata_args(metadata: dict[str, Any]) -> list[str]:
    tags = metadata.get("tags") if isinstance(metadata, dict) else {}
    tags = tags if isinstance(tags, dict) else {}
    songwriters = tags.get("songwriters")
    if isinstance(songwriters, list):
        composer = ";".join(str(x) for x in songwriters if x)
    else:
        composer = tags.get("composer") or ""
    values = [
        ("TITLE", tags.get("title")),
        ("ARTIST", tags.get("artist")),
        ("ALBUM", tags.get("album")),
        ("album_artist", tags.get("album_artist")),
        ("track", tags.get("track_number")),
        ("TRACKTOTAL", tags.get("track_total")),
        ("disc", tags.get("disc_number")),
        ("DISCTOTAL", tags.get("disc_total")),
        ("DATE", tags.get("date")),
        ("YEAR", tags.get("year")),
        ("ASIN", tags.get("asin")),
        ("ALBUMASIN", tags.get("album_asin")),
        ("GENRE", tags.get("genre")),
        ("ISRC", tags.get("isrc")),
        ("LANGUAGE", tags.get("language")),
        ("COMPOSER", composer),
        ("LABEL", tags.get("label")),
        ("COPYRIGHT", tags.get("copyright")),
        ("ITUNESADVISORY", "1" if tags.get("explicit") else "0"),
    ]
    args: list[str] = []
    for key, value in values:
        if value is None or str(value) == "":
            continue
        args += ["-metadata", f"{key}={value}"]
    return args


class CyanDlDownloadClient(DownloadSourcePlugin):
    """Download source backed by the headless cyan-dl protocol."""

    def __init__(self, download_path: str = None):
        from core.settings import config_manager

        self._config = config_manager
        self.download_path = Path(
            download_path
            or config_manager.get("soulseek.download_path", "./downloads")
        )
        self._codec = str(config_manager.get("cyan_dl.codec", "flac") or "flac")
        self._quality = str(config_manager.get("cyan_dl.quality", "best") or "best")
        self._ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        self._engine = None
        self.shutdown_check = None
        logger.info(
            "Cyan-DL download client initialized (download path: %s, codec: %s, quality: %s)",
            self.download_path,
            self._codec,
            self._quality,
        )

    # ─── Configuration / lifecycle ──────────────────────────────

    def reload_settings(self) -> None:
        self.download_path = Path(
            self._config.get("soulseek.download_path", "./downloads")
        )
        self._codec = str(self._config.get("cyan_dl.codec", "flac") or "flac")
        self._quality = str(self._config.get("cyan_dl.quality", "best") or "best")
        self._ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    def is_configured(self) -> bool:
        # cyan-dl needs no account or cookie; only the public site.
        return True

    def check_connection_sync(self) -> bool:
        try:
            resp = requests.get(
                f"{BASE_URL}/version.json",
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                timeout=10,
            )
            return resp.status_code == 200 and bool(resp.json().get("id"))
        except Exception:  # noqa: BLE001 - an unreachable probe is False, not an error
            return False

    async def check_connection(self) -> bool:
        return await run_blocking(self.check_connection_sync)

    # ─── Search / link resolution ───────────────────────────────

    def _fetch_info(self, url: str) -> dict[str, Any]:
        return fetch_track_info(
            url, codec=self._codec or "flac", quality=self._quality or "best"
        )

    def _result_from_info(self, url: str, info: dict[str, Any]) -> TrackResult:
        metadata = info.get("metadata") or {}
        tags = metadata.get("tags") if isinstance(metadata, dict) else {}
        tags = tags if isinstance(tags, dict) else {}
        stream = info.get("stream") or {}
        codec = str(stream.get("codec") or "flac").lower()
        title = str(tags.get("title") or "").strip()
        artist = str(tags.get("artist") or "").strip() or None
        album = str(tags.get("album") or "").strip() or None
        result = TrackResult(
            username=_SOURCE,
            filename=f"{url}||{title or url}||track",
            size=0,
            bitrate=None,
            duration=None,
            quality=codec,
            free_upload_slots=999,
            upload_speed=999_999,
            queue_length=0,
            artist=artist,
            title=title or None,
            album=album,
            track_number=tags.get("track_number"),
            _source_metadata={
                "track_id": url,
                "asin": tags.get("asin") or (info.get("track") or {}).get("asin"),
                "album_asin": tags.get("album_asin"),
                "isrc": tags.get("isrc"),
                "codec": codec,
                "bit_depth": stream.get("bit_depth"),
                "sample_rate": stream.get("sample_rate_hz"),
            },
        )
        result.set_quality(
            AudioQuality(
                format=codec,
                sample_rate=stream.get("sample_rate_hz"),
                bit_depth=stream.get("bit_depth"),
            )
        )
        return result

    def get_track(self, raw_ref: str) -> Optional[dict[str, Any]]:
        """Track metadata for a pasted Amazon link (used by track_link)."""
        info = self._fetch_info(str(raw_ref))
        metadata = info.get("metadata")
        return metadata if isinstance(metadata, dict) else None

    def get_track_details(self, raw_ref: str) -> Optional[dict[str, Any]]:
        """Spotify-shaped track metadata for the enhanced-search link resolver.

        Amazon's metadata client cannot resolve every regional track ASIN; the
        cyan-dl archive response already carries the same tags and artwork the
        downloader uses, so the search page can show the exact Amazon track.
        """
        url = str(raw_ref)
        try:
            info = self._fetch_info(url)
        except Exception as exc:  # noqa: BLE001 - a bad link is an empty lookup
            logger.debug("Cyan-DL track details failed for %s: %s", url, exc)
            return None
        metadata = info.get("metadata") if isinstance(info.get("metadata"), dict) else {}
        tags = metadata.get("tags") if isinstance(metadata.get("tags"), dict) else {}
        track = info.get("track") if isinstance(info.get("track"), dict) else {}
        stream = info.get("stream") if isinstance(info.get("stream"), dict) else {}
        title = str(tags.get("title") or "").strip()
        if not title:
            return None
        artwork = metadata.get("artwork_candidates")
        image_url = next(
            (
                candidate
                for candidate in (artwork if isinstance(artwork, list) else [])
                if isinstance(candidate, str) and candidate.startswith("https://")
            ),
            "",
        )
        asin = str(tags.get("asin") or track.get("asin") or "").strip()
        album_name = str(tags.get("album") or "").strip()
        release_date = str(tags.get("date") or tags.get("year") or "").strip()
        return {
            "id": asin,
            "name": title,
            "artists": [{"name": str(tags.get("artist") or "").strip()}],
            "album": {
                "id": str(tags.get("album_asin") or "").strip(),
                "name": album_name,
                "images": [{"url": image_url}] if image_url else [],
                "release_date": release_date,
                "total_tracks": int(tags.get("track_total") or 0),
            },
            "duration_ms": int(stream.get("duration_ms") or 0),
            "external_urls": {"amazon": url},
            "track_number": tags.get("track_number"),
            "disc_number": tags.get("disc_number"),
            "isrc": tags.get("isrc"),
            "image_url": image_url,
            "raw_data": {
                "codec": stream.get("codec"),
                "bit_depth": stream.get("bit_depth"),
                "sample_rate": stream.get("sample_rate_hz"),
            },
        }

    def get_track_result(self, raw_ref: str) -> Optional[TrackResult]:
        url = str(raw_ref)
        info = self._fetch_info(url)
        return self._result_from_info(url, info)

    async def search(
        self, query: str, timeout: int = None, progress_callback=None
    ) -> Tuple[List[TrackResult], List[AlbumResult]]:
        from core.downloads.track_hint import current_track_hint
        from core.downloads.track_link import parse_download_link

        link = parse_download_link(query)
        if link is None:
            hint = current_track_hint() or {}
            hint_url = hint.get("amazon_url") if isinstance(hint, dict) else None
            link = parse_download_link(hint_url) if isinstance(hint_url, str) else None
        if not link or link.source != _SOURCE or link.kind != "track":
            return [], []
        try:
            result = await run_blocking(self.get_track_result, link.entity_id)
        except Exception as exc:  # noqa: BLE001 - a bad link is an empty search
            logger.warning("Cyan-DL link resolution failed for %s: %s", query, exc)
            return [], []
        return ([result], []) if result else ([], [])

    # ─── Download ──────────────────────────────────────────────

    def set_engine(self, engine) -> None:
        self._engine = engine

    async def download(
        self, username: str, filename: str, file_size: int = 0
    ) -> Optional[str]:
        parts = filename.split("||")
        url = parts[0]
        title = parts[1] if len(parts) > 1 else ""
        if self._engine is None:
            raise RuntimeError(
                "Cyan-DL client has no engine reference - cannot dispatch download"
            )
        return self._engine.worker.dispatch(
            source_name=_SOURCE,
            target_id=url,
            display_name=title or url,
            original_filename=filename,
            impl_callable=self._download_sync,
            extra_record_fields={
                "url": url,
                "kind": "track",
                "size": file_size,
                "error": None,
            },
            thread_name="cyan-dl-track",
        )

    def _download_artwork(
        self, candidates: Any, staging: Path
    ) -> Optional[Path]:
        if not isinstance(candidates, list):
            return None
        for index, url in enumerate(candidates[:4]):
            if not isinstance(url, str) or not url.startswith("https://"):
                continue
            try:
                resp = requests.get(
                    url,
                    headers={"User-Agent": USER_AGENT, "Accept": "image/*"},
                    timeout=20,
                )
                if resp.status_code != 200:
                    continue
                data = resp.content
                if not data or len(data) > _ARTWORK_MAX_BYTES:
                    continue
                ctype = (resp.headers.get("content-type") or "").lower()
                suffix = (
                    ".png" if "png" in ctype else
                    ".webp" if "webp" in ctype else ".jpg"
                )
                path = staging / f"artwork{index}{suffix}"
                path.write_bytes(data)
                return path
            except Exception as exc:  # noqa: BLE001 - artwork is optional
                logger.debug("Cyan-DL artwork candidate %s failed: %s", url, exc)
        return None

    def _download_sync(self, download_id: str, url: str, display_name: str) -> Optional[str]:
        staging = self.download_path / _SOURCE / download_id
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        encrypted_path = staging / "media.mp4"
        artwork_path: Optional[Path] = None
        output_path: Optional[Path] = None
        try:
            info = self._fetch_info(url)
            metadata = info.get("metadata") or {}
            tags = metadata.get("tags") if isinstance(metadata, dict) else {}
            tags = tags if isinstance(tags, dict) else {}
            manifest = info.get("manifest") or {}
            track_key = str(manifest.get("track_key") or "")
            if not track_key:
                raise CyanDlError("manifest has no track_key")
            total = manifest_audio_size(manifest)
            if self._engine is not None:
                self._engine.update_record(
                    _SOURCE, download_id, {"size": total, "progress": 5}
                )

            def on_progress(done: int, expected: int) -> None:
                if self._engine is None:
                    return
                pct = 5 + int(75 * done / max(expected, 1))
                self._engine.update_record(
                    _SOURCE,
                    download_id,
                    {"progress": pct, "transferred": done},
                )

            fetch_media(
                manifest,
                encrypted_path,
                workers=8,
                progress=on_progress,
                cancel=lambda: self._is_cancelled(download_id),
            )
            if self._is_cancelled(download_id):
                return None

            artwork_path = self._download_artwork(
                metadata.get("artwork_candidates"), staging
            )
            title = str(tags.get("title") or display_name or "track")
            output_path = staging / f"{_safe_filename(title)}.flac"
            cmd = [
                self._ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-decryption_key",
                track_key,
                "-i",
                str(encrypted_path),
            ]
            if artwork_path is not None:
                cmd += ["-i", str(artwork_path), "-map", "0:a:0", "-map", "1:v:0"]
                cmd += ["-c:v", "copy", "-disposition:v:0", "attached_pic"]
            else:
                cmd += ["-map", "0:a:0"]
            cmd += [
                "-map_metadata",
                "-1",
                "-c:a",
                "flac",
                "-compression_level",
                "5",
                "-fflags",
                "+bitexact",
                *_metadata_args(metadata),
                str(output_path),
            ]
            if self._engine is not None:
                self._engine.update_record(_SOURCE, download_id, {"progress": 80})
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            stderr = ""
            while True:
                try:
                    _, stderr = proc.communicate(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    if self._is_cancelled(download_id):
                        self._terminate(proc)
                        return None
            if proc.returncode != 0:
                tail = (stderr or "").strip()[:600]
                raise CyanDlError(f"ffmpeg failed ({proc.returncode}): {tail}")
            if not output_path.is_file() or output_path.stat().st_size == 0:
                raise CyanDlError("ffmpeg reported success but wrote no FLAC")
            try:
                encrypted_path.unlink(missing_ok=True)
                if artwork_path is not None:
                    artwork_path.unlink(missing_ok=True)
            except OSError:
                pass
            size = output_path.stat().st_size
            if self._engine is not None:
                self._engine.update_record(
                    _SOURCE,
                    download_id,
                    {
                        "file_path": str(output_path),
                        "audio_files": [str(output_path)],
                        "progress": 100,
                        "size": size,
                        "transferred": size,
                    },
                )
            return str(output_path)
        except DownloadCancelled:
            return None
        except Exception as exc:  # noqa: BLE001 - surface in the engine record
            logger.warning("Cyan-DL download %s failed: %s", download_id, exc)
            self._set_error(download_id, f"cyan_dl: {exc}")
            return None

    @staticmethod
    def _terminate(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.communicate(timeout=5)
            except Exception:  # noqa: BLE001
                proc.kill()

    # ─── Engine record helpers ─────────────────────────────────

    def _set_error(self, download_id: str, message: str) -> None:
        if self._engine is None:
            return
        self._engine.update_record(_SOURCE, download_id, {"error": message})

    def _is_cancelled(self, download_id: str) -> bool:
        if self._engine is None:
            return False
        record = self._engine.get_record(_SOURCE, download_id)
        return record is not None and record.get("state") == "Cancelled"

    def _record_to_status(self, record: dict) -> DownloadStatus:
        return DownloadStatus(
            id=record["id"],
            filename=record["filename"],
            username=record["username"],
            state=record["state"],
            progress=record["progress"],
            size=record.get("size", 0),
            transferred=record.get("transferred", 0),
            speed=record.get("speed", 0),
            file_path=record.get("file_path"),
            error=record.get("error"),
        )

    async def get_all_downloads(self) -> List[DownloadStatus]:
        if self._engine is None:
            return []
        return [
            self._record_to_status(record)
            for record in self._engine.iter_records_for_source(_SOURCE)
        ]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        if self._engine is None:
            return None
        record = self._engine.get_record(_SOURCE, download_id)
        return self._record_to_status(record) if record is not None else None

    async def cancel_download(
        self, download_id: str, username: str = None, remove: bool = False
    ) -> bool:
        if self._engine is None:
            return False
        if self._engine.get_record(_SOURCE, download_id) is None:
            return False
        self._engine.update_record(_SOURCE, download_id, {"state": "Cancelled"})
        if remove:
            self._engine.remove_record(_SOURCE, download_id)
        return True

    async def clear_all_completed_downloads(self) -> bool:
        if self._engine is None:
            return True
        terminal = {"Completed, Succeeded", "Cancelled", "Errored", "Aborted"}
        for record in list(self._engine.iter_records_for_source(_SOURCE)):
            if record.get("state") in terminal:
                self._engine.remove_record(_SOURCE, record["id"])
        return True
