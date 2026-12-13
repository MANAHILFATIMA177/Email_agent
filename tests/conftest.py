import os
import tempfile

# Must be set BEFORE any `app` import: settings are read once at import time.
_tmp = tempfile.mkdtemp(prefix="emailagent-test-")
os.environ["GEMINI_API_KEY"] = "test-key"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["ENABLE_SCHEDULER"] = "false"
os.environ["REQUEST_DELAY_SECONDS"] = "0"
os.environ["RULES_FILE"] = f"{_tmp}/rules.yaml"
os.environ["TOKEN_FILE"] = f"{_tmp}/token.json"
os.environ["API_TOKEN"] = ""
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_CHAT_ID"] = ""

import pytest  # noqa: E402

from app import models  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    models.Base.metadata.drop_all(models.engine)
    models.init_db()
    yield


@pytest.fixture
def rules_file():
    return os.environ["RULES_FILE"]
