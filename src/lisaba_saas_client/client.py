"""Sign in to a gateway from a terminal, and buy the first plan from one.

The flow, and why each step is where it is::

    login → the identity provider → callback → (loopback) one-time code
          → token exchange → a session Bearer

A transient ``127.0.0.1`` listener captures the code (RFC 8252 loopback
redirect), so nobody pastes a token into a shell — where it would land in the
history file and in ``ps``. ``open_browser=False`` prints the URL instead, and
``exchange_code`` finishes a login started elsewhere, for a host with no
browser at all.

**The tenant is not an argument any more.** It was required, which meant a
person had to know their organisation's UUID before they had proved anything —
and someone who has not bought yet has no organisation at all. The gateway
resolves it AFTER authentication, from the membership of whoever signed in.
Passing one still works for a customer running their own identity provider,
where there is no shared realm to fall back to.

This module ships in the foundation because six products need the same six
functions, and the first one to need them wrote them in its own tree.
"""

from __future__ import annotations

import base64
import http.server
import json
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Optional

import httpx

from lisaba_envelope import engine_refusal_text

#: Routes the foundation's OIDC router mounts on every gateway.
LOGIN_PATH = "/api/v1/auth/oidc/login"
EXCHANGE_PATH = "/api/v1/auth/oidc/token/exchange"
ME_PATH = "/api/v1/auth/oidc/me"
LOGOUT_PATH = "/api/v1/auth/oidc/logout"
REFRESH_PATH = "/api/v1/auth/oidc/refresh"
DEVICE_PATH = "/api/v1/auth/oidc/device"
DEVICE_TOKEN_PATH = "/api/v1/auth/oidc/device/token"


class LoginError(RuntimeError):
    """Any step of the sign-in flow failed."""


@dataclass
class Session:
    """What a successful sign-in yields."""

    access_token: str
    user_id: Optional[str]
    tenant_id: Optional[str]
    expires_at: Optional[float]
    #: Renews the session without another browser round trip. ``None`` when the
    #: identity provider issues no refresh token — absent is honest, a handle
    #: that fails the first time it is used is worse than none.
    refresh_token: Optional[str] = None


