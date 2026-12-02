import os
import sys
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get("SECRET_KEY", "unsafe-default-secret")

# Retired SECRET_KEY values, newest first. VendorLink chat reads messages and
# files sealed with any of them and writes with SECRET_KEY, so the key can be
# rotated without stranding existing conversations (vendorlink/fields.py).
VENDORLINK_CHAT_FALLBACK_KEYS = [
    key.strip() for key in os.environ.get("VENDORLINK_CHAT_FALLBACK_KEYS", "").split(",") if key.strip()
]
DEBUG = os.environ.get("DJANGO_DEBUG", "False") == "True"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

# Trust HTTPS origins derived from ALLOWED_HOSTS so CSRF works behind nginx SSL proxy
CSRF_TRUSTED_ORIGINS = [
    f"https://{host}"
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host not in ("localhost", "127.0.0.1", "")
]
INSTALLED_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "social_django",
    "main",
    "channels",
    "corsheaders",
    "rs2t",
    "product_scanning",
    "meritrack",
    "threepl_consignment",
    "proctorship",
    "ai_sales_agent_dashboard",
    "logistics_performance",
    "vat_reconciliation",
    "ui",
    "warehouse_inspection",
    "material_rework",
    "billing_dashboard",
    "payment_tracker",
    "visa_management",
    "pr_tracker",
    "subsidiary_logistic",
    "grocery_stock",
    "global_service_procurement",
    "epcg_license",
    "vendorlink",
    "merilv",
    "real_estate",
    "export_e2c",
    "reconciliation",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "main.timezones.UserTimezoneMiddleware",  # dates and times in the person's zone: their device's, or their choice
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "social_django.middleware.SocialAuthExceptionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "main.middleware.NoCacheAuthMiddleware",  # Cache busting for auth pages
    "main.middleware.ForcePasswordChangeMiddleware",  # Vendor first-login password change
    "logistics_performance.middleware.CurrentUserMiddleware",  # auto-stamp created_by/updated_by
]

# CORS (for WebSocket / frontend calls)
CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOW_CREDENTIALS = True

# Session security
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = False  # Set to True in production with HTTPS
SESSION_COOKIE_SAMESITE = "Lax"

ROOT_URLCONF = "core.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # vendorlink/UI/ holds the Geo Command Centre — its data, routes and
        # assets live together in that one folder rather than being split
        # across the shared templates tree. APP_DIRS only looks in an app's own
        # templates/, so this nested one is named explicitly.
        "DIRS": [BASE_DIR / "templates", BASE_DIR / "vendorlink" / "UI" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "social_django.context_processors.backends",
                "social_django.context_processors.login_redirect",
                "core.context_processors.app_settings",
                "core.context_processors.nav_access",
                "core.context_processors.lp_divisions",
                "core.context_processors.lp_masters",
                "core.context_processors.feedback_fab",
                "ui.context_processors.ui_assets",
                # Resolves the "Back" target for every VendorLink screen from
                # the hierarchy in vendorlink/navigation.py. A processor rather
                # than a context key because the module has no shared shell and
                # its screens are built by seven different view modules — see
                # that file's docstring. Returns {} off VendorLink.
                "vendorlink.navigation.back_link",
                "main.timezones.context",
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "django_db"),
        "USER": os.environ.get("POSTGRES_USER", "django_user"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "django_password"),
        "HOST": os.environ.get("DB_HOST", "host.containers.internal"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": True,
    },
}

