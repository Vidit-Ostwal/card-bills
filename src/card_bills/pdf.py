"""Reads PDF text in a separate, time-limited process, because PDFs are untrusted files."""
import io
import json
import subprocess
import sys

MAX_BYTES, MAX_PAGES, MAX_SECONDS = 10_000_000, 4, 20


def read_pdf(data, password=None):
    """Returns (status, text). Status is "ok", "locked" or "unreadable"."""
    if len(data) > MAX_BYTES:
        return "unreadable", ""
    # The password goes through stdin, so that it never shows in the process list.
    header = json.dumps({"password": password}).encode() + b"\n"
    try:
        done = subprocess.run([sys.executable, "-I", "-m", "card_bills.pdf"], input=header + data,
                              capture_output=True, timeout=MAX_SECONDS)
        out = json.loads(done.stdout)
        return out["status"], out["text"]
    except (subprocess.TimeoutExpired, ValueError, KeyError):
        return "unreadable", ""


def _worker():
    import resource

    from pypdf import PdfReader
    resource.setrlimit(resource.RLIMIT_CPU, (MAX_SECONDS, MAX_SECONDS))
    header, _, data = sys.stdin.buffer.read().partition(b"\n")
    password = json.loads(header)["password"]
    status, text = "unreadable", ""
    try:
        reader = PdfReader(io.BytesIO(data))
        # An empty password opens files that are only protected against editing.
        if reader.is_encrypted and not (reader.decrypt("") or (password and reader.decrypt(password))):
            status = "locked"
        else:
            text = "\n".join(p.extract_text() for p in reader.pages[:MAX_PAGES])
            status, text = ("ok", text) if text.strip() else ("unreadable", "")
    except Exception:  # any broken file is simply unreadable
        status, text = "unreadable", ""
    print(json.dumps({"status": status, "text": text}))


if __name__ == "__main__":
    _worker()
