"""Looking after the installed app: find problems, update, uninstall. Nothing printed here is private."""
import fcntl
import hashlib
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from . import background, gmail, secret_store
from .db import MIGRATIONS
from .setup import DATA, MODEL, engine_path, mac_problems, model_path
from .sync import AlreadyRunning, only_one

OK, NOTE, PROBLEM = "ok", "note", "PROBLEM"


class CannotDo(RuntimeError):
    pass


# ---------- doctor ----------
def _mac(data):
    stop, warn = mac_problems(data, free=shutil.disk_usage(Path.home()).free)
    for text in stop:
        yield PROBLEM, "This Mac", text
    for text in warn:
        yield NOTE, "This Mac", text
    if not stop and not warn:
        yield OK, "This Mac", "supported"


def _engine(data):
    path = engine_path(data)
    if not path:
        yield PROBLEM, "Model engine", "not installed. Run: card-bills setup"
        return
    try:
        works = subprocess.run([path, "--version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        works = False
    yield (OK, "Model engine", "works") if works else (PROBLEM, "Model engine", "does not start. Delete the engine folder, then run: card-bills setup")


def _model(data):
    path = model_path(data)
    if not path.exists():
        yield PROBLEM, "Model", "not downloaded. Run: card-bills setup"
    elif os.environ.get("CARD_BILLS_MODEL"):
        yield NOTE, "Model", "you chose your own model, which has not been tested"
    else:
        good = path.stat().st_size == MODEL.size
        if good:
            with open(path, "rb") as f:
                good = hashlib.file_digest(f, "sha256").hexdigest() == MODEL.sha256
        yield (OK, "Model", "complete") if good else (PROBLEM, "Model", "damaged. Delete the models folder, then run: card-bills setup")


def _ago(iso):
    minutes = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() // 60))
    n, unit = (minutes, "minute") if minutes < 60 else (minutes // 60, "hour") if minutes < 2880 else (minutes // 1440, "day")
    return f"{n} {unit}{'' if n == 1 else 's'} ago"


def _database(data):
    path = data / "bills.db"
    if not path.exists():
        yield NOTE, "Saved bills", "none yet"
        return
    con = sqlite3.connect(path)  # not Database(), which would upgrade it
    try:
        found = con.execute("PRAGMA user_version").fetchone()[0]
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            yield PROBLEM, "Saved bills", "the file is damaged. The .bak files beside it are older copies"
            return
        if found > len(MIGRATIONS):
            yield PROBLEM, "Saved bills", "made by a newer version. Run: card-bills update"
            return
        yield OK, "Saved bills", "readable"
        settings = dict(con.execute("SELECT key, value FROM settings WHERE key IN ('last_sync', 'last_problem')"))
        yield (OK, "Last full check", _ago(settings["last_sync"])) if settings.get("last_sync") else (NOTE, "Last full check", "none has finished yet")
        if settings.get("last_problem"):  # only the kind of error is ever saved
            yield NOTE, "Last background check", f"failed ({settings['last_problem']}). It tries again by itself"
    except sqlite3.Error:
        yield PROBLEM, "Saved bills", "the file cannot be read. The .bak files beside it are older copies"
    finally:
        con.close()


def _gmail(data):
    try:
        gmail.check()
        yield OK, "Gmail", "connected"
    except gmail.ApiOff:
        yield PROBLEM, "Gmail", "the Gmail API is off. Turn it on with step 3 of: card-bills setup"
    except gmail.Disconnected:
        yield PROBLEM, "Gmail", "not connected. Run: card-bills setup"
    except Exception as e:
        yield PROBLEM, "Gmail", f"could not be reached ({type(e).__name__}). Check your connection"


def _schedule(data):
    if not background.is_on():
        yield NOTE, "Automatic checks", "off. To turn them on: card-bills auto on"
        return
    program = Path(plistlib.loads(background.PLIST.read_bytes())["ProgramArguments"][0])
    yield (OK, "Automatic checks", "on") if program.exists() else (PROBLEM, "Automatic checks", "point to a missing app. Run: card-bills auto on")


def doctor(data=DATA, out=print):
    """Returns the number of problems."""
    out(f"Card Bills {version('card-bills')}")
    problems = 0
    for check in (_mac, _engine, _model, _database, _gmail, _schedule):
        try:
            for state, name, text in check(data):
                problems += state == PROBLEM
                out(f"{state:8} {name}: {text}")
        except Exception as e:  # one broken check must not hide the others; the message could be private
            problems += 1
            out(f"{PROBLEM:8} {check.__name__[1:]}: could not be tested ({type(e).__name__})")
    out("Everything works." if not problems else f"{problems} problem{'' if problems == 1 else 's'} found.")
    return problems


# ---------- one thing at a time ----------
@contextmanager
def page_open(data=DATA):
    """Held while the web page is served. Yields a function that says whether it has been asked to stop."""
    data.mkdir(parents=True, exist_ok=True)
    began, stop = time.time(), data / "page.stop"

    def asked_to_stop():
        try:
            return stop.stat().st_mtime >= began
        except FileNotFoundError:
            return False
    with open(data / "page.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CannotDo("Card Bills is being updated or removed. Try again in a minute.") from None
        yield asked_to_stop


@contextmanager
def app_stopped(data=DATA, wait=15):
    """Closes the web page, and keeps new pages and checks from starting."""
    data.mkdir(parents=True, exist_ok=True)
    stop = data / "page.stop"
    try:
        with only_one(data / "bills.lock"), open(data / "page.lock", "w") as f:
            stop.touch()
            give_up = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > give_up:
                        raise CannotDo("the Card Bills page is still open. Close it, then try again.") from None
                    time.sleep(0.3)
            yield
    except AlreadyRunning:
        raise CannotDo("your email is being checked. Try again when it finishes.") from None
    finally:
        stop.unlink(missing_ok=True)


def _uv(data):
    """The uv command, and proof that this copy was installed with it."""
    if not (Path(sys.prefix) / "uv-receipt.toml").exists():
        raise CannotDo("this copy was not installed with install.sh, so it cannot update or remove itself.")
    ours = data / "bin/uv"
    uv = shutil.which("uv") or (str(ours) if ours.exists() else None)
    if not uv:
        raise CannotDo("uv was not found. Run install.sh again.")

    def run(*args):
        r = subprocess.run([uv, "tool", *args], capture_output=True, text=True, env={**os.environ, "UV_TOOL_DIR": str(Path(sys.prefix).parent)})
        if r.returncode:
            raise CannotDo(f"uv reported a problem:\n{r.stderr.strip()}")
    return run


# ---------- update ----------
def update(data=DATA, out=print):
    uv = _uv(data)
    before = version("card-bills")
    with app_stopped(data):
        out("Updating...")
        uv("upgrade", "card-bills", "--reinstall-package", "card-bills")
    program = Path(sys.argv[0]).absolute()
    after = subprocess.run([program, "--version"], capture_output=True, text=True).stdout.strip() or "unknown"
    out(f"Updated from {before} to {after}." if after != before else f"Reinstalled version {after}.")
    out("Checking that everything works...")
    sys.stdout.flush()
    return subprocess.run([program, "doctor"]).returncode  # the new version looks at itself


# ---------- uninstall ----------
def database_files(data):
    return [p for pattern in ("bills.db*", "bills.*.bak") for p in data.glob(pattern)]


def uninstall(keep_data=False, data=DATA, out=print, ask=input):
    uv = _uv(data)
    out("This removes from your Mac:")
    out("  - the Card Bills app and its automatic checks")
    out("  - the downloaded model and its engine")
    if keep_data:
        out("It keeps your saved bills, PDF passwords and Gmail login.")
    else:
        out("  - your saved bills, PDF passwords and Gmail login. This cannot be undone")
    out("Your emails in Gmail are not touched.")
    try:
        answer = ask('Type "uninstall" to continue: ')
    except EOFError:
        answer = ""
    if answer.strip().lower() != "uninstall":
        out("Nothing was removed.")
        return
    background.turn_off()
    with app_stopped(data):
        background.remove_app()
        if not keep_data:
            secret_store.delete_all()
            for p in database_files(data):
                p.unlink()
        # Only files that Card Bills made. Anything else in the folder stays.
        for p in (data / "models").glob(MODEL.name + "*"):
            p.unlink()
        shutil.rmtree(data / "engine", ignore_errors=True)
        uv("uninstall", "card-bills")  # after this, nothing new can be imported
        for name in ("uv", "uvx"):
            (data / "bin" / name).unlink(missing_ok=True)
        for name in ("bills.lock", "page.lock", "page.stop"):
            (data / name).unlink(missing_ok=True)
    for folder in (data / "models", data / "bin", data):
        if folder.exists() and not any(folder.iterdir()):
            folder.rmdir()
    out("Card Bills was removed.")
    if data.exists():
        out(f"Still there: {data}")
    if not keep_data:
        out("To also end its access at Google, remove it at https://myaccount.google.com/connections")
