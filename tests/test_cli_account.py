"""Signing in from a terminal, once, for six products.

The first product to need this wrote the whole loopback flow in its own tree
and required a `--tenant` its own gateway had already stopped needing. Five
more would have copied it, and a repair would have landed on one side.

What these pin is the shape a CLI in another language must match — see
`docs/CLI_ACCOUNT_CONTRACT.md`.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse

import pytest
from click.testing import CliRunner

from lisaba_saas_client import commands, purchase, store
from lisaba_saas_client import (
    Plan,
    build_account_commands,
    build_login_url,
    clear_session,
    decode_claims,
    load_session,
    save_session,
    session_path,
    usable_session,
)



class TestTheLoginUrl:
    def test_the_tenant_is_omitted_unless_asked_for(self):
        """A person signing in for the first time has no organisation, and the
        gateway resolves one from their membership afterwards. Requiring it was
        what made `login` impossible before you were a customer."""
        url = build_login_url("https://api.example.com/", "http://127.0.0.1:9/callback")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)

        assert "tenant_id" not in query
        assert query["redirect_after"] == ["http://127.0.0.1:9/callback"]

    def test_a_tenant_still_travels_when_one_is_named(self):
        """An organisation running its own identity provider needs it: there is
        no shared realm to fall back to."""
        url = build_login_url("https://api.example.com", "http://127.0.0.1:9/cb",
                              tenant_id="0d1e0a4e-0000-0000-0000-00000000abcd")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)

        assert query["tenant_id"] == ["0d1e0a4e-0000-0000-0000-00000000abcd"]

    def test_it_lands_on_the_route_every_gateway_mounts(self):
        assert build_login_url("https://g", "http://x").startswith(
            "https://g/api/v1/auth/oidc/login?"
        )


#: Windows has no POSIX permission bits: os.open(..., 0o600) and chmod change
#: nothing there, and a file under the profile is protected by the profile's
#: access control list instead. These tests assert the bits, so they hold
#: where the bits exist.
POSIX_ONLY = pytest.mark.skipif(
    os.name == "nt", reason="POSIX permission bits; Windows protects the profile by its ACL"
)


class TestTheSessionOnDisk:
    @POSIX_ONLY
    def test_it_is_written_unreadable_to_anyone_else(self, monkeypatch, tmp_path):
        """0600 from the moment the file exists. Writing first and chmod-ing
        after leaves a window where a token is world-readable, and that window
        is the whole attack."""
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

        path = save_session("probe", access_token="t", gateway="https://g")

        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
        assert path == session_path("probe")

    def test_each_product_keeps_its_own(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

        save_session("one", access_token="a", gateway="https://g")
        save_session("two", access_token="b", gateway="https://g")

        assert load_session("one")["access_token"] == "a"
        assert load_session("two")["access_token"] == "b"

    def test_an_expired_session_is_not_usable(self, monkeypatch, tmp_path):
        """A command must not start with a credential that dies mid-flight."""
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="t", gateway="https://g",
                     expires_at=time.time() + 5)

        assert usable_session("probe") is None, "5s left is inside the skew"

    def test_a_live_session_is_usable(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="t", gateway="https://g",
                     expires_at=time.time() + 3600)

        assert usable_session("probe")["access_token"] == "t"

    def test_missing_and_corrupt_both_read_as_absent(self, monkeypatch, tmp_path):
        """A truncated file is not a crash: it is somebody who has to sign in."""
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

        assert load_session("never-seen") is None

        p = session_path("probe")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{not json", encoding="utf-8")
        assert load_session("probe") is None

    def test_clearing_says_whether_there_was_one(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="t", gateway="https://g")

        assert clear_session("probe") is True
        assert clear_session("probe") is False


class TestTheClaimsItReads:
    def test_it_reads_them_without_verifying(self):
        """No signature check on purpose: the gateway is the authority. This
        exists so the CLI can say "expires in 12m" without a round trip, and
        nothing is authorised on the strength of it."""
        import base64

        payload = base64.urlsafe_b64encode(
            json.dumps({"exp": 42.0, "sub": "u1", "tenant_id": "t1"}).encode()
        ).decode().rstrip("=")

        assert decode_claims(f"h.{payload}.sig") == (42.0, "u1", "t1")

    @pytest.mark.parametrize("bad", ["", "not-a-jwt", "a.b", "a.!!!.c"])
    def test_a_token_it_cannot_read_yields_nothing_rather_than_raising(self, bad):
        assert decode_claims(bad) == (None, None, None)


class TestThePriceIsNeverComposed:
    def test_the_identifier_comes_from_the_catalogue(self):
        """A client that built a price identifier could aim one currency's
        price at another account, and that failure lands on the buyer."""
        plan = Plan(code="x", name="X", raw={"prices": {"monthly": {"id": "price_abc"}}})

        assert plan.price_id("monthly") == "price_abc"

    def test_an_offer_without_that_term_has_no_price(self):
        plan = Plan(code="x", name="X", raw={"prices": {"annual": {"id": "p"}}})

        assert plan.price_id("monthly") is None


class TestWhatAProductGains:
    def test_one_call_yields_the_five_commands(self):
        group = build_account_commands(product="probe", default_gateway="https://g")

        assert set(group.commands) == {"login", "status", "logout", "plans", "buy"}

    def test_a_product_that_sells_nothing_offers_no_way_to_buy(self):
        """Free, or sold only by contract: neither `plans` nor `buy`.

        A `buy` opening a page with nothing on it is a command that appears to
        lead somewhere and does not.
        """
        group = build_account_commands(
            product="probe", default_gateway="https://g", sells=False
        )

        assert set(group.commands) == {"login", "status", "logout"}
        assert "buy" not in (group.help or "")

    def test_the_gateway_variable_follows_the_product(self):
        group = build_account_commands(product="acme-tool", default_gateway="https://g")
        opt = next(o for o in group.commands["login"].params if o.name == "gateway")

        assert opt.envvar == "ACME_TOOL_SAAS_URL"


# ---------------------------------------------------------------------------
# The whole flow, against a gateway that answers.
#
# Ported from the product tree the flow came from: the unit checks above pin
# each piece, and this one pins that they compose — a loopback listener, a
# redirect carrying the one-time code, an exchange, and a session on disk.
# Nothing here is mocked except the gateway itself.
# ---------------------------------------------------------------------------

import base64
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from lisaba_saas_client import login_via_browser, logout, session_from_code, whoami


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _jwt(claims: dict) -> str:
    """JWT-shaped, unsigned. `decode_claims` does not verify, deliberately."""
    return f"{_b64url(json.dumps({'alg': 'HS256'}).encode())}.{_b64url(json.dumps(claims).encode())}.sig"


class _StubGateway(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        if self.path.endswith("/token/exchange"):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self._json(200, {"access_token": self.server.token})
        elif self.path.endswith("/logout"):
            self.server.logged_out = True
            self._json(200, {})
        else:
            self._json(404, {})

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/me"):
            self._json(200, {"user_id": "alice@acme", "tenant_id": "t1"})
        elif "/auth/oidc/login" in self.path:
            # Stand in for the identity provider: bounce straight back to the
            # loopback listener with a code, which is what the real one does
            # after the person has signed in.
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            target = query["redirect_after"][0]
            self.server.saw_tenant = "tenant_id" in query
            threading.Thread(
                target=lambda: urllib.request.urlopen(f"{target}?oidc_code=one-time", timeout=5),
                daemon=True,
            ).start()
            self._json(200, {})
        else:
            self._json(404, {})

    def _json(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture()
def stub_gateway():
    server = HTTPServer(("127.0.0.1", 0), _StubGateway)
    server.token = _jwt({"exp": time.time() + 3600, "sub": "alice@acme", "tenant_id": "t1"})
    server.logged_out = False
    server.saw_tenant = None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class TestTheFlowEndToEnd:
    def test_a_sign_in_with_no_browser_still_completes(self, stub_gateway):
        """`on_url` is called and the loopback listener catches the redirect,
        so a machine where the browser cannot open is not a dead end."""
        server, base = stub_gateway
        seen = []

        def _stand_in_for_the_browser(url: str) -> None:
            seen.append(url)
            urllib.request.urlopen(url, timeout=5)

        session = login_via_browser(
            base, timeout=15.0, open_browser=False, on_url=_stand_in_for_the_browser
        )

        assert seen and "/auth/oidc/login?" in seen[0]
        assert session.user_id == "alice@acme"
        assert session.tenant_id == "t1"

    def test_no_tenant_travels_when_none_was_given(self, stub_gateway):
        """The change that made signing in possible before you are a customer."""
        server, base = stub_gateway

        login_via_browser(
            base,
            timeout=15.0,
            open_browser=False,
            on_url=lambda url: urllib.request.urlopen(url, timeout=5),
        )

        assert server.saw_tenant is False

    def test_a_code_from_elsewhere_finishes_the_job(self, stub_gateway):
        """A host with no browser at all: sign in on a machine that has one,
        bring the code back."""
        _server, base = stub_gateway

        session = session_from_code(base, "one-time")

        assert session.user_id == "alice@acme"

    def test_the_gateway_is_asked_who_you_are(self, stub_gateway):
        _server, base = stub_gateway

        assert whoami(base, "tok")["user_id"] == "alice@acme"

    def test_logout_reaches_the_gateway(self, stub_gateway):
        server, base = stub_gateway

        logout(base, "tok")

        assert server.logged_out is True

    def test_a_gateway_that_is_gone_does_not_stop_a_logout(self):
        """The local file is cleared either way. A network failure must never
        leave somebody believing they are signed out of a terminal that still
        holds a working token — so this returns rather than raising."""
        logout("http://127.0.0.1:9", "tok", timeout=0.5)


# ---------------------------------------------------------------------------
# Signing in where there is no browser (RFC 8628, in shape).
# ---------------------------------------------------------------------------

from lisaba_saas_client import DeviceLogin, LoginError, poll_device_login, start_device_login


class _StubDeviceGateway(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.endswith("/device"):
            self._json(200, {
                "device_code": "long-secret",
                "user_code": "ABCD-EFGH",
                "verification_uri": "https://gw/auth/oidc/device/verify",
                "expires_in": 30,
                "interval": 1,
            })
        elif self.path.endswith("/device/token"):
            answers = self.server.answers
            self._json(200, answers.pop(0) if answers else {"status": "expired"})
        else:
            self._json(404, {})

    def _json(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture()
def device_gateway():
    server = HTTPServer(("127.0.0.1", 0), _StubDeviceGateway)
    server.answers = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class TestSigningInWithoutABrowser:
    def test_it_asks_for_a_code_and_says_where_to_type_it(self, device_gateway):
        _server, base = device_gateway

        pending = start_device_login(base)

        assert pending.user_code == "ABCD-EFGH"
        assert pending.verification_uri.endswith("/device/verify")
        assert pending.device_code == "long-secret"

    def test_it_waits_and_then_returns_the_session(self, device_gateway):
        """`pending` means keep asking; a token means stop."""
        server, base = device_gateway
        token = _jwt({"exp": time.time() + 3600, "sub": "bob@acme", "tenant_id": "t2"})
        server.answers = [
            {"status": "pending", "interval": 1},
            {"status": "complete", "access_token": token},
        ]

        session = poll_device_login(base, start_device_login(base))

        assert session.user_id == "bob@acme"

    def test_an_expired_request_stops_rather_than_polling_forever(self, device_gateway):
        """The third answer, and the reason it is distinct from `pending`."""
        server, base = device_gateway
        server.answers = [{"status": "expired"}]

        with pytest.raises(LoginError, match="expired"):
            poll_device_login(base, start_device_login(base))

    def test_the_gateway_names_the_interval_and_the_client_honours_it(self, device_gateway):
        """A client that picks its own interval is one that hammers the gateway."""
        server, base = device_gateway
        waits = []
        server.answers = [
            {"status": "pending", "interval": 1},
            {"status": "complete", "access_token": _jwt({"sub": "x"})},
        ]

        poll_device_login(base, start_device_login(base), on_wait=waits.append)

        assert waits == [1]

    def test_the_long_code_is_the_one_that_collects_the_session(self):
        """The short code names a request; the long one claims it. Only the
        long one ever leaves the machine that will hold the session."""
        pending = DeviceLogin(
            device_code="long-secret", user_code="ABCD-EFGH",
            verification_uri="https://gw/v", expires_in=600, interval=5,
        )

        assert len(pending.device_code) > len(pending.user_code.replace("-", ""))


# ---------------------------------------------------------------------------
# Working for an afternoon.
#
# A session lasts an hour and nothing renewed it, so three hours of work met
# three browser windows. A web console does not feel this: the identity
# provider's own cookie re-authenticates in silence. A terminal has no cookie.
# ---------------------------------------------------------------------------

from lisaba_saas_client import current_session, refresh_session


class _StubRefreshGateway(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.endswith("/refresh"):
            self.server.calls += 1
            if self.server.refuse:
                self._json(401, {"message": "Your session cannot be renewed. Sign in again.",
                                 "reason": "session_not_renewable"})
            else:
                self._json(200, {"access_token": self.server.token,
                                 "refresh_token": "handle-2"})
        else:
            self._json(404, {})

    def _json(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture()
def refresh_gateway():
    server = HTTPServer(("127.0.0.1", 0), _StubRefreshGateway)
    server.token = _jwt({"exp": time.time() + 3600, "sub": "carol@acme", "tenant_id": "t3"})
    server.refuse = False
    server.calls = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class TestRenewingWithoutABrowser:
    def test_it_returns_a_fresh_session(self, refresh_gateway):
        _server, base = refresh_gateway

        renewed = refresh_session(base, "handle-1")

        assert renewed.user_id == "carol@acme"

    def test_the_handle_rotates(self, refresh_gateway):
        """The old one is spent. A stolen session file therefore buys one
        renewal at most before the real terminal's next attempt fails loudly —
        which is the signal that something is wrong."""
        _server, base = refresh_gateway

        assert refresh_session(base, "handle-1").refresh_token == "handle-2"

    def test_a_refusal_is_carried_through_in_the_gateway_s_words(self, refresh_gateway):
        """It knows whether somebody was disabled or removed; inventing a
        sentence here would replace a true answer with a guess."""
        server, base = refresh_gateway
        server.refuse = True

        with pytest.raises(LoginError, match="cannot be renewed"):
            refresh_session(base, "handle-1")


class TestTheSessionRenewsItself:
    def test_a_live_session_is_returned_without_asking(self, refresh_gateway, monkeypatch, tmp_path):
        """No round trip while there is time left."""
        server, base = refresh_gateway
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="live", gateway=base,
                     expires_at=time.time() + 3600, refresh_token="handle-1")

        assert current_session("probe")["access_token"] == "live"
        assert server.calls == 0

    def test_an_expired_one_is_renewed_and_written_back(self, refresh_gateway, monkeypatch, tmp_path):
        server, base = refresh_gateway
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="stale", gateway=base,
                     expires_at=time.time() - 1, refresh_token="handle-1")

        renewed = current_session("probe")

        assert server.calls == 1
        assert renewed["access_token"] == server.token
        # Written back, or the next command renews again with a spent handle.
        assert load_session("probe")["refresh_token"] == "handle-2"

    def test_a_refused_renewal_reads_as_not_signed_in(self, refresh_gateway, monkeypatch, tmp_path):
        """Refused, or the gateway unreachable — both mean the same thing to
        whoever is typing: sign in again."""
        server, base = refresh_gateway
        server.refuse = True
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="stale", gateway=base,
                     expires_at=time.time() - 1, refresh_token="handle-1")

        assert current_session("probe") is None

    def test_no_handle_means_no_silent_renewal(self, monkeypatch, tmp_path):
        """An identity provider that issues no refresh token gives no handle,
        and this must not pretend otherwise."""
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        save_session("probe", access_token="stale", gateway="http://127.0.0.1:9",
                     expires_at=time.time() - 1)

        assert current_session("probe") is None


class TestARefusalIsASentence:
    """The buyer typed a code and read ninety lines of HTML: a stylesheet
    link, a browser-status table and a support ray id. The edge in front of the
    gateway had replaced the answer with its own error page, and the client
    printed the page.
    """

    def _response(self, status_code: int, text: str, content_type: str):
        import httpx

        return httpx.Response(
            status_code=status_code,
            text=text,
            headers={"content-type": content_type},
            request=httpx.Request("POST", "https://gateway.test/x"),
        )

    def test_an_error_page_is_not_the_message(self):
        page = "<!DOCTYPE html>\n<html>" + ("<div>noise</div>\n" * 40) + "</html>"

        error = purchase._refuse(self._response(502, page, "text/html"))

        assert "<" not in str(error)
        assert "502" in str(error)

    def test_it_says_the_service_itself_did_not_answer(self):
        error = purchase._refuse(self._response(502, "<html></html>", "text/html"))

        assert "edge in front of it" in str(error)

    def test_the_gateways_own_sentence_still_wins(self):
        """It knows whether a code is wrong or a plan is not on sale, and a
        message invented here would replace a true answer with a guess."""
        body = '{"message": "That code has expired.", "reason": "signup_code_expired"}'

        error = purchase._refuse(self._response(400, body, "application/json"))

        assert "That code has expired." in str(error)
        assert "signup_code_expired" in str(error)


class TestActivatingTheLicenceYouBought:
    """Buying from a terminal and having nowhere to put what you bought is half
    a feature. The CLI read one environment variable and nothing else, so a
    customer who had just paid had to know to export it.
    """

    def _group(self, **over):
        kwargs = dict(
            product="example", default_gateway="https://api.example.test",
            licence_env_var="EXAMPLE_LICENSE_KEY",
        )
        kwargs.update(over)
        return build_account_commands(**kwargs)

    def test_the_gateway_decides_before_anything_is_written(self, monkeypatch, tmp_path):
        """A key stored without that is a string in a file nobody has agreed
        to — and the same call is what moves the organisation onto the plan
        they paid for."""
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        monkeypatch.setattr(purchase, "activate_licence", lambda *a, **k: (_ for _ in ()).throw(
            purchase.PurchaseError("That licence is not active. [license_not_active]")
        ))

        result = CliRunner().invoke(self._group(), ["activate", "saw_x_y_test_1_2", "--org", "Acme Ltd"])

        assert result.exit_code != 0
        assert not (tmp_path / ".config" / "example" / "license.env").exists()

    def test_an_accepted_key_is_kept_where_the_product_looks(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        monkeypatch.setattr(purchase, "activate_licence", lambda *a, **k: {
            "plan": "example_alchemy", "tenant_id": "t-1", "features": ["tier1"],
        })

        result = CliRunner().invoke(
            self._group(), ["activate", "saw_x_y_test_1_2", "--org", "Acme Ltd"]
        )

        assert result.exit_code == 0, result.output
        assert "example_alchemy" in result.output
        stored = (tmp_path / ".config" / "example" / "license.env").read_text(
            encoding="utf-8"
        )
        assert stored == "EXAMPLE_LICENSE_KEY=saw_x_y_test_1_2\n"

    def test_the_organisation_is_named_not_the_machine(self, monkeypatch, tmp_path):
        """The gateway creates the tenant under this name when the licence has
        none yet. A hostname here named a customer's company after whatever
        laptop activated first — caught by listing the tenants and finding one
        called "devcontainer"."""
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        seen = {}
        monkeypatch.setattr(purchase, "activate_licence",
                            lambda gateway, **kw: seen.update(kw) or {"plan": "p"})

        CliRunner().invoke(self._group(), ["activate", "k", "--org", "Acme Ltd"])

        assert seen["organisation"] == "Acme Ltd"
        assert "device_name" not in seen

    def test_it_asks_rather_than_inventing_one(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        seen = {}
        monkeypatch.setattr(purchase, "activate_licence",
                            lambda gateway, **kw: seen.update(kw) or {"plan": "p"})

        CliRunner().invoke(self._group(), ["activate", "k"], input="Acme Ltd\n")

        assert seen["organisation"] == "Acme Ltd"

    @POSIX_ONLY
    def test_the_file_is_unreadable_to_anyone_else(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        monkeypatch.setattr(purchase, "activate_licence", lambda *a, **k: {"plan": "p"})

        CliRunner().invoke(self._group(), ["activate", "k", "--org", "Acme Ltd"])

        mode = (tmp_path / ".config" / "example" / "license.env").stat().st_mode
        assert mode & 0o077 == 0

    def test_a_product_that_names_no_variable_has_no_activate(self):
        """There would be nowhere to put a key the product would find."""
        group = build_account_commands(
            product="example", default_gateway="https://api.example.test"
        )

        assert "activate" not in group.commands

    def test_deactivating_forgets_only_this_machine(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        monkeypatch.setattr(purchase, "activate_licence", lambda *a, **k: {"plan": "p"})
        CliRunner().invoke(self._group(), ["activate", "k", "--org", "Acme Ltd"])

        result = CliRunner().invoke(self._group(), ["deactivate"])

        assert result.exit_code == 0
        assert not (tmp_path / ".config" / "example" / "license.env").exists()


class TestWhereTheKeyIsRead:
    def test_the_environment_wins(self, monkeypatch, tmp_path):
        """An operator exporting it for one command is being deliberate; a file
        quietly overriding that would be the surprise."""
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        store.save_licence("example", env_var="EXAMPLE_LICENSE_KEY", key="from-file")
        monkeypatch.setenv("EXAMPLE_LICENSE_KEY", "from-env")

        assert store.load_licence("example", env_var="EXAMPLE_LICENSE_KEY") == "from-env"

    def test_the_file_is_used_when_the_variable_is_not_set(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        monkeypatch.delenv("EXAMPLE_LICENSE_KEY", raising=False)
        store.save_licence("example", env_var="EXAMPLE_LICENSE_KEY", key="from-file")

        assert store.load_licence("example", env_var="EXAMPLE_LICENSE_KEY") == "from-file"

    def test_neither_reads_as_absent(self, monkeypatch, tmp_path):
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        monkeypatch.delenv("EXAMPLE_LICENSE_KEY", raising=False)

        assert store.load_licence("example", env_var="EXAMPLE_LICENSE_KEY") is None


class TestBuyingHappensOnTheWebsite:
    """The sign-up, the Terms and the payment are the pricing page's, the way
    a terminal hands a sign-in to the browser. One way to buy, kept right in
    one place."""

    def _group(self, **wiring):
        return build_account_commands(
            product="example", default_gateway="https://api.example.test", **wiring
        )

    def test_it_opens_the_pricing_page(self, monkeypatch):
        opened = []
        monkeypatch.setattr(commands.webbrowser, "open", lambda url: opened.append(url) or True)
        result = CliRunner().invoke(
            self._group(pricing_url="https://example.test/#pricing"), ["buy"]
        )
        assert result.exit_code == 0, result.output
        assert opened == ["https://example.test/#pricing"]

    def test_without_a_browser_it_prints_the_address(self, monkeypatch):
        monkeypatch.setattr(commands.webbrowser, "open", lambda url: False)
        result = CliRunner().invoke(
            self._group(pricing_url="https://example.test/#pricing"), ["buy"]
        )
        assert result.exit_code == 0, result.output
        assert "https://example.test/#pricing" in result.output

    def test_it_says_what_to_run_once_the_key_arrives(self, monkeypatch):
        monkeypatch.setattr(commands.webbrowser, "open", lambda url: True)
        result = CliRunner().invoke(
            self._group(pricing_url="https://example.test/", licence_env_var="EXAMPLE_KEY"),
            ["buy"],
        )
        assert "example account activate" in result.output

    def test_a_product_that_names_no_page_says_so(self):
        result = CliRunner().invoke(self._group(), ["buy"])
        assert result.exit_code != 0
        assert "pricing page" in result.output

