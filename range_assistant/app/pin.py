"""Optional app PIN.

Stored in /data/security.json, outside the database, so it is never part of a
backup zip and a restore does not change it. Home Assistant backups of /data
do include it. The add-on option reset_pin clears it at startup.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from app.errors import BadInput

COOKIE = "ra_unlock"
HEADER = "x-ra-unlock"
TOKEN_TTL = 12 * 3600
ITERATIONS = 200_000
PIN_RE = re.compile(r"^\d{4,8}$")
OPEN_PATHS = {"/api/health", "/api/pin/status", "/api/pin/unlock", "/api/pin/lock"}


class Locked(Exception):
    pass


class PinStore:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "security.json"
        self._lock = threading.Lock()
        self._fails = 0
        self._until = 0.0

    # storage
    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    @property
    def enabled(self) -> bool:
        return bool(self._read().get("pin_hash"))

    @staticmethod
    def _hash(pin: str, salt: str, iterations: int) -> str:
        return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), iterations).hex()

    def _matches(self, pin: str) -> bool:
        data = self._read()
        if not data.get("pin_hash"):
            return True
        digest = self._hash(str(pin or ""), data["salt"], int(data.get("iterations", ITERATIONS)))
        return hmac.compare_digest(digest, data["pin_hash"])

    # rate limit: 5 free tries, then 30 s, doubling to 15 min
    def wait_seconds(self) -> int:
        return max(0, int(self._until - time.monotonic() + 0.999))

    def verify(self, pin: str) -> bool:
        with self._lock:
            if self.wait_seconds():
                raise Locked(self.wait_seconds())
            if self._matches(pin):
                self._fails = 0
                return True
            self._fails += 1
            if self._fails >= 5:
                self._until = time.monotonic() + min(900, 30 * 2 ** (self._fails - 5))
            return False

    def set_pin(self, pin: str, current: str | None) -> None:
        if not PIN_RE.match(str(pin or "")):
            raise BadInput("Use 4 to 8 digits")
        if self.enabled and not self.verify(current or ""):
            raise BadInput("Current PIN is wrong")
        salt = secrets.token_hex(16)
        self._write({"pin_hash": self._hash(pin, salt, ITERATIONS), "salt": salt, "iterations": ITERATIONS, "secret": secrets.token_hex(32)})

    def remove(self, current: str | None) -> None:
        if self.enabled and not self.verify(current or ""):
            raise BadInput("Current PIN is wrong")
        self.clear()

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        self._fails = 0
        self._until = 0.0

    # unlock tokens: "<expiry>.<hmac>", invalid once the PIN changes
    def token(self) -> str:
        secret = self._read().get("secret", "")
        expiry = str(int(time.time()) + TOKEN_TTL)
        mac = hmac.new(bytes.fromhex(secret), expiry.encode(), hashlib.sha256).hexdigest()
        return f"{expiry}.{mac}"

    def token_ok(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        secret = self._read().get("secret")
        if not secret:
            return False
        expiry, mac = token.split(".", 1)
        if not expiry.isdigit() or int(expiry) < time.time():
            return False
        good = hmac.new(bytes.fromhex(secret), expiry.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(good, mac)
