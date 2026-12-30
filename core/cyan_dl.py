"""Headless client for cyan-dl.pages.dev (Amazon Music).

The site is a Cloudflare Pages SPA with obfuscated JS. It talks to its own
Cloudflare Worker using a small sealed-envelope protocol:

* P-256 ECDH (ephemeral client key + long-lived server key) -> HKDF-SHA256
* AES-256-GCM for the request/response payloads
* both request bodies and ``stream.resource`` responses are base64url-wrapped
  binary envelopes whose seven segments are permuted and XOR-masked with a
  leading 32-byte key

The response payload is protected by five nested AES-GCM layers, then a final
AES-GCM layer (`stream.resource`) returns the track's CENC key, CDN URL and
byte ranges. The media itself is a CENC-encrypted MP4; native ``ffmpeg`` with
``-decryption_key`` turns it into FLAC.

This module mirrors the observed wire protocol (site build 0.3.0, crypto
release ``add10845fc95896e88e077b514cbcdc2``) without a browser. The two path
hashes and the server public key are deployment constants of that release;
they are the first things to update if cyan-dl changes its client bundle.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

BASE_URL = "https://cyan-dl.pages.dev"
RESOLVE_PATH = "/dc4fb28081204f9df06e17d556be6f170d526f8c"
DOWNLOAD_PATH = "/8e30c8dfcaa384207aaad4936dace16292992eae"

# Long-lived P-256 server public key embedded in the site bundle.
SERVER_PUBLIC_KEY = (
    "BL2cBzBSEvtYmcGtvnkBr4z_wx9aFasKWlr11BcD9vOKBeMBsZbermo56"
    "_RfeBpcmMtuzrN5j6vd2OdAFIGaeTg"
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

_SEAL_KEY_LEN = 32
_SEAL_FIXED_LEN = 1 + 8 + 65 + 32 + 60  # v + expires + pubkey + salt + iv
_SEAL_OVERHEAD = 32 + _SEAL_FIXED_LEN  # leading key + header before ciphertext/packet
_SEAL_LENGTHS = (1, 8, 65, 32, 60, 0, 0)  # packet tail is filled per envelope

_RANGE_RE = re.compile(r"^(\d+)-(\d+)$")


class CyanDlError(RuntimeError):
    """A cyan-dl protocol or network failure."""


class DownloadCancelled(CyanDlError):
    """Raised when the caller's cancellation callback asks to stop."""


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _jd(value: Any) -> str:
    """Compact JSON identical to JS JSON.stringify for our ASCII control data."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _hkdf(key: bytes, salt: bytes, info: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=info.encode()
    ).derive(key)


def _permutation(key: bytes) -> list[int]:
    perm = list(range(7))
    for i in range(6, 0, -1):
        j = (key[i] + key[31 - i] * 256) % (i + 1)
        perm[i], perm[j] = perm[j], perm[i]
    return perm


def _xor_segment(chunk: bytearray, key: bytes, index: int) -> None:
    for j in range(len(chunk)):
        chunk[j] ^= (key[(j + index * 7) % 32] + j * 29 + index * 53) & 0xFF


def seal_decode(token: str) -> Tuple[dict[str, Any], bytes]:
    """Decode a sealed envelope into ``(header, ciphertext)``."""
    data = b64url_decode(token)
    if len(data) < _SEAL_OVERHEAD:
        raise CyanDlError("sealed envelope is too short")

    key = data[:_SEAL_KEY_LEN]
    packet_len = 16 + (key[0] & 63)
    lengths = list(_SEAL_LENGTHS)
    lengths[5] = len(data) - _SEAL_OVERHEAD - packet_len
    lengths[6] = packet_len
    if lengths[5] < 0:
        raise CyanDlError("sealed envelope has a negative ciphertext length")

    segments: list[Optional[bytes]] = [None] * 7
    offset = _SEAL_KEY_LEN
    for index in _permutation(key):
        chunk = bytearray(data[offset : offset + lengths[index]])
        if index != 5:
            _xor_segment(chunk, key, index)
        segments[index] = bytes(chunk)
        offset += lengths[index]
    if offset != len(data):
        raise CyanDlError("sealed envelope length mismatch")

    version, expires_seg, pubkey, salt, iv, ciphertext, tail = segments
    if version is None or version[0] != 1:
        raise CyanDlError("unsupported sealed envelope version")
    if pubkey is None or len(pubkey) != 65 or pubkey[0] != 4:
        raise CyanDlError("sealed envelope has no P-256 public key")
    expires = int(struct.unpack(">d", expires_seg)[0])
    header = {
        "v": 1,
        "expires": expires,
        "publicKey": b64url_encode(pubkey),
        "salt": b64url_encode(salt),
        "iv": b64url_encode(iv),
        "packet": b64url_encode(key + tail),
    }
    return header, ciphertext


def seal_encode(
    ctx: dict[str, Any], seal_key: bytes, tail: bytes, ciphertext: bytes
) -> str:
    """Encode ``ctx`` + ``ciphertext`` into the site's sealed envelope."""
    if len(seal_key) != _SEAL_KEY_LEN:
        raise CyanDlError("seal key must be 32 bytes")
    if ctx.get("packet") != b64url_encode(seal_key + tail):
        raise CyanDlError("seal packet does not match key and tail")
    segments = [
        b"\x01",
        struct.pack(">d", float(ctx["expires"])),
        b64url_decode(ctx["publicKey"]),
        b64url_decode(ctx["salt"]),
        b64url_decode(ctx["iv"]),
        ciphertext,
        tail,
    ]
    out = bytearray(seal_key)
    for index in _permutation(seal_key):
        chunk = bytearray(segments[index])
        if index != 5:
            _xor_segment(chunk, seal_key, index)
        out += chunk
    return b64url_encode(bytes(out))


