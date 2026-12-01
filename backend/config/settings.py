import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / ".env")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-not-secret")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "reviews",
]
MIDDLEWARE = [
    "django.middleware.common.CommonMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "reviewlens"),
        "USER": os.environ.get("POSTGRES_USER", "reviewlens"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "reviewlens"),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
REST_FRAMEWORK = {"UNAUTHENTICATED_USER": None}

LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "auto").strip().lower()
LLM_MODEL = os.environ.get("LLM_MODEL", "").strip()
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")

if LLM_PROVIDER not in {"auto", "openai", "groq"}:
    LLM_CONFIGURED = False
    LLM_CONFIGURATION_ERROR = "Set LLM_PROVIDER to auto, openai, or groq."
elif LLM_PROVIDER == "groq" and not GROQ_API_KEY:
    LLM_CONFIGURED = False
    LLM_CONFIGURATION_ERROR = "Add GROQ_API_KEY to .env to analyze imported reviews."
elif LLM_PROVIDER == "openai" and not OPENAI_API_KEY:
    LLM_CONFIGURED = False
    LLM_CONFIGURATION_ERROR = "Add OPENAI_API_KEY to .env to analyze imported reviews."
elif LLM_PROVIDER == "auto" and not (GROQ_API_KEY or OPENAI_API_KEY):
    LLM_CONFIGURED = False
    LLM_CONFIGURATION_ERROR = "Add GROQ_API_KEY or OPENAI_API_KEY to .env to analyze imported reviews."
else:
    LLM_CONFIGURED = True
    LLM_CONFIGURATION_ERROR = ""
