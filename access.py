"""Reaching Local Coder from your other devices: password, sign-ins and Tailscale.

Tailscale is a private network between your own devices. Nothing is opened to the public
internet, and the connection is encrypted. The password is a second lock on top of that.
"""
import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
import threading
import time

from common import ToolError

PORT = 8443                       # not 443, so an existing "tailscale serve" keeps working
STAY_SIGNED_IN = 30 * 86400


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Access:
    def __init__(self, config):
        self.config, self.failures, self.locked_until = config, 0, 0
        self.lock, self.host = threading.Lock(), ""

    @property
    def required(self):
        return bool(self.config["remote"])

    @staticmethod
    def _hash(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()

    def set_password(self, password):
        if len(password) < 10:
            raise ToolError("Use a password of at least 10 characters: it protects your computer.")
        salt = secrets.token_hex(16)
        self.config.save(password={"salt": salt, "hash": self._hash(password, salt)}, sessions={})

    def sign_in(self, password):
        """Returns a session token. Slows down guessing."""
        with self.lock:
            if time.time() < self.locked_until:
                raise ToolError("Too many wrong passwords. Wait a minute and try again.")
            saved = self.config.get("password")
            if not saved or not hmac.compare_digest(self._hash(password, saved["salt"]), saved["hash"]):
                self.failures += 1
                if self.failures >= 5:
                    self.failures, self.locked_until = 0, time.time() + 60
                raise ToolError("Wrong password.")
            self.failures = 0
        return self.new_session()

    def new_session(self):
        token, now = secrets.token_urlsafe(32), time.time()
        live = {k: v for k, v in self.config.get("sessions", {}).items() if v > now}
        self.config.save(sessions={**live, digest(token): now + STAY_SIGNED_IN})
        return token

    def signed_in(self, token):
        return not self.required or \
            self.config.get("sessions", {}).get(digest(token or ""), 0) > time.time()

    # ---- Tailscale

    @staticmethod
    def exe():
        for p in (shutil.which("tailscale"), r"C:\Program Files\Tailscale\tailscale.exe",
                  "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
            if p and os.path.exists(p):
                return p
        raise ToolError("Install Tailscale on this computer and on your phone or laptop, and sign "
                        "in to the same account on both: https://tailscale.com/download")

    def _tailscale(self, *args):
        try:
            r = subprocess.run([self.exe(), *args], capture_output=True, text=True, errors="replace",
                               stdin=subprocess.DEVNULL, timeout=20)
        except subprocess.TimeoutExpired as e:
            # It waits here, showing a link, while HTTPS is not yet switched on for the account.
            text = "".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else x
                           for x in (e.stdout, e.stderr) if x)
            raise ToolError(f"Tailscale needs your OK first. {text.strip()}") from None
        if r.returncode:
            raise ToolError(f"Tailscale: {(r.stderr or r.stdout).strip()}")
        return r.stdout

    def connect(self, port):
        """Publish the app inside the private network. Returns its address."""
        status = json.loads(self._tailscale("status", "--json"))
        if status.get("BackendState") != "Running":
            raise ToolError("Tailscale is installed but not connected. Open it and sign in.")
        name = status["Self"]["DNSName"].rstrip(".")
        self._tailscale("serve", "--bg", f"--https={PORT}", f"http://127.0.0.1:{port}")
        self.host = f"{name}:{PORT}"
        return self.host

    def disconnect(self):
        if self.host:
            self.host = ""
            try:
                self._tailscale("serve", f"--https={PORT}", "off")
            except (ToolError, OSError):
                pass