# Add the AI Sales Agent dedicated MySQL DB only when fully configured
_ai_mysql_host = os.environ.get("AI_AGENT_MYSQL_HOST")
if _ai_mysql_host:
    DATABASES["ai_sales_agent_dashboard"] = {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("AI_AGENT_MYSQL_DB"),
        "USER": os.environ.get("AI_AGENT_MYSQL_USER"),
        "PASSWORD": os.environ.get("AI_AGENT_MYSQL_PASSWORD"),
        "HOST": _ai_mysql_host,
        "PORT": os.environ.get("AI_AGENT_MYSQL_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
        "CONN_MAX_AGE": 600,
    }

DATABASE_ROUTERS = ["core.db_routers.AppDatabaseRouter"]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [
    BASE_DIR / "static",  # Your source static folder
    # Same reason as the template DIRS above: the Geo Command Centre's CSS and
    # JS sit beside the code that serves them.
    BASE_DIR / "vendorlink" / "UI" / "static",
]
# Use basic static file storage instead of compressed manifest (easier for Docker)
STATICFILES_STORAGE = "django.contrib.staticfiles.storage.StaticFilesStorage"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Uploads that must NOT be reachable by URL (Logistics Performance's Location
# and LP upload files and their rejects reports). media/private/ is the one
# folder core/urls.py refuses to serve, so a file here is handed out only by a
# view that checks who is asking. It sits under MEDIA_ROOT so it lives on the
# same persistent ./media mount as every other upload.
PRIVATE_MEDIA_ROOT = MEDIA_ROOT / "private"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Authentication URLs
LOGIN_URL = "/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/"
SOCIAL_AUTH_LOGIN_ERROR_URL = "/"

# Django REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}

# ✅ Use ONLY social-auth's built-in Zoho backend (NO custom backend.py or pipeline.py)
AUTHENTICATION_BACKENDS = [
    "main.backends.ZohoOAuth2",  # Custom Zoho backend
    "main.backends.UsernameOrEmailBackend",
    "django.contrib.auth.backends.ModelBackend",
]

SOCIAL_AUTH_PIPELINE = (
    "social_core.pipeline.social_auth.social_details",
    "social_core.pipeline.social_auth.social_uid",
    "social_core.pipeline.social_auth.auth_allowed",
    "social_core.pipeline.social_auth.social_user",
    # If admin pre-created a user with this email, link to that account
    # instead of creating a duplicate one (preserves group memberships).
    "main.pipeline.associate_by_email",
    "social_core.pipeline.user.get_username",
    "social_core.pipeline.user.create_user",
    "social_core.pipeline.social_auth.associate_user",
    "social_core.pipeline.social_auth.load_extra_data",
    "social_core.pipeline.user.user_details",
)

# File uploads
DATA_UPLOAD_MAX_MEMORY_SIZE = 52428800
FILE_UPLOAD_MAX_MEMORY_SIZE = 52428800

# ============================================================================
# ZOHO OAUTH2 CONFIGURATION (Using built-in social-auth backend)
# ============================================================================

# Zoho OAuth credentials
SOCIAL_AUTH_ZOHO_KEY = os.environ.get("ZOHO_CLIENT_ID")
SOCIAL_AUTH_ZOHO_SECRET = os.environ.get("ZOHO_CLIENT_SECRET")

# ✅ OAuth scopes - use ZohoCRM scopes that provide user info
SOCIAL_AUTH_ZOHO_SCOPE = [
    # 'profile.userphoto.READ',
    "profile.userinfo.READ",
]
# ✅ CRITICAL: Handle duplicate accounts
SOCIAL_AUTH_ALWAYS_UPDATE_USER = True
SOCIAL_AUTH_USERNAME_IS_FULL_EMAIL = False
SOCIAL_AUTH_PROTECTED_USER_FIELDS = ["email"]

# ✅ Don't raise errors
SOCIAL_AUTH_RAISE_EXCEPTIONS = False

# ✅ Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "vat": {"format": "%(asctime)s %(levelname)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
        "vat_file": {
            "class": "logging.FileHandler",
            "filename": str(BASE_DIR / "logs" / "vat_pipeline.log"),
            "encoding": "utf-8",
            "formatter": "vat",
        },
    },
    "loggers": {
        "main.backends": {
            "handlers": ["console"],
            "level": "INFO",
        },
        # VAT pipeline → console (container logs) + logs/vat_pipeline.log (host)
        "vat_reconciliation": {
            "handlers": ["console", "vat_file"],
            "level": "INFO",
            "propagate": False,
        },
        # Proctorship → console: the request timer starting, requests it moves on, emails that fail
        "proctorship": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}


# ✅ Domain whitelist for email verification (ZOHO backend setting).
# The Meril group's Zoho domains. Visa Management reads this same list
# (visa_management/access.py), so a domain added here opens both.
SOCIAL_AUTH_ZOHO_WHITELISTED_DOMAINS = [
    "merillife.com",
    "meril.com",
    "meril.in",
    "merillife.in",
    "merillife.de",
    "merilacademy.com",
    "merilathome.com",
    "merilgenomics.com",
    "merilvision.com",
    "bigstt.in",
    "riresearch.in",
    "microlifescience.com",
    "skfin.net",
    "treatmentzaroorihai.com",
    "zdserviceaccounts.com",
]

# ✅ Require email from Zoho
SOCIAL_AUTH_ZOHO_REQUIRE_EMAIL = True

# ✅ Auto-create users with these fields
SOCIAL_AUTH_USER_FIELDS = ["username", "email", "first_name", "last_name"]

SOCIAL_AUTH_USER_DATA_URL = "https://accounts.zoho.in/oauth/user/info"

# Security (Production)
if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Required for django.template.context_processors.debug to expose `debug=True` in templates
if DEBUG:
    INTERNAL_IPS = ["127.0.0.1", "::1", "localhost"]

# Matomo analytics — an explicit switch rather than a DEBUG derivative.
# templates/_matomo.html used to gate on `{% if not debug %}`, but Django only
# sets that template variable when DEBUG is on AND the request IP is in
# INTERNAL_IPS. Behind nginx every request arrives from 127.0.0.1, which is in
# the list above, so on any DEBUG deployment the guard matched real browser
# traffic and suppressed tracking site-wide. Gating on DEBUG directly has the
# same problem wherever DEBUG is left on. Set MATOMO_ENABLED=False in the
# environment to keep a local or throwaway instance out of the analytics.
MATOMO_ENABLED = os.environ.get("MATOMO_ENABLED", "True") == "True"

# ...and the host must be a production entry point as well, because the switch
# above defaults to on and so does nothing until someone remembers to set it —
# every dev container and fresh clone reported into the live site by default.
# The host is the one thing a non-production instance cannot accidentally share
# with production, which DEBUG very much can: this deployment runs
# DJANGO_DEBUG=True in production, so DEBUG is True everywhere and says nothing
# about which environment is which.
#
# Production is nexgen.e-meril.in and nothing else. Everything else that serves
# this codebase — gpt.e-meril.in, the 10.10.30.160 LAN address, localhost — is a
# non-production instance and is now silently untracked, which is what stopped
# their traffic from landing in the live Matomo site. Override with
# MATOMO_HOSTS=a,b when the deployment moves or gains a domain.
MATOMO_HOSTS = {
    host.strip().lower()
    for host in os.environ.get("MATOMO_HOSTS", "nexgen.e-meril.in").split(",")
    if host.strip()
}

# Debug output
if DEBUG:
    print("\n" + "=" * 70)
    print("🔐 ZOHO OAUTH2 CONFIGURATION")
    print("=" * 70)
    print("✓ Backend: social_core.backends.zoho.ZohoOAuth2 (Built-in)")
    print(f"✓ Client ID exists: {bool(SOCIAL_AUTH_ZOHO_KEY)}")
    print(f"✓ Client Secret exists: {bool(SOCIAL_AUTH_ZOHO_SECRET)}")
    if SOCIAL_AUTH_ZOHO_KEY:
        print(f"✓ Client ID: {SOCIAL_AUTH_ZOHO_KEY}")
    else:
        print("❌ ZOHO_CLIENT_ID not found in environment!")
    if SOCIAL_AUTH_ZOHO_SECRET:
        print(f"✓ Client Secret: {SOCIAL_AUTH_ZOHO_SECRET[:20]}...")
    else:
        print("❌ ZOHO_CLIENT_SECRET not found in environment!")
    print(f"✓ OAuth Scopes: {SOCIAL_AUTH_ZOHO_SCOPE}")
    print(f"✓ Whitelisted Domains: {SOCIAL_AUTH_ZOHO_WHITELISTED_DOMAINS}")
    print(f"✓ Require Email: {SOCIAL_AUTH_ZOHO_REQUIRE_EMAIL}")
    print("✓ Callback URL: http://localhost:8080/oauth/complete/zoho/")
    print("✓ Authorization: https://accounts.zoho.in/oauth/v2/auth")
    print("✓ Token Exchange: https://accounts.zoho.in/oauth/v2/token")
    print(f"✓ User Data: {SOCIAL_AUTH_USER_DATA_URL}")
    print("=" * 70 + "\n")


ASGI_APPLICATION = "core.asgi.application"

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    }
}

