# lisaba-saas-client

The terminal side of a product gateway, for a product's command-line tool:
account login (browser or device code), the session kept on disk, the plans and
the purchase page, and the reading of the gateway's refusals.

```bash
pip install lisaba-saas-client
```

Python 3.12, 3.13 and 3.14. It requires `lisaba-envelope`, which reads the
refusals, `httpx` and `click`.

## Example

A product CLI gains its account commands in one line:

```python
import click

from lisaba_saas_client import build_account_commands


@click.group()
def cli():
    """The acme command."""


account = build_account_commands(product="acme", default_gateway="https://gateway.acme.example")
cli.add_command(account)
print(sorted(account.commands))   # ['buy', 'login', 'logout', 'plans', 'status']

licensed = build_account_commands(
    product="acme",
    default_gateway="https://gateway.acme.example",
    licence_env_var="ACME_LICENSE_KEY",
    sells=False,
)
print(sorted(licensed.commands))  # ['activate', 'deactivate', 'login', 'logout', 'status']
```

## `build_account_commands`

| Argument | Default | Meaning |
|---|---|---|
| `product` | required | The directory under `~/.config` that holds the session, and the word in the help |
| `default_gateway` | required | Where to sign in when nothing else says |
| `env_var` | `<PRODUCT>_SAAS_URL` | The variable that overrides the gateway; `--gateway` overrides both |
| `pricing_url` | `""` | The page `buy` opens; empty, `buy` says there is none |
| `licence_env_var` | `""` | The variable the product reads its licence key from; given, `activate` and `deactivate` exist |
| `sells` | `True` | `False` for a product nothing can be bought for: no `plans`, no `buy` |

## Modules

| Module | Holds |
|---|---|
| `lisaba_saas_client.client` | `login_via_browser`, `start_device_login` / `poll_device_login`, `refresh_session`, `logout`, `whoami`, `Session`, `LoginError` |
| `lisaba_saas_client.store` | The session on disk: `save_session`, `load_session`, `current_session`, `usable_session`, `clear_session`, `session_path` |
| `lisaba_saas_client.purchase` | `list_plans`, `Plan`, `PurchaseError` |

The session and the licence key are kept under `~/.config/<product>/`. On
Linux and macOS each file is created readable by its owner only (`0600`), from
the moment it exists; Windows has no such permission bits, and the files are
protected by the access rules of the user's profile.

[docs/CLI_ACCOUNT_CONTRACT.md](docs/CLI_ACCOUNT_CONTRACT.md) is the wire
contract, for a CLI written in another language.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
