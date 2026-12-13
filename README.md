<div align="center">

# Email Triage Agent

**An AI assistant that watches your Gmail, sorts and summarizes new mail with Gemini, and writes reply drafts for you, without ever sending or deleting anything.**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Gemini](https://img.shields.io/badge/Google%20Gemini-4285F4?logo=google&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-black)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)

</div>

---

## What it does

Once set up, the agent runs by itself in the background. Every few minutes it checks Gmail for new mail and, for each message:

- **Classifies** it as `urgent`, `needs_reply`, `fyi` or `ignore`, and applies a Gmail label (`AI/urgent`, `AI/needs_reply`, `AI/fyi`, `AI/ignore`)
- **Scores urgency** from 1 (low) to 5 (critical)
- **Summarizes** it in a sentence or two
- **Drafts a reply** and saves it in Gmail Drafts (**it never sends**)
- **Alerts you on Telegram** for urgent mail and sends a daily digest (optional)
- **Exposes everything over MCP**, so Claude or any MCP client can answer "what needs my attention today?"
- **Learns from your corrections**: fix a wrong label and that correction is shown to the model as an example next time

## Safe by design

| Principle | How |
|---|---|
| No sending, no deleting | There is no send or delete tool anywhere in the API or MCP server |
| Drafts only | Replies are saved as Gmail drafts for you to review |
| Prompt-injection aware | Email text is treated as untrusted; even a tricked assistant cannot send or delete mail |
| Local by default | Docker binds the port to `127.0.0.1` only |
| Optional auth | Set `API_TOKEN` to require a bearer token on the API and `/mcp` |
| Quota-friendly | Known noise is skipped without calling the LLM; an email that fails 3 times is skipped |

## How it works

```mermaid
flowchart LR
    G[Gmail API] -->|new mail only| S[Scheduler]
    S --> R{Rules<br/>rules.yaml}
    R -->|ignore-listed| L[Label AI/ignore]
    R -->|everything else| M[Gemini<br/>classify · summarize · draft]
    M --> D[(SQLite)]
    M --> GL[Gmail labels + drafts]
    M -->|urgent| T[Telegram alert]
    D --> API[FastAPI REST]
    D --> MCP[MCP server]
```

## Tech stack

| Layer | Tool |
|---|---|
| Language | Python 3.10+ (Docker image uses 3.12) |
| API | FastAPI + Uvicorn |
| Scheduling | APScheduler 3.x |
| LLM | Google Gemini (free tier works) |
| Email | Gmail API with OAuth 2.0 (`gmail.modify` scope) |
| Storage | SQLite + SQLAlchemy |
| Agent access | Model Context Protocol (HTTP and stdio) |
| Deployment | Docker Compose, systemd, or Windows Task Scheduler |

## Project structure

```
Email_agent/
├── app/
│   ├── main.py          # FastAPI app, auth, routes, mounts /mcp
│   ├── triage.py        # Core loop: fetch → rules → LLM → label/draft → save
│   ├── agent.py         # Gemini prompt and structured output
│   ├── gmail.py         # Gmail client and OAuth (python -m app.gmail auth)
│   ├── rules.py         # VIP and ignore rules
│   ├── scheduler.py     # Automatic polling and daily digest
│   ├── worker.py        # Headless mode (scheduler only)
│   ├── mcp_server.py    # MCP tools, resource and prompt
│   ├── notify.py        # Telegram alerts
│   ├── queries.py       # Database queries
│   ├── models.py        # SQLAlchemy models
│   ├── schemas.py       # Pydantic schemas
│   └── config.py        # Settings from .env
├── deploy/              # systemd service file
├── tests/               # pytest suite
├── mcp_stdio.py         # Launcher for stdio MCP clients
├── rules.example.yaml
├── .env.example
├── Dockerfile
└── docker-compose.yml
```

## Getting started

### Prerequisites

- Python 3.10+ (or Docker)
- A Google account with the **Gmail API** enabled and an OAuth **Desktop app** `credentials.json` ([how](https://developers.google.com/gmail/api/quickstart/python))
- A free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)

### 1. Install

```bash
git clone https://github.com/MANAHILFATIMA177/Email_agent.git
cd Email_agent

python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure

```bash
mkdir data                      # put credentials.json here
cp .env.example .env            # Windows: copy .env.example .env
```

Edit `.env`, set `GEMINI_API_KEY`, and generate a token:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"   # paste as API_TOKEN
```

### 3. Log in to Google (once)

Run this on a machine with a browser. It creates `data/token.json`.

```bash
python -m app.gmail auth
```

> [!IMPORTANT]
> In Google Cloud, set the OAuth consent screen to **In production** (fine for personal use; you will see an "unverified app" warning once). Apps left in *Testing* get refresh tokens that expire after about 7 days, and the agent would silently stop. Please confirm this in Google's current docs.

### 4. (Optional) Add your rules

```bash
cp rules.example.yaml data/rules.yaml
```

```yaml
vip_senders:            # never ignored, urgency is at least 3
  - boss@company.com
  - "*@myuniversity.edu.pk"

ignore_senders:         # skipped without calling the LLM
  - noreply@somestore.com

skip_bulk_mail: false   # true = auto-ignore mail with an unsubscribe header
```

Changes apply on the next run, no restart needed.

## Running it

| Option | Command |
|---|---|
| **Docker (recommended)** | `docker compose up -d --build` |
| **Just trying it** | `uvicorn app.main:app` |
| **Headless (no API)** | `python -m app.worker` |
| **Linux service** | see [`deploy/email-agent.service`](deploy/email-agent.service) |
| **Windows** | Task Scheduler, trigger *At log on*, action `venv\Scripts\python.exe -m app.worker`, start in the project folder |

Docker restarts the agent after crashes and reboots. View logs with `docker compose logs -f`. On Linux, run `sudo chown -R 1000:1000 data` first.

With the API running, open **http://127.0.0.1:8000/docs** for interactive docs.

**Is it alive?** `GET /status` shows the last run time, stats and the last error. If Google login expires, `last_error` says so (and Telegram tells you, if enabled). Run `python -m app.gmail auth` again and the agent resumes by itself.

## Use it from MCP clients

| Type | Name | Purpose |
|---|---|---|
| Tool | `get_digest` | Recent mail, most urgent first |
| Tool | `list_emails` | Filter by category and urgency |
| Tool | `search_emails` | Search processed mail |
| Tool | `get_email_details` | Summary, labels and draft info for one email |
| Tool | `read_email_body` | Fetch the body live from Gmail |
| Tool | `correct_category` | Fix a wrong label (teaches the model) |
| Tool | `triage_now` | Run a pass immediately |
| Tool | `agent_status` | Health and last run |
| Resource | `emails://digest` | Plain-text digest |
| Prompt | `daily_briefing` | Ready-made morning briefing |

**HTTP** (service already running): `http://localhost:8000/mcp`, with `Authorization: Bearer <API_TOKEN>` if your client supports headers.

```bash
# Claude Code (no token)
claude mcp add --transport http email-agent http://localhost:8000/mcp
```

**stdio** (the client launches it). Use absolute paths:

```json
{
  "mcpServers": {
    "email-agent": {
      "command": "/full/path/venv/bin/python",
      "args": ["/full/path/Email_agent/mcp_stdio.py"]
    }
  }
}
```

Test with the inspector: `npx -y @modelcontextprotocol/inspector`

## REST API

All routes need `Authorization: Bearer <API_TOKEN>` when a token is set.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Liveness check (no auth) |
| `GET` | `/status` | Last run, stats, last error |
| `POST` | `/triage?limit=10` | Run a triage pass now |
| `GET` | `/emails` | List emails (`category`, `min_urgency`, `limit`) |
| `GET` | `/emails/{id}` | One email |
| `PATCH` | `/emails/{id}/category` | Correct the AI's category |
| `GET` | `/digest?hours=24` | Last N hours, most urgent first |

## Configuration

All settings live in `.env` (see [`.env.example`](.env.example)).

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | *(required)* | Your Gemini key |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Model to use |
| `REQUEST_DELAY_SECONDS` | `6` | Minimum gap between LLM calls (free-tier limit) |
| `POLL_INTERVAL_MINUTES` | `5` | How often Gmail is checked |
| `MAX_EMAILS_PER_RUN` | `10` | Emails handled per pass |
| `BOOTSTRAP_DAYS` | `2` | Look-back window on the first run |
| `ENABLE_SCHEDULER` | `true` | Turn automatic polling on or off |
| `TIMEZONE` | `UTC` | e.g. `Asia/Karachi` |
| `DIGEST_HOUR` | `8` | Hour for the daily digest, `-1` to disable (needs Telegram) |
| `API_TOKEN` | *(empty)* | **Required** if anything other than you can reach the port |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | *(empty)* | Enable phone alerts |
| `NOTIFY_MIN_URGENCY` | `4` | Alert threshold |
| `ENABLE_MCP_HTTP` | `true` | Serve MCP at `/mcp` |
| `MCP_ALLOWED_HOSTS` | *(empty)* | Extra hostnames, e.g. `mypc.local:8000` |

## Security and privacy notes

- Keep the port on localhost (Compose already does). If you expose it, set `API_TOKEN` and put HTTPS in front.
- Email text is attacker-controlled. The prompt and MCP results say so, but a connected assistant can still be tricked, which is why nothing here can send or delete mail.
- Free-tier Gemini may use your prompts to improve Google products. Email is sensitive, so consider a paid key.
- Telegram alerts send email summaries to Telegram's servers.
- Never commit `.env`, `credentials.json`, `token.json` or the `data/` folder.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Troubleshooting

| Problem | Fix |
|---|---|
| Nothing is processed after a few days | Google login expired. Check `GET /status`, then run `python -m app.gmail auth`. Make sure the consent screen is *In production*. |
| `429` / quota errors from Gemini | Increase `REQUEST_DELAY_SECONDS` or lower `MAX_EMAILS_PER_RUN`. |
| `Permission denied` on `data/` in Docker (Linux) | `sudo chown -R 1000:1000 data` |
| MCP client gets `401` | Send `Authorization: Bearer <API_TOKEN>`. |
| MCP client gets a host error | Add your hostname to `MCP_ALLOWED_HOSTS`. |

## Ideas for next steps

- Support for more mail providers (Outlook, IMAP)
- A small web dashboard for reviewing and correcting labels
- Per-sender tone and signature settings for drafts

## License

Released under the [MIT License](LICENSE). © 2026 MANAHILFATIMA177
