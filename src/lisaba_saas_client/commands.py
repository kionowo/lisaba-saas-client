"""The commands a product CLI gains in one line.

    from lisaba_saas_client import build_account_commands

    cli.add_command(build_account_commands(
        product="acme", default_gateway="https://api.acme.dev",
    ))

Gives ``<product> account login | status | logout | plans | buy``, plus
``activate | deactivate`` for a product that names the variable it reads its
licence key from.

**One group, not six copies.** The first product to need this wrote the whole
loopback flow in its own tree, and the other five would have copied it — which
is how one repair lands on one side and nowhere else.
"""

from __future__ import annotations

import webbrowser
from typing import Optional

import textwrap

import click

from lisaba_saas_client import client as auth
from lisaba_saas_client import purchase as buying
from lisaba_saas_client import store


def _fmt_expiry(expires_at: Optional[float]) -> str:
    import time
    from datetime import datetime, timezone

    if not expires_at:
        return "unknown"
    try:
        left = float(expires_at) - time.time()
        when = datetime.fromtimestamp(float(expires_at), tz=timezone.utc)
        return f"{when.isoformat(timespec='seconds')} ({'expired' if left <= 0 else f'in {int(left // 60)}m'})"
    except (TypeError, ValueError):
        return "unknown"


def build_account_commands(
    *,
    product: str,
    default_gateway: str,
    env_var: Optional[str] = None,
    pricing_url: str = "",
    licence_env_var: str = "",
    sells: bool = True,
) -> click.Group:
    """The account group for one product.

    ``pricing_url`` is the product's pricing page, which `buy` opens. Buying
    happens there and only there: the sign-up, the Terms and the payment are
    the website's, the way a terminal hands a sign-in to the browser. Left
    empty, `buy` says so.

    ``licence_env_var`` is the variable this product reads its licence key
    from, e.g. ``ACME_LICENSE_KEY``. Given, `activate` exists: it presents a
    key to the gateway, and on acceptance writes it where the product looks.
    Without it there is no `activate`, because there is nowhere to put a key
    that the product would find.

    ``sells`` False is a product nothing can be bought for — free, or sold
    only by contract. Neither `plans` nor `buy` exists then: a `buy` that opens
    a page with nothing on it, or a `plans` that answers "nothing is on sale",
    is a command that appears to lead somewhere and does not.

    Args:
        product: the name of the directory under ``~/.config`` and the word in
            the help text.
        default_gateway: where to sign in when nothing else says otherwise.
        env_var: the variable that overrides it. Defaults to
            ``<PRODUCT>_SAAS_URL``.
    """
    gateway_env = env_var or f"{product.replace('-', '_').upper()}_SAAS_URL"

    def gateway_option(fn):
        return click.option(
            "--gateway",
            envvar=gateway_env,
            default=default_gateway,
            show_default=True,
            help=f"Gateway to talk to (or set {gateway_env}).",
        )(fn)

    @click.group("account")
    def account() -> None:
        """Sign in, see who you are, and buy your first plan."""

    if not sells:
        account.help = "Sign in, and see who you are."

    @account.command("login")
    @gateway_option
    @click.option(
        "--tenant",
        "tenant_id",
        default=None,
        help="Only for an organisation running its own identity provider. "
             "Leave it out otherwise — the gateway works out which organisation "
             "you belong to after you have signed in.",
    )
    @click.option("--no-browser", is_flag=True, help="Print the URL instead of opening it.")
    @click.option(
        "--device",
        "use_device",
        is_flag=True,
        help="No browser here at all — a server, a container, an SSH session. "
             "Prints a short code to type on a machine that has one.",
    )
    @click.option(
        "--code",
        default=None,
        help="Finish a sign-in started on another machine, with the one-time code it printed.",
    )
    @click.option("--timeout", type=float, default=300.0, show_default=True,
                  help="Seconds to wait for the browser to come back.")
    def login(gateway, tenant_id, no_browser, use_device, code, timeout) -> None:
        """Sign in. Opens your browser and comes back on its own."""
        try:
            if code:
                session = auth.session_from_code(gateway, code, tenant_id=tenant_id)
            elif use_device:
                pending = auth.start_device_login(gateway, tenant_id=tenant_id)
                # The one-click link first, because it is what most people
                # will use and it cannot be mistyped. The address and the code
                # follow for the case this flow exists for: a screen you cannot
                # click, and a phone in your hand.
                if pending.verification_uri_complete:
                    click.echo("On a machine with a browser, open:")
                    click.echo(f"  {pending.verification_uri_complete}")
                    click.echo("")
                    click.echo("Or go to:")
                    click.echo(f"  {pending.verification_uri}")
                    click.echo(f"and enter:  {pending.user_code}")
                else:
                    click.echo("On a machine with a browser, open:")
                    click.echo(f"  {pending.verification_uri}")
                    click.echo(f"and enter the code:  {pending.user_code}")
                click.echo("\nWaiting…")
                session = auth.poll_device_login(gateway, pending, tenant_id=tenant_id)
            else:
                session = auth.login_via_browser(
                    gateway,
                    tenant_id=tenant_id,
                    timeout=timeout,
                    open_browser=not no_browser,
                    on_url=lambda url: click.echo(f"If your browser did not open, go to:\n  {url}"),
                )
        except auth.LoginError as exc:
            raise click.ClickException(str(exc))

        path = store.save_session(
            product,
            access_token=session.access_token,
            gateway=gateway,
            tenant_id=session.tenant_id,
            user_id=session.user_id,
            expires_at=session.expires_at,
            refresh_token=session.refresh_token,
        )
        click.echo(f"Signed in as {session.user_id or 'unknown'}.")
        click.echo(f"Session kept at {path} — expires {_fmt_expiry(session.expires_at)}")

    @account.command("status")
    @click.option("--check", is_flag=True, help="Ask the gateway whether it still accepts it.")
    def status(check) -> None:
        """Show the cached session."""
        # `current_session` renews silently when the hour is up, which is what
        # keeps an afternoon's work from meeting three browser windows.
        data = store.current_session(product) or store.load_session(product)
        if not data:
            click.echo(f"Not signed in. Run: {product} account login")
            raise SystemExit(1)
        click.echo(f"Gateway: {data.get('gateway')}")
        click.echo(f"You:     {data.get('user_id') or 'unknown'}")
        click.echo(f"Org:     {data.get('tenant_id') or 'unknown'}")
        click.echo(f"Expires: {_fmt_expiry(data.get('expires_at'))}")
        if licence_env_var:
            # Said here because "signed in" and "licensed" are different
            # states, and a person who has one and not the other cannot tell
            # from any other line on this page.
            held = store.load_licence(product, env_var=licence_env_var)
            click.echo(
                f"Licence: {held[:24]}…" if held
                else f"Licence: none — run: {product} account activate"
            )
        if check:
            try:
                me = auth.whoami(data["gateway"], data["access_token"])
            except auth.LoginError as exc:
                raise click.ClickException(str(exc))
            click.echo(f"The gateway agrees — {me}")

    @account.command("logout")
    def logout() -> None:
        """Revoke the session and forget it here."""
        data = store.load_session(product)
        if data and data.get("access_token"):
            auth.logout(data["gateway"], data["access_token"])
        click.echo("Signed out." if store.clear_session(product) else "Was not signed in.")

    if licence_env_var:

        @account.command("activate")
        @gateway_option
        @click.argument("key", required=False)
        @click.option(
            "--org",
            "organisation",
            default="",
            help="Your organisation's name. Asked if the licence has no "
                 "organisation yet.",
        )
        def activate(gateway, key, organisation) -> None:
            """Start using the licence you bought.

            \b
            The key is presented to the gateway before anything is written. The
            gateway asks the engine — the only thing that knows whether a key
            is live, whose it is and what it bought — and the same call moves
            the organisation onto the plan they paid for. A key stored without
            that is a string in a file nobody has agreed to.

            \b
            `--org` names the ORGANISATION, not this machine. The gateway
            creates the tenant under it when the licence has none yet, so a
            hostname here would name the customer's company after whatever
            laptop activated first — which is exactly what happened before this
            was caught.
            """
            if not key:
                # Prompted rather than required, because the key arrives by
                # mail and a person pastes it. On the command line it would
                # sit in the shell history.
                key = click.prompt("Licence key", hide_input=True).strip()
            key = key.strip()
            if not organisation:
                organisation = click.prompt("Your organisation's name").strip()

            try:
                answer = buying.activate_licence(
                    gateway, key=key, organisation=organisation
                )
            except buying.PurchaseError as exc:
                raise click.ClickException(str(exc))

            path = store.save_licence(product, env_var=licence_env_var, key=key)

            plan = answer.get("plan") or "?"
            click.echo(f"Active on {plan}.")
            if answer.get("tenant_id"):
                click.echo(f"Organisation: {answer['tenant_id']}")
            features = answer.get("features") or []
            if features:
                click.echo(f"Included: {', '.join(sorted(map(str, features)))}")
            click.echo(f"\nKey kept at {path} — {product} reads it from there.")

        @account.command("deactivate")
        def deactivate() -> None:
            """Forget the licence key on this machine.

            The licence itself is untouched: this is one machine giving back
            its copy, not a subscription ending.
            """
            click.echo(
                "Licence forgotten here."
                if store.clear_licence(product)
                else "No licence was stored here."
            )

    if sells:
        @account.command("plans")
        @gateway_option
        def plans(gateway) -> None:
            """What there is to buy."""
            try:
                offers = buying.list_plans(gateway)
            except buying.PurchaseError as exc:
                raise click.ClickException(str(exc))
            if not offers:
                click.echo("Nothing is on sale here.")
                return
            for offer in offers:
                click.echo(f"\n  {offer.name or offer.code}")
                for term in ("monthly", "annual"):
                    if not offer.price_id(term):
                        continue
                    priced = offer.amount(term)
                    if priced is None:
                        cost = "price not published"
                    elif priced[0] == 0:
                        cost = "free"
                    else:
                        cost = f"{priced[0]:.2f} {priced[1]}"
                    click.echo(f"    {term:8} {cost}")
                for line in textwrap.wrap(offer.description, 68):
                    click.echo(f"    {line}")
            click.echo("")

        @account.command("buy")
        @click.option("--no-browser", is_flag=True, help="Print the address instead of opening it.")
        def buy(no_browser) -> None:
            """Buy a plan, on the website.

            \b
            The sign-up, the Terms and the payment happen on the product's pricing
            page, in the browser — the same page a visitor uses, so there is one
            way to buy and it is the one that is kept right.

            \b
            The licence key is mailed when the payment clears.
            """
            if not pricing_url:
                raise click.ClickException(
                    f"{product} did not say where its pricing page is. This is "
                    "wiring, not something you can pass here."
                )
            if no_browser or not webbrowser.open(pricing_url):
                click.echo("Open this to buy:")
                click.echo(f"  {pricing_url}")
            else:
                click.echo("Opening the pricing page…")
            follow_up = (
                f"{product} account activate" if licence_env_var else f"{product} account login"
            )
            click.echo(f"\nWhen the payment clears we mail your licence key. Then run: {follow_up}")

    return account
