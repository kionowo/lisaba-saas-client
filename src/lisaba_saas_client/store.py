"""Where a signed-in terminal keeps its session.

``~/.config/<product>/session.json``, mode 0600, one file per product. The
directory is the one the products already use for durable per-user state — it
survives a container rebuild, which a scratch directory does not.

**A token, not a licence key.** They are different things and they live
differently: the session says WHO you are and expires in hours; the licence
says what the organisation has paid for and is the engine's business. A CLI
talking to a hosted gateway needs the first. An engine running in a customer's
own estate, offline, needs the second — which is why both exist.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Optional

#: Treat a token expiring within this window as already gone, so a command does
#: not start with a credential that dies halfway through.
EXPIRY_SKEW_SECONDS = 60


def session_path(product: str) -> Path:
    """``~/.config/<product>/session.json``."""
    return Path.home() / ".config" / product / "session.json"


def save_session(
    product: str,
    *,
    access_token: str,
    gateway: str,
    tenant_id: Optional[str] = None,
    user_id: Optional[str] = None,
    expires_at: Optional[float] = None,
    refresh_token: Optional[str] = None,
) -> Path:
    """Write the session, readable by nobody else.

    The file is created with 0600 BEFORE anything is written to it. Writing
    first and chmod-ing after leaves a window where the token is world-readable
    on a shared machine, and that window is all an attacker needs.
    """
    path = session_path(product)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "access_token": access_token,
                "gateway": gateway.rstrip("/"),
                "tenant_id": tenant_id,
                "user_id": user_id,
                "expires_at": expires_at,
                "refresh_token": refresh_token,
            },
            handle,
        )
    os.chmod(path, 0o600)
    return path


def load_session(product: str) -> Optional[dict[str, Any]]:
    """The cached session, or ``None`` when there is none or it is unreadable."""
    path = session_path(product)
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None


def usable_session(product: str) -> Optional[dict[str, Any]]:
    """The cached session, only while it still has time on it."""
    data = load_session(product)
    if not data or not data.get("access_token"):
        return None
    expires_at = data.get("expires_at")
    if expires_at and float(expires_at) - EXPIRY_SKEW_SECONDS <= time.time():
        return None
    return data


def current_session(product: str) -> Optional[dict[str, Any]]:
    """The session to use right now, renewing it silently if it has run out.

    **This is what makes an afternoon's work possible.** A session lasts an
    hour; a person working through the afternoon met three browser windows,
    because a terminal has none of the cookies that make a web console renew
    invisibly. This asks the gateway instead, and the gateway asks the identity
    provider — so somebody who has been disabled is refused rather than
    renewed.

    Returns ``None`` when there is nothing cached, when the renewal is refused,
    or when the gateway cannot be reached. The caller's job is then to say
    "sign in again", which is true in all three cases.
    """
    live = usable_session(product)
    if live is not None:
        return live
    data = load_session(product)
    if not data or not data.get("refresh_token"):
        return None
    from lisaba_saas_client.client import LoginError, refresh_session

    try:
        renewed = refresh_session(
            data["gateway"], data["refresh_token"], tenant_id=data.get("tenant_id")
        )
    except LoginError:
        # Refused or unreachable. Both mean the same thing to whoever is
        # typing: sign in again.
        return None
    save_session(
        product,
        access_token=renewed.access_token,
        gateway=data["gateway"],
        tenant_id=renewed.tenant_id,
        user_id=renewed.user_id,
        expires_at=renewed.expires_at,
        refresh_token=renewed.refresh_token,
    )
    return load_session(product)


def clear_session(product: str) -> bool:
    """Remove the file. ``True`` when there was one."""
    try:
        session_path(product).unlink()
        return True
    except FileNotFoundError:
        return False


def licence_path(product: str) -> Path:
    """``~/.config/<product>/license.env``.

    Beside the session and not in it, because they answer different questions
    and die at different times: a session expires in an hour, a licence lasts
    as long as the subscription. Written as `NAME=value` so a shell can source
    it and a container can mount it — which is what an engine running in a
    customer's own estate does with it.
    """
    return Path.home() / ".config" / product / "license.env"


def save_licence(product: str, *, env_var: str, key: str) -> Path:
    """Write the licence key 0600, atomically, and return where it went.

    Same shape as :func:`save_session`: opened with the mode rather than
    chmod-ed after, so there is no window where a key is world-readable.
    """
    path = licence_path(product)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"{env_var}={key}\n")
    return path


def load_licence(product: str, *, env_var: str) -> Optional[str]:
    """The stored licence key, or ``None``.

    The ENVIRONMENT wins wherever it is set: an operator exporting the variable
    for one command is saying something deliberate, and a file quietly
    overriding it would be the surprise.
    """
    from_env = os.environ.get(env_var)
    if from_env:
        return from_env

    path = licence_path(product)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() == env_var:
            return value.strip().strip('"').strip("'") or None
    return None


def clear_licence(product: str) -> bool:
    """Forget the stored licence. True when there was one."""
    try:
        licence_path(product).unlink()
        return True
    except OSError:
        return False
