"""The terminal shows a refusal the way the envelope reads it.

The parser is lisaba-envelope's, tested there. Here, the terminal's purchase
flow: the sentence from ``message`` (or ``error`` on the old engine), and the
code from ``reason`` only — so a customer is never shown ``bad_request``.
"""

from __future__ import annotations

import httpx
import pytest

from lisaba_saas_client import purchase

SENTENCE = "This provider cannot cancel at the end of the period."
REASON = "provider_cannot_cancel_at_period_end"

LEGACY = {"error": SENTENCE, "reason": REASON}
ENVELOPE = {
    "error": "bad_request",
    "message": SENTENCE,
    "status": 400,
    "reason": REASON,
}
BOTH = pytest.mark.parametrize("body", [LEGACY, ENVELOPE], ids=["legacy", "envelope"])


@BOTH
def test_the_terminal_shows_the_sentence_and_the_code(body):
    error = purchase._refuse(httpx.Response(400, json=body))
    assert str(error) == f"{SENTENCE} [{REASON}]"
