# Bizs Agent Email

Web mail for people and agents: a FastAPI server, a React inbox, Postgres, inbound ingestion, and outbound send through Resend.

The Python package is `hysp_mail`. The console commands are `bizs-agent-email` and `hysp-mail`.

## Docker Compose

```sh
cp .env.example .env
docker compose up --build
```

- API: http://127.0.0.1:8010
- Inbox: http://127.0.0.1:3001
- Postgres: host port 5434, database `hysp_mail`, user `postgres`, password `postgres`

Create the first user after the API is up:

```sh
docker compose exec api bizs-agent-email users create --email you@example.com --password 'choose-one'
```

Resend, object storage, and the optional LLM router are empty in `.env.example`. The inbox and API start without them. Fill those values before sending mail or running smart rules.

## Run on the host

Requires Python 3.11 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5434/hysp_mail
uv run bizs-agent-email database upgrade
uv run bizs-agent-email users create --email you@example.com --password 'choose-one'
uv run bizs-agent-email server start --port 8010
```

Inbox, from `frontend/`:

```sh
npm ci
npm run local
```

Vite listens on port 3001 and calls `http://127.0.0.1:8010`.

The inbound worker is separate:

```sh
uv run bizs-agent-email processor
```

## Configuration

Copy `.env.example`. `MAIL_FROM` is optional: when it is empty, a reply uses the signed-in user's address. Resend still has to allow that sender.

Smart rules call an OpenAI-compatible router. Set `HYSP_LLM_ROUTER_BASE_URL` and `HYSP_LLM_ROUTER_API_KEY` when you want that.

Behavior reference: [docs/design.md](docs/design.md).

## License

MIT + NO CLAUDE (`MITNC-1.0`). See [LICENSE](LICENSE).
