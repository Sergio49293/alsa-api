# alsa-api

A local Python client for searching Alsa bus journeys, managing tickets, and monitoring seat availability. It uses Playwright to interact with Alsa's website.

## Important purchase limitation

Purchases are allowed only when Alsa confirms a total price of exactly **€0.00 (100% discount)**. The application does not make card payments or use a credit card. It stops before submitting a purchase if any amount is due. A local confirmation is required before a prepared purchase or cancellation is submitted.

The 100% discount requires valid passenger data and an eligible discount accepted by Alsa. This project does not guarantee discount eligibility or ticket availability.

## Current scope

- One-way journeys and one young passenger only.
- Journey search and ticket purchase/cancellation preparation through the local CLI.
- Purchase confirmation is blocked unless the final total is exactly zero.
- Journey stations are resolved from [`stations.json`](stations.json). When a station is missing, the app loads Alsa's origin list or the destinations available from the selected origin, resolves the name, and saves the station ID to `stations.json` for later searches. The available destinations depend on the selected origin.
- The reorganized workflow has not been validated live against Alsa. Offline tests use synthetic fixtures and do not make purchases or cancellations.

## Setup

Requires Python 3.10+ and Windows, macOS, or Linux.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
Copy-Item personal-data.example.json data\personal-data.json
```

On macOS or Linux, activate the environment with `source .venv/bin/activate` and copy the example using `cp personal-data.example.json data/personal-data.json`.

Edit `data/personal-data.json` locally with passenger details. Never commit it. Copy `.env.example` to `.env` and set your values when using the optional chat or login features. Set `OPENROUTER_API_KEY` for chat; Telegram settings are optional. Login credentials can be supplied as `ALSA_LOGIN_IDENTIFIER` and `ALSA_LOGIN_PASSWORD`.

## Commands

```powershell
python -m cli doctor
python -m cli login
python -m cli login --terminal
python -m cli tickets
python -m cli chat
python -m cli monitor caceres merida 30/11/2026 18:15 --no-buy
python -m cli probe --origin caceres --destination merida
```

The `monitor` command buys automatically when a seat appears unless `--no-buy` is supplied. Use `--buy` to make that intent explicit, and review the code and local configuration before enabling automatic purchase monitoring. Its interval can be set with `--interval-minutes` or `--interval-seconds`; `--guest` allows guest purchases without a signed-in Alsa session.

The `probe` command accepts `--origin`, `--destination`, `--date`, `--checks`, and `--levels` options to measure Alsa's request rate limit without a signed-in session.

## Tests

```powershell
python -m unittest discover -s tests -t .
python -m compileall -q alsa storage agent monitoring audit_log cli tests
```

Tests use synthetic data and local test doubles. They do not contact Alsa, buy tickets, or cancel tickets.

## Project layout

- `alsa/`: Alsa protocol, browser, parsers, policy, and service.
- `storage/`: local data persistence.
- `agent/`: assistant tools, confirmations, and providers.
- `monitoring/`: polling and availability monitoring.
- `audit_log/`: application and sanitized traffic logging.
- `cli/`: command line interface and dependency setup.
- `tests/`: offline tests and synthetic fixtures.

## Private files

`.gitignore` excludes local environment files, passenger data, browser session data, purchase records, logs, HAR captures, virtual environments, and editor state. Keep credentials and personal information out of issues, commits, and screenshots as well.
