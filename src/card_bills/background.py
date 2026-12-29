"""Mac services: run the check on a schedule, and show notifications."""
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.card-bills.sync"
PLIST = Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
EVERY_SECONDS = 15 * 60
# macOS stops background jobs from reading these folders.
PRIVATE_FOLDERS = ("Desktop", "Documents", "Downloads")


class CannotSchedule(Exception):
    pass


def job(program, llama_server):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(program), "sync", "--background"],
        "StartInterval": EVERY_SECONDS,  # a check missed while asleep runs once after waking
        "RunAtLoad": True,
        "EnvironmentVariables": {"PATH": f"{Path(llama_server).parent}:/usr/bin:/bin"},
        "LowPriorityIO": True,
        "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null",
    }


def _in_private_folder(path):
    return any(Path(path).is_relative_to(Path.home() / f) for f in PRIVATE_FOLDERS)


def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def turn_on(model, llama_server):
    program = Path(sys.argv[0]).absolute()
    if not llama_server:
        raise CannotSchedule("the model engine is not installed")
    if not Path(model).exists():
        raise CannotSchedule("the model has not been downloaded")
    for path in (program, sys.prefix, Path(model).resolve()):
        if _in_private_folder(path):
            raise CannotSchedule(f"macOS will not let background checks use {path}. Install the app first; see docs/install.md")
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    PLIST.write_bytes(plistlib.dumps(job(program, llama_server)))
    r = _launchctl("bootstrap", f"gui/{os.getuid()}", str(PLIST))
    if r.returncode:
        PLIST.unlink()
        raise CannotSchedule(f"macOS refused the schedule ({r.stderr.strip()})")


def check_now():
    _launchctl("kickstart", f"gui/{os.getuid()}/{LABEL}")


def turn_off():
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    PLIST.unlink(missing_ok=True)


def is_on():
    return PLIST.exists() and _launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode == 0


def notify(title, text):
    # The words are passed as arguments, never as part of the script, so they cannot run as code.
    script = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
    subprocess.run(["osascript", "-e", script, title, text], capture_output=True, timeout=20)


def bill_message(names):
    """No amounts, because notifications can appear on a locked screen."""
    if len(names) == 1:
        return "New card bill", f"{names[0]}. Open Card Bills to see the amount and due date."
    if len(names) <= 3:
        return f"{len(names)} new card bills", f"{', '.join(names)}. Open Card Bills to see them."
    return f"{len(names)} new card bills", "Open Card Bills to see them."


def make_app(program, folder=Path.home() / "Applications"):
    """A small app to double-click, so that nobody needs Terminal after installing."""
    app = folder / "Card Bills.app"
    run = app / "Contents/MacOS/card-bills"
    run.parent.mkdir(parents=True, exist_ok=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Card Bills", "CFBundleIdentifier": "io.github.card-bills", "CFBundleExecutable": "card-bills",
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "0.1.0", "LSUIElement": True}))
    run.write_text(f"#!/bin/sh\nexec {shlex.quote(str(program))} open --quit-when-idle\n")
    run.chmod(0o755)
    return app


def remove_app(folder=Path.home() / "Applications"):
    app = folder / "Card Bills.app"
    try:
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return
    if info.get("CFBundleIdentifier") == "io.github.card-bills":  # not another app with the same name
        shutil.rmtree(app)