AUDIO_QUEUE_SIZE = int(os.environ.get("AUDIO_QUEUE_SIZE", 500))
MAX_AUDIO_WORKERS = int(os.environ.get("MAX_AUDIO_WORKERS", 4))

# Optional. The rs2t translator no longer uses it (local Whisper + self-hosted
# Ollama); the GS1 parsers in meritrack/product_scanning treat
# it as an optional enrichment step and degrade gracefully without it.
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

MAX_WORKERS = int(os.getenv("MAX_WORKERS", "3"))

# ─── rs2t translator: self-hosted Ollama (translation) ─────────────────────
# Ollama runs on this host; django_app uses network_mode: host, so localhost
# reaches it directly. No API key of any kind is involved.
OLLAMA_BASE_URL   = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL      = os.getenv("OLLAMA_MODEL", "qwen3:8b")
OLLAMA_TIMEOUT    = float(os.getenv("OLLAMA_TIMEOUT", "20"))
# Keep the model resident between chunks so the fallback path never pays a
# cold model load (~70s for qwen3:8b).
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
# Post-session summary. Runs once when a session is saved, so it can afford a
# longer budget than the per-chunk translation path.
OLLAMA_SUMMARY_TIMEOUT    = float(os.getenv("OLLAMA_SUMMARY_TIMEOUT", "45"))
OLLAMA_SUMMARY_MAX_TOKENS = int(os.getenv("OLLAMA_SUMMARY_MAX_TOKENS", "400"))
OLLAMA_SUMMARY_MAX_LINES  = int(os.getenv("OLLAMA_SUMMARY_MAX_LINES", "60"))
# Warmup runs once per connection and must outlast a cold model load (~70s for
# qwen3:8b), otherwise the opening sentences of a session go out untranslated.
OLLAMA_WARMUP_TIMEOUT     = float(os.getenv("OLLAMA_WARMUP_TIMEOUT", "120"))

