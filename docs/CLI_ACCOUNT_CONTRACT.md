# Signing in from a terminal — the wire contract

What a CLI does to sign a person in to a gateway, buy their first plan, and
keep the session. `lisaba_saas_client` implements it for the products written
in Python. A CLI written in another language implements this document; nothing
else is shared, because nothing else can be.

## Why a session token and not a licence key

They answer different questions and they are not interchangeable.

| | says | lives |
|---|---|---|
| session token | **who you are** | hours, refreshed by signing in again |
| licence key | **what the organisation has paid for** | until it is revoked or rotated |

A CLI talking to a hosted gateway needs the first. An engine running inside a
customer's own estate — offline, air-gapped, or embedded in a product somebody
else sells — needs the second, because there is no server it can reach to
refresh anything.

The licence key is **not obtainable from the terminal**, and that is not an
omission: the engine reveals a key's plaintext exactly once, at delivery, and
the gateway spends that on the customer's mail. Afterwards only a hash exists.

## The routes

Every gateway that mounts the foundation's OIDC router and billing routers
serves these. All paths are relative to the gateway's base URL.

### Signing in

```
GET  /api/v1/auth/oidc/login?redirect_after=<loopback>[&tenant_id=<uuid>]
     → 302 to the identity provider
POST /api/v1/auth/oidc/token/exchange   {"code": "<one-time>"}
     → 200 {"access_token": "<jwt>"}
GET  /api/v1/auth/oidc/me               Authorization: Bearer <jwt>
POST /api/v1/auth/oidc/logout           Authorization: Bearer <jwt>
```

`tenant_id` is **optional and normally omitted**. Somebody signing in for the
first time has no organisation, and the gateway resolves one after
authentication from the membership of whoever signed in. Supply it only for a
customer running their own identity provider, where there is no shared realm to
fall back to. A malformed one is a `400` with reason `tenant_id_malformed`; a
well-formed unknown one is a `404`.

### The redirect

`redirect_after` must be a loopback URL — `http://127.0.0.1:<port>/callback`,
on a port the operating system picks (RFC 8252). Bind it BEFORE building the
login URL, so the port in the URL is the port that is listening.

The identity provider comes back to that URL with `?oidc_code=<one-time>`, or
`?error=<reason>`. Answer with any HTML; the person reads it and returns to the
terminal.

**An account in several organisations is asked which one, in the browser.**
The gateway parks the sign-in and shows the console's organisation chooser on
its own host; once the person picks, the browser continues to your loopback URL
with `?oidc_code=` exactly as above. The CLI does nothing different — it simply
waits a little longer. Browser consoles meet the same choice as
`?choose_organisation=<choice>` on their return address and answer it with:

```
GET  /api/v1/auth/oidc/organisations?choice=<choice>
     → 200 [{"tenant_id", "name", "slug", "role"}]   (does not spend the choice)
POST /api/v1/auth/oidc/choose   {"choice": "<choice>", "tenant_id": "<uuid>"}
     → 200 {"redirect": "<return address>?oidc_code=<one-time>"} + session cookie
     → 403 organisation_not_available (not one of theirs; the choice survives)
     → 403 organisation_choice_not_here (another browser)
     → 400 organisation_choice_expired · 410 organisation_choice_used
```

The choice lives five minutes, is single-use, and works only in the browser
that signed in (a `__Host-` cookie binds it). A program with no browser and no
return address gets `409 organisation_choice_required` instead.

Never accept a token pasted on a command line. It lands in the shell history
and in `ps`, and every mainstream CLI now refuses it for that reason.

### Renewing without a browser

```
POST /api/v1/auth/oidc/refresh  {"refresh_token": "<handle>"}
     → 200 {"access_token": "<jwt>", "refresh_token": "<new handle>"}
     → 401 {"reason": "session_not_renewable" | "refresh_token_unknown"}
```

A session lasts an hour. Without this, three hours of work meets three browser
windows — a web console does not feel it, because the identity provider's own
cookie re-authenticates in silence, and a terminal has no cookie.

**The gateway asks the provider again; it does not re-sign what it already
believes.** Somebody disabled, removed from the organisation, or whose password
was reset is refused here. A gateway that minted its own renewals would keep a
dismissed colleague signed in until their last token expired.

**The handle rotates on every use, and is spent whether the renewal succeeds or
fails.** Store what comes back or the next renewal is refused. A stolen session
file therefore buys one renewal at most before the real terminal's next attempt
fails loudly — which is the signal that something is wrong.

`refresh_token` is **absent** when the identity provider issues none. Absent is
honest: a handle that fails the first time it is used is worse than no handle.

The CLI renews when the cached session is inside the 60-second skew, before
running anything — not after a 401, which would make every command's first
attempt a wasted round trip.

### Signing in where there is no browser

