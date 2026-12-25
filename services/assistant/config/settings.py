from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()

SECRET_KEY = env("ASSISTANT_SECRET_KEY", default="assistant-dev-insecure-change-me")
DEBUG = env.bool("ASSISTANT_DEBUG", default=False)
ALLOWED_HOSTS = env.list("ASSISTANT_ALLOWED_HOSTS", default=["*"])
PRODUCTION = env.bool("ASSISTANT_PRODUCTION", default=False)

# off until it is turned on: with it off every chat request answers 404
ENABLED = env.bool("ASSISTANT_ENABLED", default=False)

INSTALLED_APPS = ["chat", "retrieval"]
MIDDLEWARE = ["django.middleware.common.CommonMiddleware"]
ROOT_URLCONF = "config.urls"

DATABASES = {"default": env.db("ASSISTANT_DATABASE_URL")}
# a connection goes back to the pool before each model call, so the pool is sized by queries and not by chats in flight
DATABASES["default"]["CONN_MAX_AGE"] = 0
DATABASES["default"].setdefault("OPTIONS", {})["pool"] = {
    "min_size": 1,
    "max_size": env.int("ASSISTANT_DB_POOL_MAX_SIZE", default=4),
    "timeout": 5,
}

IDENTITY_JWKS_URL = env("IDENTITY_JWKS_URL", default="")
STOREFRONT_URL = env("ASSISTANT_STOREFRONT_URL", default="http://backend:8000")
# the storefront's cart and order tools; without it the assistant explains but does not order
MCP_URL = env("ASSISTANT_MCP_URL", default="")

# "fake" answers by fixed rules without a network, for tests and for work without a key
LLM_PROVIDER = env("ASSISTANT_LLM", default="fake")
GEMINI_API_KEY_FILE = env("ASSISTANT_GEMINI_API_KEY_FILE", default="")
GEMINI_URL = env("ASSISTANT_GEMINI_URL", default="https://generativelanguage.googleapis.com/v1beta")
GEMINI_MODEL = env("ASSISTANT_GEMINI_MODEL", default="gemini-3.1-flash-lite")
GEMINI_EMBEDDING_MODEL = env("ASSISTANT_GEMINI_EMBEDDING_MODEL", default="gemini-embedding-2")
# a call takes seconds as a rule and most of a minute now and then, a cut call is paid for and lost
LLM_TIMEOUT_SECONDS = env.float("ASSISTANT_LLM_TIMEOUT_SECONDS", default=45)
LLM_MAX_OUTPUT_TOKENS = env.int("ASSISTANT_LLM_MAX_OUTPUT_TOKENS", default=800)

# the least cosine similarity a passage needs to be shown to the model; below it the answer is "I do not know"
# measured per embedding model: their scales differ
MIN_SIMILARITY = env.float(
    "ASSISTANT_MIN_SIMILARITY", default=0.15 if LLM_PROVIDER == "fake" else 0.55
)

REDIS_URL = env("ASSISTANT_REDIS_URL", default="")

# messages of one person, per minute and per day
LIMIT_USER_PER_MINUTE = env.int("ASSISTANT_LIMIT_USER_PER_MINUTE", default=8)
LIMIT_USER_PER_DAY = env.int("ASSISTANT_LIMIT_USER_PER_DAY", default=100)
LIMIT_GUEST_PER_MINUTE = env.int("ASSISTANT_LIMIT_GUEST_PER_MINUTE", default=4)
LIMIT_GUEST_PER_DAY = env.int("ASSISTANT_LIMIT_GUEST_PER_DAY", default=30)
# messages from one address, whoever sends them: a guest gets a new identity by clearing cookies
LIMIT_ADDRESS_PER_MINUTE = env.int("ASSISTANT_LIMIT_ADDRESS_PER_MINUTE", default=15)
LIMIT_ADDRESS_PER_DAY = env.int("ASSISTANT_LIMIT_ADDRESS_PER_DAY", default=200)

# calls to the provider from the whole service, per model, and tokens over all of them
PROVIDER_PER_MINUTE = env.int("ASSISTANT_PROVIDER_PER_MINUTE", default=15)
PROVIDER_PER_DAY = env.int("ASSISTANT_PROVIDER_PER_DAY", default=500)
PROVIDER_TOKENS_PER_DAY = env.int("ASSISTANT_PROVIDER_TOKENS_PER_DAY", default=300_000)

CONVERSATION_DAYS = env.int("ASSISTANT_CONVERSATION_DAYS", default=30)

if LLM_PROVIDER not in ("fake", "gemini"):
    raise ImproperlyConfigured("ASSISTANT_LLM must be fake or gemini")

if PRODUCTION:
    if "change-me" in SECRET_KEY.lower() or "dev-" in SECRET_KEY.lower():
        raise ImproperlyConfigured(
            "ASSISTANT_SECRET_KEY must be set (no dev fallback) in production"
        )
    if "*" in ALLOWED_HOSTS:
        raise ImproperlyConfigured("ASSISTANT_ALLOWED_HOSTS must be restricted in production")
    if DEBUG:
        raise ImproperlyConfigured("ASSISTANT_DEBUG must be off in production")
    if ENABLED and LLM_PROVIDER == "fake":
        raise ImproperlyConfigured("production must not answer customers with the fake model")

LOG_LEVEL = env("ASSISTANT_LOG_LEVEL", default="INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "config.jsonlog.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        # one line per call with the full url, twice per chat message
        "httpx": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