# ─── rs2t translator: transcript unit buffering ────────────────────────────
# Audio arrives in fixed windows, but translating each window alone yields
# disconnected, over-literal output. Windows are buffered into a "unit" — a
# complete enough thought — before being translated with the previous unit as
# context.
RS2T_MIN_UNIT_WORDS = int(os.getenv("RS2T_MIN_UNIT_WORDS", "4"))
RS2T_MAX_UNIT_WORDS = int(os.getenv("RS2T_MAX_UNIT_WORDS", "40"))
# Flush a trailing fragment this long after the last window, so the end of a
# sentence is never stranded in the buffer when the speaker stops.
RS2T_UNIT_IDLE_FLUSH_SECONDS = float(os.getenv("RS2T_UNIT_IDLE_FLUSH_SECONDS", "1.2"))
# How long a window waits for its turn to be emitted before assuming the window
# ahead of it died. Must exceed the slowest single transcription.
RS2T_ORDER_WAIT_SECONDS = float(os.getenv("RS2T_ORDER_WAIT_SECONDS", "25"))
# Glossary terms injected into the Whisper and translation prompts. Whisper's
# initial_prompt shares the model's 224-token window, so this is capped.
RS2T_GLOSSARY_PROMPT_TERMS = int(os.getenv("RS2T_GLOSSARY_PROMPT_TERMS", "40"))
# Require a logged-in user on the /ws/rs2t/ socket. The page is @login_required
# but the socket was not, so it could be driven anonymously. Sessions are
# private per user, so this should stay on.
RS2T_REQUIRE_AUTH = os.getenv("RS2T_REQUIRE_AUTH", "True") == "True"

# ─── rs2t translator: local Whisper (speech-to-text) ───────────────────────
# faster-whisper / CTranslate2, running in-process. Weights are cached under
# WHISPER_MODEL_DIR (bind-mounted, so they survive image rebuilds) and are
# downloaded on first use.
WHISPER_MODEL_SIZE   = os.getenv("WHISPER_MODEL_SIZE", "small")
WHISPER_DEVICE       = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
WHISPER_MODEL_DIR    = os.getenv("WHISPER_MODEL_DIR", str(BASE_DIR / "media" / "whisper_models"))
WHISPER_CPU_THREADS  = int(os.getenv("WHISPER_CPU_THREADS", "16"))
WHISPER_BEAM_SIZE    = int(os.getenv("WHISPER_BEAM_SIZE", "1"))  # 1 = greedy, lowest latency

