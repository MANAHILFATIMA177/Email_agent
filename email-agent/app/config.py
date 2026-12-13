from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # AI provider: "groq" or "gemini"
    llm_provider: str = "groq"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # Gmail search query: yahan se tay hota hai kaun si emails uthani hain
    gmail_query: str = "in:inbox is:unread newer_than:7d"

    max_emails_per_run: int = 10
    # Free tiers mein requests per minute limited hoti hain, is liye har email ke baad wait
    request_delay_seconds: float = 6.0
    database_url: str = "sqlite:///./emailagent.db"


settings = Settings()