"""First-time setup: check the Mac, download the model and its engine, connect Gmail, start checking."""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from . import background, gmail

DATA = Path.home() / "Library/Application Support/card-bills"


@dataclass(frozen=True)
class File:
    name: str
    url: str
    sha256: str
    size: int


# Exact versions, so that everyone runs what was tested.
MODEL = File("Qwen3.5-4B-Q4_K_M.gguf",
             "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf",
             "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4", 2_740_937_888)
ENGINE = File("llama-b9610-bin-macos-arm64.tar.gz",
              "https://github.com/ggml-org/llama.cpp/releases/download/b9610/llama-b9610-bin-macos-arm64.tar.gz",
              "1a2a0c72362f4400c93239eb715106cb376569424074280e701ddf37bd5f2f73", 10_559_709)
GB = 1_000_000_000


class BadDownload(Exception):
    pass


def model_path(data=DATA):
    project = Path(__file__).parents[2] / "models" / MODEL.name  # when run from the project folder
    places = [data / "models" / MODEL.name, project]
    return Path(os.environ.get("CARD_BILLS_MODEL") or next((p for p in places if p.exists()), places[0]))


def engine_path(data=DATA):
    """Our own tested copy first, then one the user installed."""
    ours = data / "engine" / ENGINE.name.removesuffix(".tar.gz") / "llama-server"
    return str(ours) if ours.exists() else shutil.which("llama-server")


def mac_problems(data=DATA, machine=None, version=None, memory=None, free=None):
    """Returns (problems that stop setup, warnings)."""
    machine = machine or platform.machine()
    version = version or platform.mac_ver()[0]
    memory = memory or int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout or 0)
    if free is None:
        data.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(data).free
    stop, warn = [], []
    if machine != "arm64":
        stop.append("Card Bills needs a Mac with an Apple chip (M1 or later).")
    if int(version.split(".")[0] or 0) < 14:
        stop.append("Card Bills needs macOS 14 or later.")
    if memory < 7.5 * GB:
        stop.append("Card Bills needs at least 8 GB of memory.")
    elif memory < 15 * GB:
        warn.append("With 8 GB of memory, other apps may slow down while your email is being checked.")
    have = sum(p.stat().st_size for p in (data / "models").glob(MODEL.name + "*")) if (data / "models").exists() else 0
    if free < MODEL.size - have + 1 * GB:
        stop.append(f"Free up some disk space. Setup needs about {(MODEL.size - have + GB) / GB:.0f} GB.")
    return stop, warn


def download(file, dest, progress=lambda done: None, tries=5, wait=time.sleep):
    """Continues a partial download, and keeps the file only if its checksum matches."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(tries):
        have = part.stat().st_size if part.exists() else 0
        if have > file.size:
            part.unlink()
            have = 0
        if have == file.size:
            break
        try:
            with requests.get(file.url, headers={"Range": f"bytes={have}-"} if have else {}, stream=True, timeout=30) as r:
                r.raise_for_status()
                if have and r.status_code != 206:  # the server started over
                    have = 0
                with open(part, "ab" if have else "wb") as f:
                    for block in r.iter_content(1 << 20):
                        f.write(block)
                        have += len(block)
                        progress(have)
        except requests.RequestException:
            if attempt == tries - 1:
                raise
            wait(2 ** attempt)
    digest = hashlib.sha256()
    if part.exists():
        with open(part, "rb") as f:
            while block := f.read(1 << 22):
                digest.update(block)
    if digest.hexdigest() != file.sha256:
        part.unlink(missing_ok=True)
        raise BadDownload(file.name)
    part.replace(dest)


def install_engine(data=DATA, progress=lambda done: None):
    folder = data / "engine"
    archive = folder / ENGINE.name
    download(ENGINE, archive, progress)
    target, fresh = folder / ENGINE.name.removesuffix(".tar.gz"), folder / "unpacking"
    shutil.rmtree(fresh, ignore_errors=True)
    with tarfile.open(archive) as t:
        t.extractall(fresh, filter="data")
    inside = next(fresh.rglob("llama-server")).parent
    shutil.rmtree(target, ignore_errors=True)
    inside.replace(target)
    shutil.rmtree(fresh, ignore_errors=True)
    archive.unlink()


class Setup:
    """The state behind the setup page. Slow work runs in threads; the page reloads to show progress."""

    def __init__(self, secret_store, data=DATA):
        self.secrets, self.data = secret_store, data
        self.lock = threading.Lock()
        self.downloaded, self.downloading, self.download_error = 0, False, None
        self.connecting, self.gmail_error = False, None

    def problems(self):
        return mac_problems(self.data)

    def has_login(self):
        return bool(self.secrets.get(gmail.TOKEN))

    # files
    def files_ready(self):
        return model_path(self.data).exists() and bool(engine_path(self.data))

    def start_download(self):
        with self.lock:
            if self.downloading or self.files_ready():
                return
            self.downloading, self.download_error = True, None
        threading.Thread(target=self._download, daemon=True).start()

    def _download(self):
        try:
            if not engine_path(self.data):
                install_engine(self.data)
            if not model_path(self.data).exists():
                download(MODEL, self.data / "models" / MODEL.name, lambda n: setattr(self, "downloaded", n))
        except BadDownload:
            self.download_error = "The download was damaged, so it was deleted. Try again."
        except requests.RequestException:
            self.download_error = "The connection was lost. Try again to continue where it stopped."
        except OSError:
            self.download_error = "The files could not be saved. Check your free disk space, then try again."
        except Exception:
            self.download_error = "Something went wrong. Try again."
        finally:
            self.downloading = False

    @property
    def percent(self):
        return min(100, self.downloaded * 100 // MODEL.size)

    # gmail
    def gmail_ready(self):
        return bool(self.secrets.get(gmail.TOKEN)) and self.gmail_error is None and not self.connecting

    def connect_gmail(self, client_json):
        """client_json is None to test a login that already exists."""
        with self.lock:
            if self.connecting:
                return
            config = None
            if client_json is not None:
                try:
                    config = json.loads(client_json)
                    if "installed" not in config:
                        raise ValueError
                except (ValueError, TypeError):
                    self.gmail_error = "That is not the right file. Choose the JSON file for a Desktop app."
                    return
            self.connecting, self.gmail_error = True, None
        threading.Thread(target=self._connect, args=(config,), daemon=True).start()

    def _connect(self, config):
        try:
            if config:
                gmail.connect_with(config)
            gmail.check()
        except gmail.ApiOff:
            self.gmail_error = "You are signed in, but the Gmail API is off. Do step 3, wait a minute, then test again."
        except Exception:
            self.gmail_error = "Google sign-in did not finish. Try again, and choose the account that receives your bills."
        finally:
            self.connecting = False

    # checks
    def turn_on(self):
        background.turn_on(model_path(self.data), engine_path(self.data))

    def turn_off(self):
        background.turn_off()

    def is_on(self):
        return background.is_on()

    def check_now(self):
        background.check_now()