# ─── VAT Reconciliation module ─────────────────────────────────────────────
# OCR provider: "ai_extractor" (AI Data Extractor V3 — OCR + translation +
# extraction in one call) or "ocrspace" (OCR.space + translation webhook).
VAT_OCR_PROVIDER       = os.getenv("VAT_OCR_PROVIDER", "ai_extractor")
# Credentials come from .env only — no fallback. A default here is a secret
# committed to the repository, readable by anyone with clone access and
# preserved in history forever.
VAT_OCR_SPACE_API_KEY  = os.getenv("VAT_OCR_SPACE_API_KEY", "")
VAT_OCR_SPACE_URL      = os.getenv("VAT_OCR_SPACE_URL", "https://api.ocr.space/parse/image")
VAT_OCR_LANGUAGE       = os.getenv("VAT_OCR_LANGUAGE", "eng")   # default OCR language

# AI Data Extractor API (JWT-secured; V3 endpoint does OCR + translation + extraction).
VAT_AI_EXTRACTOR_URL       = os.getenv("VAT_AI_EXTRACTOR_URL", "http://10.10.30.160:5001")
VAT_AI_EXTRACTOR_USERNAME  = os.getenv("VAT_AI_EXTRACTOR_USERNAME", "")
VAT_AI_EXTRACTOR_PASSWORD  = os.getenv("VAT_AI_EXTRACTOR_PASSWORD", "")

# Translation via the internal webhook
VAT_TRANSLATE_PROVIDER     = os.getenv("VAT_TRANSLATE_PROVIDER", "webhook")
VAT_TRANSLATE_WEBHOOK_URL  = os.getenv("VAT_TRANSLATE_WEBHOOK_URL", "https://ai.e-meril.in/webhook/translate")

# Field extraction strategy (parse English text back into structured fields)
VAT_EXTRACT_PROVIDER   = os.getenv("VAT_EXTRACT_PROVIDER", "rules")

# FX rate source for currency normalization (no key required).
VAT_FX_PROVIDER        = os.getenv("VAT_FX_PROVIDER", "open.er-api.com")

# ─── Email (SMTP) ──────────────────────────────────────────────────────────
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.zoho.in")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", 587))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True") == "True"
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "False") == "True"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", os.getenv("WAREHOUSE_INSPECTION_EMAIL_TIMEOUT", "20")))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "noreply@merillife.com")
WAREHOUSE_INSPECTION_SUMMARY_EMAILS = [
    email.strip()
    for email in os.getenv("WAREHOUSE_INSPECTION_SUMMARY_EMAILS", "").replace(";", ",").split(",")
    if email.strip()
]
WAREHOUSE_INSPECTION_DEBUG_INTERNAL_EMAILS = [
    email.strip()
    for email in os.getenv(
        "WAREHOUSE_INSPECTION_DEBUG_INTERNAL_EMAILS",
        "smith.kansara@merillife.com",
    ).replace(";", ",").split(",")
    if email.strip()
]
WAREHOUSE_INSPECTION_DEBUG_FLOOR_EMAILS = os.getenv(
    "WAREHOUSE_INSPECTION_DEBUG_FLOOR_EMAILS",
    (
        "Ground Floor=vipul.ramani@merillife.com;"
        "1st Floor=himanshu.singh@merillife.com;"
        "2nd Floor=kailash.koli@merillife.com;"
        "3rd Floor=manas.jain@merillife.com"
    ),
)
WAREHOUSE_INSPECTION_SEND_RESPONSIBLE_EMAILS = os.getenv(
    "WAREHOUSE_INSPECTION_SEND_RESPONSIBLE_EMAILS",
    "True",
).lower() in ("true", "1", "yes", "on")

# Public base URL used in email links
SITE_URL = os.getenv("SITE_URL", "http://nexgen.e-meril.in")