def _http_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})
    return session


def resolve_url(url: str, session: Optional[requests.Session] = None) -> dict[str, Any]:
    """Resolve an Amazon Music URL to ``{type, region, asin, requested_asin}``."""
    own = session is None
    session = session or _http_session()
    try:
        resp = session.get(
            f"{BASE_URL}{RESOLVE_PATH}",
            params={"url": url},
            headers={"x-cyan-request": "1", "Referer": BASE_URL + "/"},
            timeout=30,
        )
        if resp.status_code != 200:
            raise CyanDlError(f"resolve returned HTTP {resp.status_code}")
        data = resp.json()
    except CyanDlError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface a compact error to the plugin
        raise CyanDlError(f"resolve failed: {exc}") from exc
    finally:
        if own:
            session.close()
    if not isinstance(data, dict) or not data.get("asin"):
        raise CyanDlError("resolve returned no ASIN")
    return data


def _decrypt_response(
    response: dict[str, Any],
    client_private_key: ec.EllipticCurvePrivateKey,
    binding: str,
) -> dict[str, Any]:
    stream = response.get("stream")
    if not isinstance(stream, dict) or not stream.get("resource"):
        raise CyanDlError("response has no stream.resource")

    header, ciphertext = seal_decode(stream["resource"])
    server_ephemeral = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), b64url_decode(header["publicKey"])
    )
    shared = client_private_key.exchange(ec.ECDH(), server_ephemeral)
    keys = [
        _hkdf(shared, b64url_decode(header["salt"]), f"cyan-response-v1-layer-{i}")
        for i in range(5)
    ]

    payload = json.loads(json.dumps(response))
    payload["stream"].pop("resource", None)
    transcript = [binding, header, 0, payload]
    digest = hashlib.sha256(_jd(transcript).encode("utf-8")).digest()
    digest_u = b64url_encode(digest)
    iv_bytes = b64url_decode(header["iv"])

    current = ciphertext
    for layer in range(4, -1, -1):
        aad = _jd([digest_u, layer]).encode("utf-8")
        current = AESGCM(keys[layer]).decrypt(
            iv_bytes[layer * 12 : (layer + 1) * 12], current, aad
        )
    manifest = json.loads(current.decode("utf-8"))
    _validate_manifest(manifest)
    return manifest


def _validate_manifest(manifest: Any) -> None:
    if not isinstance(manifest, dict):
        raise CyanDlError("decrypted manifest is not an object")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", str(manifest.get("track_key") or "")):
        raise CyanDlError("manifest has no valid track_key")
    if not str(manifest.get("cdn_url") or "").startswith("https://"):
        raise CyanDlError("manifest has no CDN URL")
    if not _RANGE_RE.match(str(manifest.get("init_range") or "")):
        raise CyanDlError("manifest has no init range")
    ranges = manifest.get("media_ranges")
    if not isinstance(ranges, list) or not ranges or not all(
        _RANGE_RE.match(str(r)) for r in ranges
    ):
        raise CyanDlError("manifest has no media ranges")


