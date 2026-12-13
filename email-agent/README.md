# Email Triage Agent

An AI agent that reads your Gmail inbox, classifies each email, summarizes it, and saves a suggested reply as a **Gmail draft**. It runs on a 100% free stack and never sends an email on its own.

## Features

- **Classifies** each email as `urgent`, `needs_reply`, `fyi`, or `ignore`
- **Scores urgency** from 1 (low) to 5 (critical)
- **Summarizes** every email in 1-2 sentences
- **Drafts replies** for urgent and reply-needed emails, saved in Gmail Drafts
- **Labels** emails in Gmail (`AI/urgent`, `AI/needs_reply`, `AI/fyi`, `AI/ignore`)
- **Remembers** processed emails in SQLite, so nothing is processed twice
- **REST API** built with FastAPI, with automatic docs at `/docs`

## Tech Stack

| Layer | Tool |
|---|---|
| Language | Python 3.10+ |
| API framework | FastAPI + Uvicorn |
| Validation / settings | Pydantic, pydantic-settings |
| Database | SQLite + SQLAlchemy |
| Email | Gmail API (OAuth 2.0) |
| LLM | Google Gemini (free tier) |

## How It Works

```
Gmail API  ->  fetch new emails  ->  Gemini (classify, summarize, draft)
                                              |
                                  Pydantic validates the JSON
                                              |
              Gmail draft + label  <-  save result in SQLite
```

## Project Structure

```
email-agent/
├── app/
│   ├── __init__.py
│   ├── config.py      # settings loaded from .env
│   ├── schemas.py     # Pydantic models (LLM output, API responses)
│   ├── models.py      # SQLAlchemy database table
│   ├── gmail.py       # Gmail: fetch emails, labels, drafts
│   ├── agent.py       # Gemini: classify, summarize, draft
│   ├── triage.py      # main pipeline tying everything together
│   └── main.py        # FastAPI endpoints
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

## Prerequisites

- Python 3.10 or newer
- A Gmail account
- A free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)
- A Google Cloud project with the Gmail API enabled (no billing required)

## Setup

### 1. Open the correct folder

All commands must be run from the folder that **directly contains** `requirements.txt` and the `app/` folder. If you extracted a zip, there may be an extra nested folder, so check with:

```powershell
dir
```

You should see `app`, `requirements.txt`, and later `credentials.json` and `.env` in the list. If not, `cd` into the inner folder first.

### 2. Create a virtual environment and install dependencies

Do this **once**. If a `venv` folder already exists, skip creating it and only activate it.

```bash
python -m venv venv
```

Activate it:

```powershell
# Windows (PowerShell)
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate
```

If PowerShell says "running scripts is disabled", run this first, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Your prompt should now start with `(venv)`. Then install the libraries:

```bash
pip install -r requirements.txt
```

> **Note:** VS Code may create its own `.venv` folder and suggest selecting it. Ignore that and use `venv`, because the libraries are installed there. Do not run `python -m venv venv` again while `venv` is active; Windows will give a "Permission denied" error.

### 3. Configure environment variables

Copy `.env.example` to `.env` and fill in your key:

```env
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-2.5-flash
MAX_EMAILS_PER_RUN=10
REQUEST_DELAY_SECONDS=6
```

### 4. Set up Gmail access

1. Open the [Google Cloud Console](https://console.cloud.google.com) and create a project.
2. Go to **APIs & Services > Library** and enable the **Gmail API**.
3. Go to **Google Auth Platform > Audience**, keep the status as **Testing**, and add your Gmail address under **Test users**.
4. Go to **Credentials > Create Credentials > OAuth client ID**, choose **Desktop app**, and download the JSON.
5. Rename it to `credentials.json` and place it in the project root, next to `requirements.txt` (not inside `app/`).

## Usage

### Test the Gmail connection

```bash
python -m app.gmail
```

On the first run, Google login is required:

1. If a browser opens, log in. If nothing opens, the terminal prints a long link starting with `https://accounts.google.com/...`. **Ctrl + click** it (or copy it into your browser) and **keep the terminal open** while you log in.
2. Log in with the Gmail address you added as a **Test user**. If another account (for example a university account) is selected, choose **Use another account**.
3. When you see "Google hasn't verified this app", click **Advanced > Go to EMAIL-AGENT (unsafe) > Allow**. This is your own app, so it is safe.
4. After the page says the authentication flow has completed, return to the terminal. Your emails will be printed and a `token.json` file is saved, so you only log in once.

The login link is valid for one run only. If it fails, press Ctrl + C and run the command again to get a fresh link.

### Run the triage from the terminal

```bash
python -m app.triage
```

### Run the API server

```bash
uvicorn app.main:app --reload
```

Then open <http://127.0.0.1:8000/docs> to try the endpoints.

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/triage` | Process new emails (`limit` query parameter, 1-30) |
| `GET` | `/emails` | List saved results (filters: `category`, `min_urgency`, `limit`) |
| `GET` | `/emails/{id}` | Get a single saved email |
| `GET` | `/digest` | Important emails from the last N hours, most urgent first |
| `GET` | `/health` | Health check |

## Configuration

| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | required | Your Gemini API key |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model name |
| `MAX_EMAILS_PER_RUN` | `10` | Emails processed per run |
| `REQUEST_DELAY_SECONDS` | `6` | Pause between emails to respect free-tier rate limits |
| `DATABASE_URL` | `sqlite:///./emailagent.db` | Database location |

## Safety and Privacy

- **Drafts only.** The code never calls Gmail's send function. You review and send replies yourself.
- **Prompt injection protection.** Email text is treated as untrusted data, and the model is instructed never to follow instructions found inside an email.
- **Secrets stay local.** `.env`, `credentials.json`, `token.json`, and `*.db` are listed in `.gitignore`. Never commit them.
- **Free-tier data note.** On the Gemini free tier, email content is sent to Google and may be used to improve their products. Avoid running this on sensitive or work/university mail, or switch to a local model (such as Ollama) by editing `app/agent.py`.
- **Minimal permissions.** The app requests the `gmail.modify` scope, which is needed for labels and drafts.

## Troubleshooting

| Problem | Fix |
|---|---|
| `FileNotFoundError: credentials.json` | Move the file to the project root, next to `requirements.txt`, not inside `app/`. Also check you are in the correct folder with `dir` |
| `requirements.txt` or `app` not found | You are in the wrong (outer) folder. Run `cd email-agent` to enter the inner folder that contains them |
| Prompt shows `(.venv)` and libraries are missing | Run `deactivate`, then activate the correct environment with `venv\Scripts\activate` |
| `Permission denied` when running `python -m venv venv` | `venv` already exists and is in use. Do not create it again, just activate it |
| PowerShell: running scripts is disabled | Run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, then activate again |
| Terminal shows a login link and waits | Not an error. Open the link in your browser, log in, and keep the terminal open |
| `Access blocked: has not completed the Google verification process` | Add your email under **Audience > Test users** and log in with that exact account |
| Login does not complete after changing scopes | Delete `token.json` and run again |
| `429` or quota errors from Gemini | Lower `MAX_EMAILS_PER_RUN` or raise `REQUEST_DELAY_SECONDS` |
| `ModuleNotFoundError` | Activate the virtual environment and run `pip install -r requirements.txt` |
| Command not found / wrong folder | Run commands from the folder that contains `requirements.txt` and `app/` |

## Roadmap

- [ ] Scheduled automatic runs (APScheduler)
- [ ] Daily digest delivered by email or Telegram
- [ ] Basic automated tests (pytest)
- [ ] Docker and deployment
- [ ] Optional local LLM support (Ollama)

## License

For personal and learning use.