# Proctorship test mode: the inboxes that get every email meant for a proctor,
# comma-separated. Masters → Request settings switches test mode on and off, and
# its own inboxes, when given, are used instead of these.
PROCTORSHIP_TEST_RECIPIENTS = os.getenv("PROCTORSHIP_TEST_RECIPIENTS", "")
# Who emails to proctors come from, as "Name <address>" on DEFAULT_FROM_EMAIL's domain. Empty: DEFAULT_FROM_EMAIL.
# Masters → Request settings can override it; other proctorship and app emails always use DEFAULT_FROM_EMAIL.
PROCTORSHIP_FROM_EMAIL = os.getenv("PROCTORSHIP_FROM_EMAIL", "")
# The approvers (Vishesh), comma-separated: they approve every proctorship request and hear every answer.
# Masters → Request settings can override them.
PROCTORSHIP_APPROVERS = os.getenv("PROCTORSHIP_APPROVERS", "")

# ─── Meril-V outbound scanner diagnostics ───────────────────────────────────
# Logs why each outbound scan matched or was rejected. A rejection reads as
# "the scanner is broken" from the floor, and wrong-batch, unresolved-material
# and exhausted-line are indistinguishable from the outside. Off by default —
# it is per-scan and noisy — and read once in
# merilv.services.entities.get_outbound_settings, which is the module allowed
# to touch Django from the engine layer.
DEBUG_SCANNER_MATCH = os.getenv("DEBUG_SCANNER_MATCH", "False") == "True"

# ─── VendorLink AI Bid Evaluator (OpenAI) ───────────────────────────────────
# Uses OPENAI_API_KEY (defined above). Model must support structured outputs
# (json_schema response_format) — gpt-4o-2024-08-06 or newer.
OPENAI_VENDORLINK_MODEL = os.getenv("OPENAI_VENDORLINK_MODEL", "gpt-4o-2024-08-06")

# Test / override notification recipient (set in .env for dev)
TEST_NOTIFICATION_EMAIL = os.getenv("TEST_NOTIFICATION_EMAIL", "manas.jain@merillife.com")

# ─── Visa Management ───────────────────────────────────────────────────────
# Visa mail goes out under the SCM digital support mailbox rather than the
# site-wide noreply address, so replies reach a monitored inbox. `or` (not a
# getenv default) so an env var present-but-empty still falls back.
VISA_FROM_EMAIL = os.getenv("VISA_FROM_EMAIL") or "scm.digitalsupport@merillife.com"

VISA_DEPT_EMAILS = [
    e.strip()
    for e in os.getenv("VISA_DEPT_EMAILS", "").replace(";", ",").split(",")
    if e.strip()
]

# ─── Redis (shared cache + Celery broker) ──────────────────────────────────
# One Redis, two databases: the task queue on /0 and the cache on /1, so a
# cache.clear() (FLUSHDB) can never wipe queued jobs. REDIS_URL carries no DB
# number, e.g. redis://:<password>@127.0.0.1:6380 — keep it unquoted in .env,
# podman's env_file passes quote marks through.
#
# Unset → everything behaves as before Redis existed: an in-process cache and
# background work on threads (core/background.py). CI and the test runner
# always take that path; `manage.py test` ignores REDIS_URL so a test's
# cache.clear() can never reach a live Redis.
_RUNNING_TESTS = len(sys.argv) > 1 and sys.argv[1] == "test"
REDIS_URL = "" if _RUNNING_TESTS else os.getenv("REDIS_URL", "").strip().strip("\"'").rstrip("/")

if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": os.getenv("REDIS_CACHE_URL", f"{REDIS_URL}/1"),
            "KEY_PREFIX": "nexgen",
            "OPTIONS": {
                # Redis down must mean a cache miss, never a 500.
                "IGNORE_EXCEPTIONS": True,
                "SOCKET_CONNECT_TIMEOUT": 1,
                "SOCKET_TIMEOUT": 2,
            },
        }
    }
    DJANGO_REDIS_LOG_IGNORED_EXCEPTIONS = True

# ─── Celery (background tasks) ─────────────────────────────────────────────
# Work only reaches the queue when a worker answers a ping (core/background.py);
# otherwise it runs on a thread exactly as it did before the worker existed.
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL") or (
    f"{REDIS_URL}/0" if REDIS_URL else "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
# Nothing reads a task's return value; the job rows carry the outcome.
CELERY_TASK_IGNORE_RESULT = True
# Jobs are long (imports, AI calls). Prefetching would park a second job behind
# a 20-minute one on the same process while another process sits idle.
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# acks_late stays OFF on purpose: a redelivered append-mode reconciliation
# import (or a notification) would run twice.
CELERY_TASK_ACKS_LATE = False
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_CONNECTION_TIMEOUT = 2
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 2, "socket_timeout": 10}
# Run tasks inline (no worker/broker) when True — handy for local/dev.
CELERY_TASK_ALWAYS_EAGER = os.getenv("CELERY_TASK_ALWAYS_EAGER", "False") == "True"