```
POST /api/v1/auth/oidc/device        {"tenant_id": null}
     → 200 {"device_code", "user_code", "verification_uri",
            "verification_uri_complete", "expires_in", "interval"}
GET  <verification_uri>
     → 200 an HTML box to type the code into
GET  <verification_uri>?user_code=<short>     (= verification_uri_complete)
     → 302 to <mounted>/auth/oidc/login?device=<short>
     → 400 the same box, saying the code is not one we are waiting for
POST /api/v1/auth/oidc/device/token  {"device_code": "<long>"}
     → 200 {"status": "pending", "interval": 5}
     → 200 {"status": "complete", "access_token": "<jwt>"}
     → 200 {"status": "expired"}
```

**Show `verification_uri_complete` first** — one click, nothing to mistype —
and the plain `verification_uri` with the code beside it. Beside, never
instead: reading a code off one screen and typing it on another is the case
this whole flow exists for.

`verification_uri` **serves a page** when no code is in it. It answered `422
query.user_code: Field required` until 2026-08-26 — JSON, to a person the
terminal had just told to go there and type something.

`verification_uri` is built from the URL the caller just used, with the scheme
from `X-Forwarded-Proto` — not from a configured base. The route is served by
the gateway and nowhere else, and the gateway is mounted under a path only the
request knows.

**Only the SHORT code ever reaches a browser.** The login route resolves it to
the long one server-side and carries THAT through the login state, the way an
invitation token already travels — so a browser history, a referrer header and
somebody reading over a shoulder are all harmless. The callback completes the
device sign-in and renders "go back to the terminal"; there is no redirect, so
no open-redirect rule has to be widened to let one through.

**Two codes, two jobs.** The SHORT one names a pending request and authorises
nothing — somebody who guesses one gets, at most, to complete a sign-in whose
result they cannot see. The LONG one claims the session and never leaves the
machine that will hold it. Show the short one; keep the long one.

The short code is eight characters in an alphabet with no `O`/`0`, `I`/`1`/`L`
or `U`/`V`, grouped as `ABCD-EFGH`, because somebody reads it aloud or copies
it off a phone screen. Accept it back in any case and with or without the dash.

**Honour the `interval` the answer names**, and re-read it each time: a client
that picks its own hammers the gateway. **`expired` is not `pending`** — a
client that cannot tell them apart polls a dead request forever.

Both codes are single-use. The short one dies when the sign-in lands; the long
one dies when the session is collected.

This is local to the gateway, not proxied to the identity provider: the same
login and callback every gateway already mounts, so nothing has to be
configured at the provider for it to work.

### Buying a plan

```
GET  /api/v1/billing/plans
     → the offers, unauthenticated
```

`plans` lists what there is to buy. **Buying happens on the product's pricing
page, in the browser**, and `buy` only opens it — the way a terminal hands a
sign-in to the browser. The sign-up, the Terms and the payment are the
website's: one way to buy, kept right in one place, rather than a second copy
in every CLI that has to learn each rule the website already follows. The
licence key arrives by mail; `activate` presents it.

## Refusals

Errors carry the foundation's envelope:

```json
{"error": "...", "message": "...", "status": 400, "reason": "..."}
```

Show `message` to the person. Branch on `reason` — it is stable and never
reworded. `reason` is absent where a refusal has no code yet; absent is honest,
it means nobody has named that one.

## The session on disk

`~/.config/<product>/session.json`, mode **0600**, one file per product:

```json
{"access_token": "...", "gateway": "https://...", "tenant_id": "...",
 "user_id": "...", "expires_at": 1234567890.0, "refresh_token": "..."}
```

Create the file with 0600 **before** writing to it. Writing first and changing
the mode after leaves a window where the token is world-readable on a shared
machine, and that window is the whole attack.

`expires_at` comes from the token's `exp`, read WITHOUT verifying the
signature — the gateway is the authority on whether the token is good; this is
only so the CLI can say "expires in 12m" without a round trip. Nothing is
authorised on the strength of it. Treat a token expiring within **60 seconds**
as already gone, so a command does not start with a credential that dies
halfway through.

## The commands

```
<product> account login    [--gateway] [--tenant] [--no-browser] [--code] [--timeout]
<product> account status   [--check]
<product> account logout
<product> account plans    [--gateway]
<product> account buy      [--no-browser]
```

`--device` is for a host with no browser at all — a server, a container, an
SSH session. `--code` still finishes a sign-in started on a machine that has
one, by carrying the code back by hand.

`logout` revokes at the gateway on a best-effort basis and clears the local
file either way: a network failure must never leave somebody believing they are
signed out of a terminal that still holds a working token.

## Implementations

| language | products | where |
|---|---|---|
| Python | four | `lisaba_saas_client` |
| Rust | three | not written yet |
