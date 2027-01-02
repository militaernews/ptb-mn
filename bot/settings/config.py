from os import getenv, environ
from typing import Final, FrozenSet

from dotenv import load_dotenv
from ptbkit import admin_ids, chat_id

load_dotenv()

DATABASE_URL: Final[str] = getenv("DATABASE_URL")  # .replace("postgres", "postgresql", 1)
DATABASE_URL_NN: Final[str] = getenv("DATABASE_URL_NN")
DATABASE_URL_TEST: Final[str] = getenv("DATABASE_URL_TEST")

TOKEN: Final[str] = getenv('TELEGRAM')
PORT: Final[int] = int(getenv("PORT", 8080))
TEST_MODE: Final[bool] = getenv("TESTING", False)
CONTAINER: Final[bool] = str(getenv('CONTAINER', 'False')).lower() == 'true'

RES_PATH: Final[str] = getenv("RES_PATH", "./res")

CHANNEL_SOURCE: Final[int] = int(getenv('CHANNEL_SOURCE'))


LOG_GROUP_ID: Final[int] = int(getenv('LOG_GROUP_ID', -1001338514957))
# LOG_GROUP_ID is configured without its -100 prefix in some deployments;
# ptbkit.chat_id adds it so send_message doesn't fail with "Chat not found".
LOG_GROUP: Final[int] = chat_id(LOG_GROUP_ID) or 0
THREAD_ID: Final[int] = int(getenv('THREAD_ID', 457))  # PTB-MN topic
PROTOCOL_CHAT: Final[int] = int(getenv('PROTOCOL_CHAT', 0))
# Comma-separated ids; the older JSON array form ([1, 2]) still works
ADMINS: Final[FrozenSet[int]] = admin_ids(getenv('ADMINS', '').strip().strip('[]'))

WARN_LIMIT: Final[int] = 3
MSG_REMOVAL_PERIOD: Final[int] = 1200

DIVIDER: Final[str] = "\n"

OPENROUTER_API_KEY: Final[str] = getenv('OPENROUTER_API_KEY')

# Local LLM used as a last-resort translation fallback (see util/translation.py)
OLLAMA_HOST: Final[str] = getenv('OLLAMA_HOST', 'http://ollama:11434')
OLLAMA_MODEL: Final[str] = getenv('OLLAMA_MODEL', 'qwen2.5:3b')
# Loading the model needs roughly 2 GB of RAM; below this much available host
# memory the fallback is skipped instead of triggering the kernel OOM killer.
OLLAMA_MIN_FREE_MB: Final[int] = int(getenv('OLLAMA_MIN_FREE_MB', '3000'))