# A reconciliation job still queued/running after this long is reported as
# failed: the thread or worker that held it died (a restart, a deploy). The
# Celery task carries the same hard time limit, so it can never outlive it.
RECON_JOB_TIMEOUT_MINUTES = int(os.getenv("RECON_JOB_TIMEOUT_MINUTES", "180"))

# Billing dump upload: process in a Celery worker instead of the request
# thread. Off by default so uploads keep working where no worker/redis runs
# (falls back to synchronous, still with the reader/batch speedups).
BILLING_ASYNC_UPLOAD = os.getenv("BILLING_ASYNC_UPLOAD", "False") == "True"

# Location Master bulk upload: a 6-7 lakh row sheet cannot be validated and
# written inside a request — it runs for minutes and the gateway gives up long
# first. On by default (unlike billing) because there is a thread fallback for
# machines with no worker, so turning it on costs nothing where redis is
# missing. Set to False only to force the import inline, as the tests do.
LOCATION_ASYNC_UPLOAD = os.getenv("LOCATION_ASYNC_UPLOAD", "True") == "True"

# Row count above which an upload stops being previewed in the browser and
# becomes a background job. Below it the existing preview/confirm flow is
# unchanged — people reviewing a 200-row correction still get to see it first.
LOCATION_SYNC_MAX_ROWS = int(os.getenv("LOCATION_SYNC_MAX_ROWS", "5000"))

# The same limit for the Logistics Performance upload. Uses the same worker
# and the same LOCATION_ASYNC_UPLOAD switch.
LP_SYNC_MAX_ROWS = int(os.getenv("LP_SYNC_MAX_ROWS", "5000"))


# Real Estate dashboard — the portfolio panels read the .NET handlers
# (GenerateSID.ashx, RealEstateHandler.ashx) rather than the local tables.
# Credentials come from .env only; with none set the dashboard says so instead
# of calling the handler. Inside the django_app container "localhost" is the
# container itself, so a local IIS Express needs a URL the container can reach.
def _env_unquoted(name):
    """os.getenv without one surrounding pair of quotes. A value with $ or #
    has to be quoted in .env for Docker Compose, which strips the quotes;
    podman's env_file keeps them, so the handler got the password with its
    quote marks and refused it ("Invalid credentials")."""
    value = os.getenv(name)
    if value and len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


REAL_ESTATE_API_BASE_URL = _env_unquoted("REAL_ESTATE_API_BASE_URL")
REAL_ESTATE_API_USERNAME = _env_unquoted("REAL_ESTATE_API_USERNAME")
REAL_ESTATE_API_PASSWORD = _env_unquoted("REAL_ESTATE_API_PASSWORD")
# IIS Express answers only requests addressed to "localhost". When the base
# URL is the host's IP (as it must be from the container), send
# REAL_ESTATE_API_HOST_HEADER=localhost:56368 so IIS Express still accepts it.
REAL_ESTATE_API_HOST_HEADER = os.getenv("REAL_ESTATE_API_HOST_HEADER")
# Defaults, like every other numeric setting here: .env is not in the image
# or the CI checkout, and float(None) raises at import — every manage.py
# command, and the smoke job's first step, would die before doing anything.
REAL_ESTATE_API_TIMEOUT = float(os.getenv("REAL_ESTATE_API_TIMEOUT", "15"))
# How long one fetch of the register serves the cards and every panel.
REAL_ESTATE_API_CACHE_SECONDS = int(os.getenv("REAL_ESTATE_API_CACHE_SECONDS", "300"))

# Export E2E's Export Shipment tab reads ExportShipmentDataHandler.ashx on the
# same service, with the REAL_ESTATE_API_* login above. The register is fetched
# whole (~18,000 rows, 50 a page, ~25 s), so one fetch is kept this long.
E2C_SHIPMENT_CACHE_SECONDS = int(os.getenv("E2C_SHIPMENT_CACHE_SECONDS", "1800"))