def decode_claims(token: str) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Read ``exp`` / ``sub`` / ``tenant_id`` out of the session token.

    **No signature check, deliberately.** The gateway is the authority on
    whether this token is good; this is here so the CLI can say "expires in
    12m" and "signed in as …" without a round trip. Nothing is authorised on
    the strength of it.
    """
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        return payload.get("exp"), payload.get("sub"), payload.get("tenant_id")
    except Exception:
        return None, None, None


def _session_from_token(
    token: str, fallback_tenant: Optional[str], refresh_token: Optional[str] = None
) -> Session:
    exp, sub, tid = decode_claims(token)
    return Session(
        access_token=token,
        user_id=sub,
        tenant_id=tid or fallback_tenant,
        expires_at=exp,
        refresh_token=refresh_token,
    )


def exchange_code(gateway: str, code: str, *, timeout: float = 30.0) -> tuple[str, Optional[str]]:
    """Trade the one-time code for the session Bearer and a renewal handle."""
    url = gateway.rstrip("/") + EXCHANGE_PATH
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json={"code": code})
    except httpx.HTTPError as exc:
        raise LoginError(f"could not reach {url}: {exc}") from exc
    if resp.status_code != 200:
        raise LoginError(f"token exchange failed ({resp.status_code}): {resp.text.strip()}")
    body = resp.json()
    token = body.get("access_token")
    if not token:
        raise LoginError("token exchange returned no access_token")
    return token, body.get("refresh_token")


def session_from_code(
    gateway: str, code: str, *, tenant_id: Optional[str] = None
) -> Session:
    """Finish a login started somewhere else — a host with no browser."""
    token, refresh = exchange_code(gateway, code)
    return _session_from_token(token, tenant_id, refresh)


class _CodeCatcher(http.server.BaseHTTPRequestHandler):
    """One request, one code, then done."""

    def do_GET(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler's API
        params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if "oidc_code" in params:
            self.server.oidc_code = params["oidc_code"][0]  # type: ignore[attr-defined]
            body = b"<h2>Signed in.</h2><p>You can close this tab and go back to the terminal.</p>"
        else:
            self.server.oidc_error = params.get("error", ["unknown"])[0]  # type: ignore[attr-defined]
            body = b"<h2>Sign-in failed.</h2><p>Go back to the terminal.</p>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<html><body>" + body + b"</body></html>")

    def log_message(self, *args: Any) -> None:
        """Silence. The default writes every request to stderr, over the CLI."""


def build_login_url(
    gateway: str, redirect_after: str, *, tenant_id: Optional[str] = None
) -> str:
    query: dict[str, str] = {"redirect_after": redirect_after}
    if tenant_id:
        query["tenant_id"] = tenant_id
    return gateway.rstrip("/") + LOGIN_PATH + "?" + urllib.parse.urlencode(query)


def login_via_browser(
    gateway: str,
    *,
    tenant_id: Optional[str] = None,
    timeout: float = 300.0,
    open_browser: bool = True,
    on_url: Optional[Callable[[str], None]] = None,
) -> Session:
    """The whole sign-in, from a terminal.

    Binds a loopback listener on a port the OS picks, sends the person to the
    gateway, waits for the redirect carrying the one-time code, and exchanges
    it. ``on_url`` receives the URL so the caller can print it — always, not
    only when the browser fails to open, because a browser that opens on the
    wrong profile looks exactly like one that did not open.
    """
    gateway = gateway.rstrip("/")
    server = http.server.HTTPServer(("127.0.0.1", 0), _CodeCatcher)
    server.oidc_code = None  # type: ignore[attr-defined]
    server.oidc_error = None  # type: ignore[attr-defined]
    server.timeout = 1.0
    port = server.server_address[1]
    login_url = build_login_url(
        gateway, f"http://127.0.0.1:{port}/callback", tenant_id=tenant_id
    )

    if on_url is not None:
        on_url(login_url)
    if open_browser:
        import webbrowser

        try:
            webbrowser.open(login_url)
        except Exception:
            pass  # no browser here; the URL is already on screen

    try:
        deadline = time.monotonic() + timeout
        while (
            server.oidc_code is None  # type: ignore[attr-defined]
            and server.oidc_error is None  # type: ignore[attr-defined]
            and time.monotonic() < deadline
        ):
            server.handle_request()
    finally:
        server.server_close()

    if server.oidc_error is not None:  # type: ignore[attr-defined]
        raise LoginError(f"the identity provider refused: {server.oidc_error}")  # type: ignore[attr-defined]
    if server.oidc_code is None:  # type: ignore[attr-defined]
        raise LoginError(f"nothing came back after {timeout:.0f}s")
    token, refresh = exchange_code(gateway, server.oidc_code)  # type: ignore[attr-defined]
    return _session_from_token(token, tenant_id, refresh)


def whoami(gateway: str, token: str, *, timeout: float = 30.0) -> dict:
    """Ask the gateway who this token says you are."""
    url = gateway.rstrip("/") + ME_PATH
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(url, headers={"Authorization": f"Bearer {token}"})
    if resp.status_code != 200:
        raise LoginError(f"the gateway refused the session ({resp.status_code})")
    return resp.json()


def logout(gateway: str, token: str, *, timeout: float = 30.0) -> None:
    """Revoke the session at the gateway.

    Best effort on purpose: the local file is cleared either way, so a network
    failure never leaves somebody believing they are signed out of a terminal
    that still holds a working token.
    """
    url = gateway.rstrip("/") + LOGOUT_PATH
    try:
        with httpx.Client(timeout=timeout) as client:
            client.post(url, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        pass


@dataclass
class DeviceLogin:
    """A sign-in waiting on somebody with a browser."""

    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int
    #: The same page with the code already in it (RFC 8628 §3.3.1). Offered
    #: beside the plain one, never instead: reading the code off one screen and
    #: typing it on another is the case this flow exists for.
    verification_uri_complete: Optional[str] = None


def start_device_login(
    gateway: str, *, tenant_id: Optional[str] = None, timeout: float = 30.0
) -> DeviceLogin:
    """Open a sign-in for a machine that cannot open a browser."""
    url = gateway.rstrip("/") + DEVICE_PATH
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json={"tenant_id": tenant_id})
    except httpx.HTTPError as exc:
        raise LoginError(f"could not reach {url}: {exc}") from exc
    if resp.status_code // 100 != 2:
        raise LoginError(f"the gateway would not start a sign-in ({resp.status_code})")
    body = resp.json()
    return DeviceLogin(
        device_code=body["device_code"],
        user_code=body["user_code"],
        verification_uri=body["verification_uri"],
        expires_in=int(body.get("expires_in", 600)),
        interval=int(body.get("interval", 5)),
        verification_uri_complete=body.get("verification_uri_complete"),
    )


def poll_device_login(
    gateway: str,
    pending: DeviceLogin,
    *,
    tenant_id: Optional[str] = None,
    on_wait: Optional[Callable[[int], None]] = None,
) -> Session:
    """Ask until the person has finished, or until the request dies.

    The gateway names the interval and this honours it: a client that picked
    its own would hammer the gateway, and one that ignored an ``expired``
    answer would poll a dead request forever.
    """
    url = gateway.rstrip("/") + DEVICE_TOKEN_PATH
    deadline = time.monotonic() + pending.expires_in
    interval = max(1, pending.interval)
    with httpx.Client(timeout=30.0) as client:
        while time.monotonic() < deadline:
            try:
                resp = client.post(url, json={"device_code": pending.device_code})
            except httpx.HTTPError as exc:
                raise LoginError(f"could not reach {url}: {exc}") from exc
            if resp.status_code // 100 != 2:
                raise LoginError(f"the gateway refused the poll ({resp.status_code})")
            body = resp.json()
            status_now = body.get("status")
            if status_now == "complete":
                return _session_from_token(
                    body["access_token"], tenant_id, body.get("refresh_token")
                )
            if status_now == "expired":
                raise LoginError("the sign-in expired before it was finished")
            interval = max(1, int(body.get("interval", interval)))
            if on_wait is not None:
                on_wait(interval)
            time.sleep(interval)
    raise LoginError("the sign-in expired before it was finished")


def refresh_session(
    gateway: str, refresh_token: str, *, tenant_id: Optional[str] = None,
    timeout: float = 30.0,
) -> Session:
    """Renew a session without opening a browser.

    The gateway asks the identity provider again, so this fails — loudly, with
    ``session_not_renewable`` — for somebody who has been disabled or removed.
    A renewal that could not fail would keep a dismissed colleague working.

    The handle rotates: the returned session carries a new one, and the old one
    is spent. Store what comes back or the next renewal is refused.
    """
    url = gateway.rstrip("/") + REFRESH_PATH
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json={"refresh_token": refresh_token})
    except httpx.HTTPError as exc:
        raise LoginError(f"could not reach {url}: {exc}") from exc
    if resp.status_code != 200:
        try:
            detail = engine_refusal_text(resp.json())
        except Exception:
            detail = resp.text.strip()
        raise LoginError(detail or f"the gateway would not renew ({resp.status_code})")
    body = resp.json()
    return _session_from_token(body["access_token"], tenant_id, body.get("refresh_token"))
