"""What a gateway sells, and a licence key presented to it, from a terminal.

Buying itself is not here. The sign-up, the Terms and the payment happen on
the product's pricing page, in the browser, which `account buy` opens.

**What this does NOT do is fetch a licence key.** The engine surfaces a key's
plaintext exactly once, at delivery, and the gateway spends that on the
customer's mail. Afterwards only a hash exists — by design. The terminal's
credential is the session token; the licence is what the organisation holds,
and the two answer different questions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import re

import httpx

from lisaba_envelope import engine_reason, engine_refusal_text

PLANS_PATH = "/api/v1/billing/plans"


class PurchaseError(RuntimeError):
    """The gateway refused a step, and its wording is carried through."""


_PRICE_KEY = re.compile(r"^price_(?P<term>[a-z]+)_(?P<currency>[a-z]{3})$")


@dataclass
class Plan:
    """One purchasable offer, as the gateway describes it."""

    code: str
    name: Optional[str]
    raw: dict[str, Any]
    description: str = ""

    def price_id(self, term: str = "monthly") -> Optional[str]:
        """The identifier for a term, or ``None`` when the offer has no price.

        The price identifier is NEVER built here. Which price belongs to which
        plan is the catalogue's answer, and a client that composed one could
        aim a European price at the wrong account — a failure that lands on the
        buyer, not on us.
        """
        prices = self.raw.get("prices")
        if isinstance(prices, dict):
            value = prices.get(term)
            if isinstance(value, dict):
                return value.get("id") or value.get("price_id")
            if isinstance(value, str):
                return value
        return self.raw.get(f"price_id_{term}") or None

    def amount(self, term: str = "monthly") -> Optional[tuple[float, str]]:
        """What a term costs and in what currency, or ``None`` if unpriced.

        Both the number and the currency come from the gateway. A tariff
        written into a client is a tariff that goes stale in the field, where
        nobody can correct it — the buyer then reads one price and is charged
        another.
        """
        prices = self.raw.get("prices")
        if isinstance(prices, dict):
            value = prices.get(term)
            if isinstance(value, dict) and value.get("amount") is not None:
                return float(value["amount"]), str(value.get("currency") or "").upper()
        for key, value in self.raw.items():
            match = _PRICE_KEY.match(key)
            if match and match.group("term") == term and value is not None:
                return float(value), match.group("currency").upper()
        return None


def _refuse(resp: httpx.Response) -> PurchaseError:
    """The gateway's own sentence, not ours.

    It knows whether an address is rate-limited, a code is wrong or a plan is
    not on sale; inventing a message here would replace a true answer with a
    guess.

    But only when it answered. A body that is not JSON did not come from the
    application — it is the edge in front of it, and printing it put ninety
    lines of an error page, a stylesheet link and a support ray id into a
    terminal where one sentence belonged. The status is the whole message
    there, so that is what is said.
    """
    try:
        body = resp.json()
    except Exception:
        body = None

    if not isinstance(body, dict):
        edge = (
            " — that is the edge in front of it, not the service itself"
            if resp.status_code in (502, 503, 504)
            else ""
        )
        return PurchaseError(
            f"the gateway answered HTTP {resp.status_code} and no message{edge}"
        )

    # `message` first: the gateway's envelope, and the engine's once it moves
    # to it. `error` is only a fallback — on the envelope it is a kind such as
    # `bad_request`, which is not a sentence anybody should be shown.
    detail = engine_refusal_text(body)
    reason = engine_reason(body)
    if reason:
        return PurchaseError(f"{detail} [{reason}]")
    return PurchaseError(detail or f"the gateway refused (HTTP {resp.status_code})")


def list_plans(gateway: str, *, timeout: float = 30.0) -> list[Plan]:
    """What this gateway sells, unauthenticated."""
    url = gateway.rstrip("/") + PLANS_PATH
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url)
    except httpx.HTTPError as exc:
        raise PurchaseError(f"could not reach {url}: {exc}") from exc
    if resp.status_code != 200:
        raise _refuse(resp)
    body = resp.json()
    items = body if isinstance(body, list) else body.get("plans") or body.get("items") or []
    return [
        Plan(code=str(item.get("code") or item.get("slug") or ""),
             name=item.get("display_name") or item.get("name"),
             description=item.get("description") or "",
             raw=item)
        for item in items
    ]


LICENCE_LOGIN_PATH = "/api/v1/auth/login"


def activate_licence(
    gateway: str, *, key: str, organisation: str, timeout: float = 30.0
) -> dict[str, Any]:
    """Present a licence key to the gateway and return what it says.

    This is not a format check. The gateway asks the engine, which is the only
    thing that knows whether a key is live, whose it is and what it bought —
    and the same call is what MOVES the organisation onto the plan they paid
    for. A key stored without it is a string in a file that nobody has ever
    agreed to.

    ``organisation`` is the customer's ORGANISATION name, and the gateway
    creates the tenant under it when the licence has none yet. It is not a
    machine name: passing a hostname here — which is what this did until it was
    caught by listing the tenants and finding one called "devcontainer" — names
    the customer's company after whatever laptop activated first.

    Returns the gateway's answer — the plan, the features, the tenant.
    """
    url = gateway.rstrip("/") + LICENCE_LOGIN_PATH
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json={"license_key": key, "name": organisation})
    except httpx.HTTPError as exc:
        raise PurchaseError(f"could not reach {url}: {exc}") from exc
    if resp.status_code // 100 != 2:
        raise _refuse(resp)
    body = resp.json()
    if not isinstance(body, dict):
        raise PurchaseError("the gateway accepted the licence but said nothing about it")
    return body
