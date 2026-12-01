"""Encryption at rest and the browser extension endpoint."""

from __future__ import annotations

import http.client
import json
import time

import pytest

from config.settings import Settings
from core.pipeline import ProcessingPipeline
from search.hybrid_search import SearchEngine
from services.browser_link import BrowserLinkServer, TabRegistry, clean_url
from storage import encryption
from storage.library import Library

from conftest import FakeEmbedder, FakeOcr, frame

SECRET_WORD = "zebracrossing"


def make_library(path, encrypt):
    library = Library(path, FakeEmbedder.dimension, encrypt=encrypt)
    library.open()
    return library


def add(library, text=SECRET_WORD):
    memory_id = library.add_capture(
        frame(3), captured_at=time.time(), app_name="Google Chrome",
        process_name="chrome.exe", window_title="private title", quality=80,
    )
    pipeline = ProcessingPipeline(library, FakeOcr(text), FakeEmbedder())
    pipeline.process(library.db.get_memory(memory_id), Settings())
    return memory_id


def disk_bytes(folder):
    return b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())


def assert_readable(library, memory_id):
    assert library.db.get_memory(memory_id).ocr_text == SECRET_WORD
    assert library.screenshots.load(library.db.get_memory(memory_id).image_path).size == (320, 240)
    results = SearchEngine(library, FakeEmbedder()).search(SECRET_WORD).results
    assert [r.memory.id for r in results] == [memory_id]
    assert len(library.vectors) == 1


def assert_unreadable_on_disk(folder):
    data = disk_bytes(folder)
    for plain in (SECRET_WORD.encode(), b"private title", b"RIFF", b"SQLite format 3"):
        assert plain not in data


def test_new_encrypted_library(tmp_path):
    folder = tmp_path / "data"
    library = make_library(folder, True)
    memory_id = add(library)
    assert library.encrypted
    assert_readable(library, memory_id)
    library.close()
    assert_unreadable_on_disk(folder)
    reopened = make_library(folder, True)
    assert_readable(reopened, memory_id)
    reopened.close()


def test_existing_data_is_encrypted_and_decrypted_again(tmp_path):
    folder = tmp_path / "data"
    library = make_library(folder, False)
    memory_id = add(library)
    library.close()
    assert SECRET_WORD.encode() in disk_bytes(folder)

    library = make_library(folder, True)
    assert_readable(library, memory_id)
    library.close()
    assert_unreadable_on_disk(folder)

    library = make_library(folder, False)
    assert not library.encrypted and not (folder / encryption.KEY_FILE).exists()
    assert_readable(library, memory_id)
    library.close()
    assert SECRET_WORD.encode() in disk_bytes(folder)


def test_interrupted_encryption_is_resumed(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    library = make_library(folder, False)
    memory_id = add(library)
    library.close()

    def interrupted(*args, **kwargs):
        raise OSError("power cut")

    monkeypatch.setattr(encryption, "_convert_files", interrupted)
    with pytest.raises(OSError):
        make_library(folder, True)
    monkeypatch.undo()
    assert (folder / encryption.PENDING_FILE).exists()
    library = make_library(folder, True)
    assert_readable(library, memory_id)
    library.close()
    assert_unreadable_on_disk(folder)


def test_missing_key_deletes_nothing(tmp_path):
    folder = tmp_path / "data"
    library = make_library(folder, True)
    add(library)
    library.close()
    (folder / encryption.KEY_FILE).unlink()
    before = disk_bytes(folder)
    for wanted in (True, False):
        with pytest.raises(encryption.EncryptionError):
            make_library(folder, wanted)
    assert disk_bytes(folder) == before


def test_tampered_screenshot_is_rejected(tmp_path):
    library = make_library(tmp_path / "data", True)
    memory = library.db.get_memory(add(library))
    path = library.screenshots.resolve(memory.image_path)
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(bytes(data))
    with pytest.raises(encryption.EncryptionError):
        library.screenshots.load(memory.image_path)
    library.close()


# -- browser link -------------------------------------------------------------------


def test_url_cleaning():
    cleaned = clean_url(
        "https://user:pw@example.com:8443/p?v=abc&access_token=x&session=1&q=cats#frag"
    )
    assert cleaned == "https://example.com:8443/p?v=abc&q=cats"
    assert clean_url("https://example.com/?id=a1" + "b2" * 20) == "https://example.com/"
    for rejected in ("file:///c:/x", "chrome://settings", "javascript:alert(1)", "not a url"):
        assert clean_url(rejected) == ""


def test_tab_lookup_matches_browser_window_titles():
    tabs = TabRegistry()
    tabs.report("Docs", "https://example.com/docs", False)
    tabs.report("Docs - part two", "https://example.com/two", False)
    assert tabs.lookup("chrome.exe", "Docs - Google Chrome").url.endswith("/docs")
    assert tabs.lookup("msedge.exe", "Docs - part two - Edge").url.endswith("/two")
    assert tabs.lookup("code.exe", "Docs - Visual Studio Code") is None
    assert tabs.lookup("chrome.exe", "Documents - Google Chrome") is None
    tabs.report("Docs", "https://secret.example", True)
    private = tabs.lookup("chrome.exe", "Docs - Google Chrome")
    assert private.private and private.url == ""


@pytest.fixture
def server():
    registry = TabRegistry()
    link = BrowserLinkServer(registry, 0, "pairing-code")
    yield link, registry
    link.close()


def post(port, body, *, token="pairing-code", origin="chrome-extension://abc", host=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Authorization": f"Bearer {token}", "Origin": origin}
    if host:
        headers["Host"] = host
    connection.request("POST", "/tab", body=body, headers=headers)
    status = connection.getresponse().status
    connection.close()
    return status


def test_server_accepts_only_the_paired_extension(server):
    link, registry = server
    good = json.dumps({"title": "Page", "url": "https://example.com/", "private": False})
    assert post(link.port, good, token="wrong") == 401
    assert post(link.port, good, origin="https://evil.example") == 403
    assert post(link.port, good, host="evil.example") == 403
    assert post(link.port, "not json") == 400
    assert post(link.port, json.dumps({"title": "x" * 9000, "private": False})) == 413
    assert registry.lookup("chrome.exe", "Page - Google Chrome") is None
    assert post(link.port, good) == 204
    assert registry.lookup("chrome.exe", "Page - Google Chrome").url == "https://example.com/"


def test_server_requires_a_token():
    with pytest.raises(ValueError):
        BrowserLinkServer(TabRegistry(), 0, "")
