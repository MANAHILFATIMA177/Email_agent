from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- LLM -------------------------------------------------------------
    gemini_api_key: str
    # Check https://aistudio.google.com/rate-limit for the models your key may use.
    gemini_model: str = "gemini-2.5-flash"
    # Minimum gap between two LLM calls (free tiers have a requests-per-minute cap).
    request_delay_seconds: float = 6.0
    llm_max_retries: int = 3

    # --- Storage / files -------------------------------------------------
    database_url: str = "sqlite:///./emailagent.db"
    credentials_file: str = "credentials.json"
    token_file: str = "token.json"
    rules_file: str = "rules.yaml"

    # --- Automation ------------------------------------------------------
    enable_scheduler: bool = True
    poll_interval_minutes: int = 5
    max_emails_per_run: int = 10
    # First run (or after Gmail history expires): look back this many days.
    bootstrap_days: int = 2
    # An email that keeps failing is retried this many times, then skipped.
    max_attempts_per_email: int = 3
    triage_lock_ttl_seconds: int = 1800
    timezone: str = "UTC"
    # Hour (0-23, local time) for the daily digest. -1 disables it.
    digest_hour: int = 8

    # --- Security --------------------------------------------------------
    # If set, every API call and the /mcp endpoint need "Authorization: Bearer <token>".
    api_token: str = ""

    # --- Notifications (optional, Telegram) ------------------------------
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    notify_min_urgency: int = 4

    # --- MCP -------------------------------------------------------------
    enable_mcp_http: bool = True
    # Extra Host headers allowed on /mcp (comma separated), e.g. "mybox.local:8000".
    mcp_allowed_hosts: str = ""


settings = Settings()