def fetch_track_info(
    url: str,
    *,
    codec: str = "flac",
    quality: str = "best",
    session: Optional[requests.Session] = None,
) -> dict[str, Any]:
    """Resolve a track URL, request its archive, and decrypt the manifest.

    Returns the site response plus ``manifest`` (the decrypted CDN manifest).
    """
    own = session is None
    session = session or _http_session()
    try:
        meta = resolve_url(url, session)
        if meta.get("type") != "track":
            raise CyanDlError(f"unsupported link type: {meta.get('type')}")
        region = str(meta.get("region") or "IN")
        asin = str(meta["asin"])
        path = f"{DOWNLOAD_PATH}/{asin}"

        client_private_key = ec.generate_private_key(ec.SECP256R1())
        client_public = client_private_key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        nonce_u = b64url_encode(os.urandom(32))
        expires = int(time.time() * 1000) + 60_000
        salt = os.urandom(32)
        iv60 = os.urandom(60)
        seal_key = os.urandom(32)
        tail = os.urandom(16 + (seal_key[0] & 63))
        ctx = {
            "v": 1,
            "expires": expires,
            "publicKey": b64url_encode(client_public),
            "salt": b64url_encode(salt),
            "iv": b64url_encode(iv60),
            "packet": b64url_encode(seal_key + tail),
        }
        binding = _jd(
            ["cyan-response", 1, "POST", BASE_URL, path, "", nonce_u]
        )
        aad = _jd(["cyan-request", 1, binding, ctx, SERVER_PUBLIC_KEY])
        server_public = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), b64url_decode(SERVER_PUBLIC_KEY)
        )
        shared = client_private_key.exchange(ec.ECDH(), server_public)
        request_key = _hkdf(shared, salt, "cyan-request-v1")
        plaintext = _jd(
            {"params": {"region": region, "codec": codec, "quality": quality}}
        ).encode("utf-8")
        plaintext += b" " * (-len(plaintext) % 16)
        ciphertext = AESGCM(request_key).encrypt(
            iv60[:12], plaintext, aad.encode("utf-8")
        )
        body = seal_encode(ctx, seal_key, tail, ciphertext)

        resp = session.post(
            f"{BASE_URL}{path}",
            data=body.encode("ascii"),
            headers={
                "content-type": "application/octet-stream",
                "x-cyan-context": f"1.{nonce_u}.{ctx['publicKey']}",
                "x-cyan-request": "1",
                "Origin": BASE_URL,
                "Referer": BASE_URL + "/",
            },
            timeout=60,
        )
        if resp.status_code != 200:
            raise CyanDlError(f"archive request returned HTTP {resp.status_code}")
        response = resp.json()
    except CyanDlError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface a compact error to the plugin
        raise CyanDlError(f"archive request failed: {exc}") from exc
    finally:
        if own:
            session.close()

    if not isinstance(response, dict) or not isinstance(response.get("stream"), dict):
        raise CyanDlError("archive response has no stream")
    manifest = _decrypt_response(response, client_private_key, binding)
    return {
        "track": response.get("track") or {"asin": meta["asin"]},
        "metadata": response.get("metadata") or {},
        "stream": response.get("stream") or {},
        "manifest": manifest,
        "region": region,
    }


def _range_bounds(range_text: str) -> Tuple[int, int]:
    match = _RANGE_RE.match(str(range_text or ""))
    if not match:
        raise CyanDlError(f"invalid byte range: {range_text!r}")
    start, end = int(match.group(1)), int(match.group(2))
    if end < start:
        raise CyanDlError(f"invalid byte range: {range_text!r}")
    return start, end


def manifest_audio_size(manifest: dict[str, Any]) -> int:
    total = 0
    for text in [manifest.get("init_range"), *(manifest.get("media_ranges") or [])]:
        start, end = _range_bounds(text)
        total += end - start + 1
    return total


def _fetch_range(url: str, range_text: str, timeout: int = 90) -> bytes:
    start, end = _range_bounds(range_text)
    expected = end - start + 1
    headers = {"Range": f"bytes={range_text}", "User-Agent": USER_AGENT, "Accept": "*/*"}
    last_error: Optional[Exception] = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code not in (200, 206):
                raise CyanDlError(f"range {range_text} returned HTTP {resp.status_code}")
            if len(resp.content) != expected:
                raise CyanDlError(
                    f"range {range_text} returned {len(resp.content)} bytes, expected {expected}"
                )
            return resp.content
        except Exception as exc:  # noqa: BLE001 - retried below
            last_error = exc
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))
    raise CyanDlError(f"media range {range_text} failed: {last_error}")


def fetch_media(
    manifest: dict[str, Any],
    destination: Path,
    *,
    workers: int = 8,
    progress: Optional[Callable[[int, int], None]] = None,
    cancel: Optional[Callable[[], bool]] = None,
) -> Path:
    """Download every manifest byte range into one encrypted MP4 file."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ranges = [manifest["init_range"], *(manifest.get("media_ranges") or [])]
    total = manifest_audio_size(manifest)
    done = 0
    if progress:
        progress(0, total)
    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="cyan-dl-range") as pool:
        futures = [
            pool.submit(_fetch_range, manifest["cdn_url"], str(rng)) for rng in ranges
        ]
        with destination.open("wb") as handle:
            for future in futures:
                if cancel and cancel():
                    raise DownloadCancelled("download cancelled")
                chunk = future.result()
                handle.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
                if cancel and cancel():
                    raise DownloadCancelled("download cancelled")
    return destination
