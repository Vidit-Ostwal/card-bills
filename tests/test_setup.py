import hashlib
import io
import re
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from starlette.testclient import TestClient

from card_bills import setup as S
from card_bills.background import CannotSchedule, make_app
from card_bills.db import Database
from card_bills.sync import only_one
from card_bills.web import create_app

CONTENT = bytes(range(256)) * 20_000  # 5 MB


@pytest.fixture
def server():
    """Serves CONTENT with resume support. Set drop_after to cut the first connections short."""
    class H(BaseHTTPRequestHandler):
        content, drops, ranges, resume = CONTENT, 0, [], True

        def do_GET(self):
            r = self.headers.get("Range")
            H.ranges.append(r)
            start = int(r[6:-1]) if r and H.resume else 0
            body = H.content[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if H.drops:
                H.drops -= 1
                self.wfile.write(body[:2_500_000])
                self.close_connection = True
            else:
                self.wfile.write(body)

        def log_message(self, *a): pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    H.url = f"http://127.0.0.1:{s.server_port}/f"
    yield H
    s.shutdown()
    s.server_close()


def file(server, content=CONTENT, name="f.bin"):
    return S.File(name, server.url, hashlib.sha256(content).hexdigest(), len(content))


def test_download_continues_after_a_lost_connection(server, tmp_path):
    server.drops = 1
    S.download(file(server), tmp_path / "f.bin", wait=lambda s: None)
    assert (tmp_path / "f.bin").read_bytes() == CONTENT
    assert server.ranges[0] is None and server.ranges[1].startswith("bytes=2") and not (tmp_path / "f.bin.part").exists()


def test_download_works_when_the_server_cannot_resume(server, tmp_path):
    server.resume = False
    (tmp_path / "f.bin.part").write_bytes(CONTENT[:1000])
    S.download(file(server), tmp_path / "f.bin", wait=lambda s: None)
    assert (tmp_path / "f.bin").read_bytes() == CONTENT


def test_damaged_download_is_deleted(server, tmp_path):
    server.content = b"x" * len(CONTENT)
    with pytest.raises(S.BadDownload):
        S.download(file(server), tmp_path / "f.bin", wait=lambda s: None)
    assert list(tmp_path.iterdir()) == []


def test_engine_is_unpacked_and_found(server, tmp_path, monkeypatch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("llama-x/llama-server")
        info.mode, info.size = 0o755, 2
        t.addfile(info, io.BytesIO(b"ok"))
    server.content = buf.getvalue()
    monkeypatch.setattr(S, "ENGINE", file(server, server.content, "llama-x.tar.gz"))
    S.install_engine(tmp_path)
    assert S.engine_path(tmp_path) == str(tmp_path / "engine/llama-x/llama-server")
    assert [p.name for p in (tmp_path / "engine").iterdir()] == ["llama-x"]


@pytest.mark.parametrize("change, stops", [
    ({}, False), (dict(machine="x86_64"), True), (dict(version="13.6"), True), (dict(memory=4 * S.GB), True), (dict(free=S.GB), True)])
def test_mac_check(tmp_path, change, stops):
    good = dict(machine="arm64", version="14.0", memory=16 * S.GB, free=50 * S.GB)
    assert bool(S.mac_problems(tmp_path, **{**good, **change})[0]) is stops


def test_app_runs_the_installed_program(tmp_path):
    run = make_app("/a b/card-bills", tmp_path) / "Contents/MacOS/card-bills"
    assert "exec '/a b/card-bills' open" in run.read_text() and run.stat().st_mode & 0o111


# ---------- the page ----------
class FakeSetup(S.Setup):
    def __init__(self, data):
        self.store = {}
        super().__init__(type("K", (), {"get": lambda _, n: self.store.get(n)})(), data)
        self.have_files, self.on, self.refuse = False, False, None

    def problems(self): return [], []
    def files_ready(self): return self.have_files
    def start_download(self): self.downloading = True
    def is_on(self): return self.on
    def turn_off(self): self.on = False

    def turn_on(self):
        if self.refuse:
            raise CannotSchedule(self.refuse)
        self.on = True

    def _connect(self, config):
        self.store["gmail-token"] = "t"
        self.connecting = False


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr("card_bills.web.time.sleep", lambda s: None)
    base = "http://127.0.0.1:8377"
    db = Database(tmp_path / "b.db")
    setup = FakeSetup(tmp_path)
    c = TestClient(create_app(db.path, 8377, dict(), setup=setup), base_url=base, headers={"origin": base})
    c.token = re.search(r'name="token" value="([^"]+)"', c.get("/setup").text)[1]
    yield c, setup, db
    db.close()


def post(c, url, files=None, **data):
    return c.post(url, data={"token": c.token, **data}, files=files)


def test_new_user_is_taken_to_setup(world):
    assert world[0].get("/").url.path == "/setup"


def test_whole_setup(world):
    c, setup, db = world
    assert "Finish the steps above first" in post(c, "/setup/start").text and not setup.on
    assert 'http-equiv="refresh"' in post(c, "/setup/download").text
    setup.downloading, setup.have_files = False, True
    post(c, "/setup/gmail", files={"client": ("c.json", b'{"installed": {}}')})
    for _ in range(50):
        if not setup.connecting:
            break
        time.sleep(0.01)
    assert "Find my bills" in c.get("/setup").text
    post(c, "/setup/start", every="1")
    assert setup.on and db.get("check_since")
    with only_one(db.path.with_suffix(".lock")):
        db.set("progress", "3 of 9")
        assert "Checking email 3 of 9" in c.get("/setup").text


@pytest.mark.parametrize("content", [b"", b"not json", b'{"web": {}}', b"[]"])
def test_wrong_gmail_file_is_explained(world, content):
    c, setup, _ = world
    assert "not the right file" in post(c, "/setup/gmail", files={"client": ("c.json", content)}).text
    assert not setup.connecting


def test_schedule_refusal_is_explained(world):
    c, setup, _ = world
    setup.have_files, setup.store["gmail-token"], setup.refuse = True, "t", "macOS said no"
    assert "macOS said no" in post(c, "/setup/start").text


def test_sample_data_never_touches_real_data(world):
    c, setup, db = world
    card = db.card("real.example", "1111")
    setup.on = True
    assert "sample data" in post(c, "/sample", on="1").text
    assert "real.example" not in c.get("/settings").text
    assert "Everything was deleted" in post(c, "/erase", confirm="delete").text
    assert setup.on and db.one("SELECT 1 FROM cards WHERE id = ?", card)
    post(c, "/sample", on="0")
    assert "real.example" in c.get("/settings").text
