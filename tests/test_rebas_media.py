"""Rebas 球員頁連結與照片快取（`rebas_media`）。不連網。"""

import base64

from roster_ready import rebas_media


def test_urls_use_player_id():
    assert rebas_media.player_url("1i8C4") == "https://www.rebas.tw/player/1i8C4"
    assert rebas_media.photo_url("03MZ") == "https://usermedia.rebas.tw/p/03MZ/avatar/default_th"


def test_rebas_id_rejects_hypothetical_candidates():
    assert rebas_media.is_rebas_id("1i8C4")
    assert rebas_media.is_rebas_id("03MZ")
    assert not rebas_media.is_rebas_id("X-002")
    assert not rebas_media.is_rebas_id("")


def test_photo_src_prefers_local_cache(tmp_path):
    assert rebas_media.photo_src("1i8C4", tmp_path) == rebas_media.photo_url("1i8C4")
    jpeg = b"\xff\xd8\xff\xe0fake"
    rebas_media.photo_path("1i8C4", tmp_path).write_bytes(jpeg)
    src = rebas_media.photo_src("1i8C4", tmp_path)
    assert src == "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def test_fetch_skips_cached_and_invalid_ids_without_network(tmp_path):
    rebas_media.photo_path("1i8C4", tmp_path).write_bytes(b"cached")
    fetched, failed = rebas_media.fetch_photos(["1i8C4", "X-002"], tmp_path)
    assert fetched == []
    assert failed == ["X-002"]
