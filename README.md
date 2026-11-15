# Slot (demo) device watch for Chord

A Chord WhatsApp teammate for Slot (demo), a phone and laptop reseller with invented stock (not affiliated with Slot Systems Limited). Customers search what's in stock and set up a price or stock watch. When a matching device comes in at or below their budget, they get an email. This repo is the Django MCP server the teammate calls, plus the skill.

- Problem statement and role preference are in [SUBMISSION.md](SUBMISSION.md)
- Field notes are in [docs/field-notes.md](docs/field-notes.md)
- Go-live note for business owner is [docs/go-live-note.md](docs/go-live-note.md).

## Live

- Demo recording: https://www.loom.com/share/abdc2699c54e4a46b3d7bc1ad8bb6cec
- Simulator chat: https://chat.tsglabs.dev/c/43LyxmmS87guCJtatuCpMyTr
- MCP endpoint: https://tsg-chord-production.up.railway.app/mcp (bearer token required)
- Admin, where stock is added and repriced: https://tsg-chord-production.up.railway.app/admin
  - The reviewer admin login is in my submission email.
- The base URL returns 404. That is expected: nothing is served at `/`.

## Where things are

- Skill: [`chord/skill/slot-device-watch/SKILL.md`](chord/skill/slot-device-watch/SKILL.md)
- Tools: [`chord/mcp_server.py`](chord/mcp_server.py) defines the four MCP tools (`search_stock`, `create_watch`, `check_watch`, `cancel_watch`). They are thin wrappers over `WatchService` in [`watches/services.py`](watches/services.py), where matching, email, cancel links and the worker logic live.
- Bearer token check: [`chord/auth.py`](chord/auth.py). `/mcp` is mounted next to Django in [`config/asgi.py`](config/asgi.py).
- Email: [`notifications/`](notifications/) (Brevo backend, or a console backend for local runs).

## Running it locally

Needs Docker. It runs under uvicorn (ASGI), not `manage.py runserver`, because the MCP transport is an ASGI app.

```sh
cp .env.example .env        # then fill in the values below
docker compose up --build

# in a second terminal:
docker compose exec web python manage.py loaddata demo_stock
docker compose exec web python manage.py createsuperuser
```

- `docker compose up --build` starts Postgres, the web app on port 8000 (it migrates on start) and the worker.
- `loaddata demo_stock` loads 30 invented laptops and phones (ids 1 to 30). It overwrites rows with the same ids and sends no emails, because matching is skipped for fixture loads.
- Stock is edited in `/admin`. Saving a device (new, back in stock or cheaper) matches it against active watches and emails anyone it newly fits.

**Worker.** `python manage.py run_watch_worker` expires watches past their 30 days and retries alert emails that failed or got stuck. Compose runs it as a loop (one pass every 60 seconds). On Railway it is a cron service running `python manage.py run_watch_worker --once` on `*/5 * * * *`, with the same env vars as the web service.

**Connecting to Chord.** Chord has to reach the server on a public HTTPS URL (Railway, or ngrok locally). Set `PUBLIC_BASE_URL` to that origin. In Chord, add an MCP connection to `<PUBLIC_BASE_URL>/mcp` with bearer auth using the value of `MCP_AUTH_TOKEN`, give the teammate that connection, then add `SKILL.md` as a skill and publish it.

**Env vars** (see [`.env.example`](.env.example)):

| Variable | What it's for |
| --- | --- |
| `DJANGO_SETTINGS_MODULE` | `config.settings.development` everywhere, Railway included. `production.py` is intentionally empty for now; everything that differs between environments comes from these env vars. |
| `DEBUG` | `False` anywhere public, and the default if it is unset. `True` (what `.env.example` sets for local work) serves Django's debug pages and lets the app start without `MCP_AUTH_TOKEN`. |
| `PORT` | The port uvicorn listens on (`entrypoint.sh`, default `8000`). Railway sets it itself. Keep it at `8000` locally, because `docker-compose.yml` publishes and health-checks port 8000. |
| `SECRET_KEY` | Django secret. Also signs the cancel links in emails, so use a long random value anywhere public. |
| `DATABASE_URL`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Postgres. Keep them in sync. |
| `PUBLIC_BASE_URL` | The public origin. Used to build cancel links and added to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`. |
| `MCP_AUTH_TOKEN` | The bearer token Chord sends to `/mcp`. It authenticates Chord, not customers. If it is blank the token check is off (allowed only in DEBUG), so always set it on a public URL. |
| `EMAIL_BACKEND_NAME` | `console` (prints emails) or `brevo`. |
| `BREVO_API_KEY`, `DEFAULT_FROM_EMAIL`, `DEFAULT_FROM_NAME` | Brevo key and a verified sender, needed when the backend is `brevo`. |
| `CHORD_API_KEY`, `CHORD_WORKSPACE_ID`, `CHORD_TEAMMATE_ID`, `CHORD_TEST_CONVERSATION_ID`, `CHORD_API_BASE_URL` | Only used by the `test_chord_delivery` probe below. The app itself doesn't call the Chord API. |

## Tests

Compose has to be up. The tests force the console email backend, so they send nothing even when `.env` is set to Brevo.

```sh
docker compose exec web python manage.py test
```

## Probes (evidence for the field notes)

Two pieces of code are kept as evidence, separate from the main build. The full write-ups are in [docs/field-notes.md](docs/field-notes.md).

- `python manage.py test_chord_delivery` checks whether a scheduled Chord MESSAGE reaches the simulator. It only previews unless you pass `--send`, and `--platform` picks `WHATSAPP` (default) or `DIRECT_LINE`. Results:
  - `task_6e5c2280409c4004bc336bf4d893ffcd` (WHATSAPP): FAILED, no WhatsApp connector in the workspace.
  - `task_a6afde1ae0a54d52b226f8445685b559` (DIRECT_LINE): COMPLETED and present in the thread's turns, but never shown in the simulator.
  - TSG (Emmanuel) confirmed on Nov 11 that a scheduled message can't reach the simulator. That is why alerts go by email.
- [`chord/mcp_probe.py`](chord/mcp_probe.py) is the caller-identity probe. It recorded every header and `_meta` Chord sent to a tool, and showed that no customer or thread identity arrives. It is not mounted in the running app.

## How I used AI

I used AI for research into Chord's docs and API, for planning, for keeping the decision log, and for tests.
