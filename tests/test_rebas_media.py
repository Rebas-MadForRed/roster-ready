"""Rebas 球員頁連結與照片快取（`rebas_media`）。不連網。"""

import base64
from email.message import Message
from http.client import IncompleteRead
from urllib.error import HTTPError

from roster_ready import rebas_media


def test_urls_use_player_id():
    assert rebas_media.player_url("1i8C4") == "https://www.rebas.tw/player/1i8C4"
    assert rebas_media.photo_url("03MZ") == "https://usermedia.rebas.tw/p/03MZ/avatar/default_th"


def test_rebas_id_rejects_hypothetical_candidates():
    assert rebas_media.is_rebas_id("1i8C4")
    assert rebas_media.is_rebas_id("03MZ")
    assert not rebas_media.is_rebas_id("X-002")
    assert not rebas_media.is_rebas_id("")


def test_only_real_roster_players_get_rebas_page():
    assert rebas_media.has_rebas_page("1i8C4", is_fake=False, is_candidate=False)
    # 假資料 ID 和自訂候選人 ID 都是英數，格式上看不出來
    assert not rebas_media.has_rebas_page("FK007", is_fake=True, is_candidate=False)
    assert not rebas_media.has_rebas_page("NEW01", is_fake=False, is_candidate=True)
    assert not rebas_media.has_rebas_page("X-002", is_fake=False, is_candidate=False)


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


class _Response:
    def __init__(self, kind: str, body: bytes | Exception):
        self.headers = Message()
        self.headers["Content-Type"] = kind
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def test_fetch_records_failures_and_keeps_going(tmp_path, monkeypatch):
    def fake_urlopen(request, timeout):
        pid = request.full_url.split("/p/")[1].split("/")[0]
        if pid == "miss1":
            raise HTTPError(request.full_url, 404, "Not Found", Message(), None)
        if pid == "text1":
            return _Response("text/plain", b"404 page not found")
        if pid == "cut01":
            return _Response("image/jpeg", IncompleteRead(b"\xff\xd8", 100))
        if pid == "slow1":
            raise TimeoutError
        return _Response("image/jpeg", b"\xff\xd8ok")

    monkeypatch.setattr(rebas_media, "urlopen", fake_urlopen)
    monkeypatch.setattr(rebas_media.time, "sleep", lambda s: None)
    ids = ["miss1", "text1", "cut01", "slow1", "good1"]
    fetched, failed = rebas_media.fetch_photos(ids, tmp_path)
    assert fetched == ["good1"]
    assert failed == ["miss1", "text1", "cut01", "slow1"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["good1.jpg"]
