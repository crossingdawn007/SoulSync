"""Jellyfin library playback without a media mount (#809 seam).

The Jellyfin client answers ``build_stream_url`` like Navidrome does, so
/api/library/play proxies the server's own /Audio/{id}/stream endpoint
instead of 404-ing when Jellyfin's music is not mounted into the SoulSync
container.
"""

from core.jellyfin_client import JellyfinClient


def _client(api_key="key123", base_url="http://jelly.example"):
    client = JellyfinClient.__new__(JellyfinClient)
    client.api_key = api_key
    client.base_url = base_url
    return client


def test_streams_the_original_file_by_item_id():
    assert _client().build_stream_url("abc123") == (
        "http://jelly.example/Audio/abc123/stream?static=true&api_key=key123")


def test_static_stream_so_seeking_works():
    # static=true: Jellyfin serves the original bytes; the proxy forwards Range
    assert "static=true" in _client().build_stream_url("abc123")


def test_trailing_slash_is_not_doubled():
    assert _client(base_url="http://jelly.example/").build_stream_url("x").startswith(
        "http://jelly.example/Audio/x/stream")


def test_missing_connection_or_id_returns_none():
    assert _client(base_url=None).build_stream_url("abc123") is None
    assert _client(api_key=None).build_stream_url("abc123") is None
    assert _client().build_stream_url(None) is None
