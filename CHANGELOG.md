# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-25

The first public release.

### Added

- `build_account_commands(...)`: the click group `account login | status | logout | plans | buy`, and `activate | deactivate` for a product with a licence key.
- `lisaba_saas_client.client`, `store` and `purchase`: browser and device login, the session on disk, and the plans.
- `docs/CLI_ACCOUNT_CONTRACT.md`: the wire contract a CLI in another language follows.

[Unreleased]: https://github.com/kionowo/lisaba-saas-client/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/kionowo/lisaba-saas-client/releases/tag/v0.1.0
