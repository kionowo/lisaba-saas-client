"""Signing in to a gateway from a terminal, for every product's CLI.

One implementation of a flow six products need. See ``docs/CLI_ACCOUNT_CONTRACT.md``
in this repository for the wire contract, which is what a CLI written in another language follows.
"""

from lisaba_saas_client.client import (
    DeviceLogin,
    LoginError,
    Session,
    build_login_url,
    decode_claims,
    exchange_code,
    login_via_browser,
    logout,
    poll_device_login,
    refresh_session,
    start_device_login,
    session_from_code,
    whoami,
)
from lisaba_saas_client.commands import build_account_commands
from lisaba_saas_client.purchase import (
    Plan,
    PurchaseError,
    list_plans,
)
from lisaba_saas_client.store import (
    clear_session,
    current_session,
    load_session,
    save_session,
    session_path,
    usable_session,
)

__all__ = [
    "DeviceLogin", "LoginError", "Session", "build_login_url", "decode_claims", "exchange_code",
    "login_via_browser", "logout", "poll_device_login", "refresh_session",
    "session_from_code",
    "start_device_login", "whoami",
    "build_account_commands",
    "Plan", "PurchaseError", "list_plans",
    "clear_session", "current_session", "load_session", "save_session", "session_path", "usable_session",
]
