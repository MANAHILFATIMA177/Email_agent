# Email Triage Agent v2

Watches your Gmail by itself, classifies and summarizes new mail with Gemini, saves reply
**drafts** in Gmail (it never sends), labels messages `AI/urgent`, `AI/needs_reply`,
`AI/fyi`, `AI/ignore`, and can be queried from any MCP client.

## 1. One-time setup

1. `python -m venv venv`, activate it, then `pip install -r requirements.txt`
2. `mkdir data`, then put your Google OAuth **Desktop app** `credentials.json` in `data/`
   (Gmail API enabled).
3. Copy `.env.example` to `.env`, set `GEMINI_API_KEY`, and generate an `API_TOKEN`.
4. Log in to Google once, on a machine with a browser: `python -m app.gmail auth`
   This creates `data/token.json`.
5. Optional: copy `rules.example.yaml` to `data/rules.yaml` and edit it.

**Important:** in Google Cloud, set the OAuth consent screen to **In production**
(fine for personal use; you will see an "unverified app" warning once). Apps left in
"Testing" get refresh tokens that expire after about 7 days, and the agent would stop.
Please confirm this in Google's current docs.

## 2. Run it so you never have to run it again

**Docker (recommended):** `docker compose up -d --build`. It restarts after crashes and
reboots. Logs: `docker compose logs -f`. On Linux run `sudo chown -R 1000:1000 data` first.

**Windows without Docker:** Task Scheduler, trigger "At log on", action
`C:\path\to\venv\Scripts\python.exe -m app.worker`, start in the project folder.

**Linux without Docker:** see `deploy/email-agent.service`.

**Just trying it:** `uvicorn app.main:app` (API at http://127.0.0.1:8000/docs).

Check it is alive: `GET /status` shows the last run time, stats and last error.
If Google login expires, `last_error` says so (and Telegram tells you, if enabled).
Fix: run `python -m app.gmail auth` again; the agent resumes by itself.

## 3. Use it from MCP clients

Tools: `get_digest`, `list_emails`, `search_emails`, `get_email_details`,
`read_email_body`, `correct_category`, `triage_now`, `agent_status`.
Also a resource `emails://digest` and a prompt `daily_briefing`.
There is no send tool by design.

**HTTP** (service already running): URL `http://localhost:8000/mcp`. Send
`Authorization: Bearer <API_TOKEN>` if your client supports custom headers.
For Claude Code without a token: `claude mcp add --transport http email-agent http://localhost:8000/mcp`

**stdio** (client launches it): use absolute paths, e.g.

```json
{"mcpServers": {"email-agent": {
  "command": "/full/path/venv/bin/python",
  "args": ["/full/path/email-agent/mcp_stdio.py"]
}}}
```

Test with the MCP Inspector: `npx -y @modelcontextprotocol/inspector`.

## 4. How it behaves

- Every `POLL_INTERVAL_MINUTES` it asks Gmail only for mail added since last time.
- Rules (`rules.yaml`): VIP senders are never ignored; ignore-listed senders skip the LLM.
- Correct a mistake with `PATCH /emails/{id}/category` or the MCP tool: the label changes
  and the correction is shown to the model as an example next time.
- An email that fails 3 times is skipped, so it cannot burn quota forever.

## 5. Security notes

- Keep the port on localhost (compose already does). If you expose it, set `API_TOKEN`
  and put HTTPS in front.
- Email text is attacker-controlled. The prompt and MCP results say so, but a connected
  assistant can still be tricked, which is why nothing here can send mail or delete.
- Free-tier Gemini may use your prompts to improve Google products. Email content is
  sensitive, so consider a paid key.
- Telegram alerts send email summaries to Telegram's servers.

## 6. Tests

`pip install -r requirements-dev.txt && pytest`
