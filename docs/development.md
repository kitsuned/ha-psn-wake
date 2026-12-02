# Development

The integration is pure async Python. The PSN client (`api.py`, `auth.py`, `transport.py`)
works independently of Home Assistant and accepts an `aiohttp.ClientSession`.
The HA adapter supplies its shared session and persists token rotation and pending cleanup.
The integration domain remains `playstation_cloud_wake`.

## Checks

```sh
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements-test.txt
scripts/check.sh
```

Tests use real Home Assistant fixtures with intercepted Sony responses. They cover config
flows, registries, actions, token refresh, reauthentication, cancellation and session cleanup.
A separate localhost TCP test exercises the HTTP transport. Automated tests do not contact PSN.
The check script also runs ruff and mypy. GitHub Actions includes tests and Hassfest validation.

## Interactive Home Assistant

```sh
uv pip install --python .venv/bin/python -r requirements-dev-ha.txt
.venv/bin/python scripts/dev_ha.py
```

The script creates a separate `/tmp/psn-wake-ha-*` configuration and symlinks this checkout's
`custom_components`. It listens on `127.0.0.1:18123`; use `--port` to change the port.
Stop with Ctrl+C. The configuration remains for inspection and may contain real PSN tokens
after sign-in. Do not commit it or use your production HA configuration for these tests.

The pinned test HA is 2026.3.4 on Python 3.14. It displays bundled `brand/` assets through
the built-in [brands API](https://contributors.home-assistant.io/blog/2026/02/24/brands-proxy-api/).
Local integration branding is supported since [Home Assistant 2026.3+](https://contributors.home-assistant.io/blog/2026/02/24/brands-proxy-api/).

Before publishing elsewhere, update the documentation and issue-tracker URLs in `manifest.json`
if the repository address differs from `kitsuned/ha-psn-wake`.
