"""Runs the local model. Nothing here talks to anything except llama-server on this computer."""
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .prompts import FIND_GRAMMAR, FIND_PROMPT, LONG_NAMES, READ_GRAMMAR, READ_PROMPT, find_input, read_input


class ModelUnavailable(Exception):
    """The model could not run. The email is not at fault, so the sync stops and tries again later."""


@dataclass
class Amount:
    currency: str
    total_due: str | None
    minimum_due: str | None


@dataclass
class Extraction:
    is_bill: bool
    card_last4: str | None = None
    amounts: list[Amount] = field(default_factory=list)
    statement_date: str | None = None
    due_date: str | None = None

    @property
    def has_total(self):
        return any(a.total_due for a in self.amounts)


class LocalModel:
    """Starts llama-server on first use. Use as a context manager so that it always stops."""

    def __init__(self, path, log_path=None, context=8192, engine="llama-server"):
        self.engine = engine or "llama-server"
        self.path, self.log_path, self.context = Path(path), log_path, context
        self.process = self.log = None
        self.load_seconds = 0.0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def start(self):
        if self.process and self.process.poll() is None:
            return
        self.close()
        if not self.path.exists():
            raise ModelUnavailable(f"model file not found: {self.path}")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.key = secrets.token_urlsafe(24)
        self.log = open(self.log_path or os.devnull, "w")
        started = time.time()
        try:
            self.process = subprocess.Popen(
                [self.engine, "-m", str(self.path), "--host", "127.0.0.1", "--port", str(self.port),
                 "-c", str(self.context), "-np", "1", "-ngl", "99", "--no-webui"],
                stdout=self.log, stderr=self.log, env={**os.environ, "LLAMA_API_KEY": self.key})
        except FileNotFoundError as e:
            raise ModelUnavailable("llama-server is not installed") from e
        while True:
            if self.process.poll() is not None:
                raise ModelUnavailable("llama-server stopped while starting")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                pass
            if time.time() - started > 180:
                self.close()
                raise ModelUnavailable("llama-server did not become ready")
            time.sleep(0.3)
        self.load_seconds = time.time() - started

    def close(self):
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(20)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.log:
            self.log.close()
        self.process = self.log = None

    def ask(self, system, user, grammar, max_tokens):
        self.start()
        body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0, "seed": 1, "max_tokens": max_tokens,
                "chat_template_kwargs": {"enable_thinking": False}, "grammar": grammar}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                answer = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code >= 500:
                raise ModelUnavailable(f"llama-server error {e.code}") from e
            raise ValueError(f"llama-server refused the request ({e.code})") from e
        except OSError as e:
            raise ModelUnavailable("llama-server did not answer") from e
        return json.loads(answer["choices"][0]["message"]["content"])

    # The two questions the app asks
    def is_likely_bill(self, sender, subject, snippet):
        return self.ask(FIND_PROMPT, find_input(sender, subject, snippet), FIND_GRAMMAR, 40)["likely"]

    def read(self, received, sender, subject, text, source="Email"):
        raw = self.ask(READ_PROMPT, read_input(received, sender, subject, text, source), READ_GRAMMAR, 400)

        def tidy(d):  # long names, and "" means missing
            return {LONG_NAMES.get(k, k): None if v == "" else v for k, v in d.items()}
        got = tidy(raw)
        got["amounts"] = [a for a in (Amount(**tidy(x)) for x in raw["amounts"]) if a.total_due or a.minimum_due]
        return Extraction(**got)
