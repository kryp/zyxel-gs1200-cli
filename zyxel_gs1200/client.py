"""Low-level HTTP client for the Zyxel GS1200-8 web interface.

The switch (unlike the separate ``(X)GS-1200`` v2 product's ``cgi/get.cgi`` +
RSA protocol used by ``ctu-vras/zyxel_gs1200_snmp_agent``) authenticates with a
weak client-side password obfuscation and serves state as static ``*_data.js``
files. Config is changed by POSTing form data to ``*.cgi`` endpoints. See the
package README for the full endpoint map.

Two login generations are supported, selected by ``firmware``:

- ``secure`` -- Patch 3 (``V2.00(ABME.3)C0``) and later. Its "web access
  security" update issues a session ``token`` cookie on a successful login; the
  logged-out landing page sets only an already-expired placeholder token. Login
  success is therefore detected by a live ``token`` cookie in the session jar.
- ``legacy`` -- pre-Patch-3 firmware, which had no token cookie; success/failure
  is read from the response body text.

The obfuscation (``encrypt_password``) is identical across both generations.
"""

from __future__ import annotations

import random
from typing import Any

import requests

_LETTERS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


class Gs1200Error(RuntimeError):
    """Raised for login failures and unexpected switch responses."""


def encrypt_password(password: str, rng: random.Random | None = None) -> str:
    """Reproduce the firmware's ``encryptString`` obfuscation.

    For each character, emit one random ``[0-9a-zA-Z]`` filler followed by
    ``chr(ord(c) - len(password))``; append one trailing filler. This is a port
    of the JavaScript ``encryptString`` (and the Go ``EncryptPassword`` in
    ``robinelfrink/gs1200-exporter``) -- it is obfuscation, not real encryption.
    """
    r = rng or random.Random()
    n = len(password)
    out = []
    for i in range(n + 1):
        out.append(r.choice(_LETTERS))
        if i < n:
            out.append(chr(ord(password[i]) - n))
    return "".join(out)


class GS1200Client:
    """A logged-in session against the switch. Use as a context manager."""

    def __init__(
        self,
        ipaddress: str,
        password: str,
        *,
        firmware: str = "secure",
        timeout: float = 10.0,
    ):
        self.base = f"http://{ipaddress}"
        self.password = password
        self.firmware = firmware
        self.timeout = timeout
        self.session = requests.Session()
        self.logged_in = False

    # -- session lifecycle -------------------------------------------------- #
    def login(self) -> None:
        resp = self.session.post(
            f"{self.base}/login.cgi",
            data={"password": encrypt_password(self.password)},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        body = resp.text

        if self.firmware == "secure":
            # Patch 3+ issues a live ``token`` cookie only on success; requests
            # drops the logged-out placeholder (expired). The literal string
            # "Incorrect password" lives in every login page's sign_in() JS, so
            # it cannot be used to detect failure here.
            if "token" in self.session.cookies:
                self.logged_in = True
                return
            if "logged in already" in body or "If a user is logged in already" in body:
                raise Gs1200Error(
                    "Login failed: another session is active (close the web UI and retry)."
                )
            raise Gs1200Error("Login failed: incorrect password.")

        # legacy (pre-Patch-3): success/failure from the response body text.
        if "Incorrect password" in body:
            raise Gs1200Error("Login failed: incorrect password.")
        if "logged in already" in body or "If a user is logged in already" in body:
            raise Gs1200Error(
                "Login failed: another session is active (close the web UI and retry)."
            )
        self.logged_in = True

    def logout(self) -> None:
        if not self.logged_in:
            return
        try:
            self.session.get(f"{self.base}/logout.html", timeout=self.timeout)
        except requests.RequestException:
            pass
        finally:
            self.logged_in = False

    def __enter__(self) -> "GS1200Client":
        self.login()
        return self

    def __exit__(self, *exc: object) -> None:
        self.logout()

    # -- reads / writes ----------------------------------------------------- #
    def get_js(self, name: str) -> str:
        """Fetch a ``*_data.js`` file's text, verifying the session is alive."""
        resp = self.session.get(f"{self.base}/{name}", timeout=self.timeout)
        resp.raise_for_status()
        text = resp.text
        if 'name="login"' in text or "function sign_in" in text:
            raise Gs1200Error(
                f"Session expired or not authenticated while fetching {name}."
            )
        return text

    def post_cgi(self, endpoint: str, data: dict[str, Any]) -> requests.Response:
        """POST form ``data`` to a ``*.cgi`` write endpoint."""
        resp = self.session.post(
            f"{self.base}/{endpoint}", data=data, timeout=self.timeout
        )
        resp.raise_for_status()
        return resp
