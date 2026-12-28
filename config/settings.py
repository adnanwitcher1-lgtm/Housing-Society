"""
Azan Villas ERP - Django settings (Day 1)
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

def _load_env_file(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(BASE_DIR / ".env")

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
_DEV_SECRET = "dev-only-secret-key-change-before-deploy-estatepulse"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", _DEV_SECRET)
if not DEBUG and SECRET_KEY == _DEV_SECRET:
    raise RuntimeError("Set DJANGO_SECRET_KEY in .env when DJANGO_DEBUG=0")
ALLOWED_HOSTS = ["*"] if DEBUG else [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Azan Villas apps
    "accounts",
    "society",
    "sales",
    "operations",
    "crm",
    "portal",
    "reports",
    "notifications",
    "finance",
    "staff",
    "documents",
    "audit",
    "backup",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "society.middleware.CurrentSocietyMiddleware",
    "audit.middleware.AuditMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "society.context_processors.current_society",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# SQLite for the 4-day build. Switch to PostgreSQL before deployment.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Karachi"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
import sys
# Hashed file names (long browser caching) only in production; plain storage for dev and for `manage.py test`.
_hashed_static = not DEBUG and "test" not in sys.argv
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage" if _hashed_static
                    else "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
STATICFILES_DIRS = [BASE_DIR / "static"] if (BASE_DIR / "static").exists() else []
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Flat late fee (PKR) added to every overdue installment. Confirm the real rule with the client.
LATE_FEE_FLAT = 5000

# Public address of the site, used inside receipt QR codes (set it after deployment, e.g. https://yourdomain.com).
# Leave empty in development: the QR then points to whatever address you opened the site on.
SITE_URL = os.environ.get("SITE_URL", "")

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "society:dashboard"  # residents are forwarded to the portal from there
LOGOUT_REDIRECT_URL = "accounts:login"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# ---- Notifications (Phase 2) ----
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1") == "1"
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Malik Lal Din Azafi Abadi <noreply@localhost>")

# Days relative to the due date: negative = before, 0 = due day, positive = days overdue.
REMINDER_OFFSETS = (-3, 0, 1, 7, 15, 30)
# ---- AI lead scoring (Phase 3a) ----
LEAD_HOT_SCORE = 65
LEAD_WARM_SCORE = 35
# ---- Possession (Phase 4a) ----
POSSESSION_CHARGE_PER_MARLA = 5000   # placeholder: confirm the real rule with the client (0 = no charges)
# ---- Maintenance billing (Phase 4b) ----
MAINTENANCE_RATE_PER_MARLA = {"residential": 500, "commercial": 1000}   # placeholders: confirm with the client
MAINTENANCE_DUE_DAY = 10
# ---- Automatic ledger posting (Phase 5b) ----
FINANCE_BOOKING_MONEY_ACCOUNT = "1001"   # booking amounts do not record a method, so they go to Cash in Hand
FINANCE_EXPENSE_MONEY_ACCOUNT = "1001"   # maintenance expenses are paid from Cash in Hand
# ---- Staff & HR (Phase 6a) ----
STAFF_WEEKLY_OFF = (6,)   # 0 = Monday ... 6 = Sunday
LEAVE_ALLOWANCE = {"annual": 14, "sick": 10, "casual": 10}   # days per year; "unpaid" has no limit. Placeholders: confirm with the client
# ---- Documents (Phase 7a) ----
NOC_VALIDITY_DAYS = 30
NOC_PURPOSES = ["Transfer of the plot", "Construction on the plot", "Electricity / gas / water connection",
                "Bank financing", "Sale of the plot"]
DOCUMENT_WORDING_REVIEWED = False   # set to True only after the society's lawyer has approved the wording below
AGREEMENT_CLAUSES = [
    "The Buyer shall pay the booking amount, the down payment and the installments in the amounts and on the dates shown in the payment schedule.",
    "An installment paid after its due date attracts a late payment charge of PKR {late_fee}.",
    "Possession of the plot is handed over only after the full price has been paid, the plot has been inspected and the Society has approved the handover. Possession charges apply as notified by the Society.",
    "A transfer of the plot to another person is allowed only with the approval of the Society, after all dues are cleared, and on payment of the transfer fee ({transfer_fee_percent}% of the net price).",
    "Maintenance charges apply to plots in possession as notified by the Society from time to time.",
    "The Buyer shall follow the rules and regulations of the Society as amended from time to time.",
    "Cancellation of the booking, and any refund, are governed by the Society's policy at the time of cancellation.",
]
# ---- Secure files (Phase 7b) ----
UPLOAD_MAX_MB = 5                 # customer CNIC scans and photographs
SOCIETY_DOCUMENT_MAX_MB = 10      # society legal documents
DOCUMENT_EXPIRY_WARNING_DAYS = 60
# ---- Audit log (Phase 8a) ----
AUDIT_TRUST_PROXY = os.environ.get("AUDIT_TRUST_PROXY", "0") == "1"   # True only behind your own reverse proxy that sets X-Forwarded-For
AUDIT_MODELS = [
    "accounts.User", "society.Plot", "sales.Customer", "sales.Booking", "sales.Payment",
    "operations.PropertyTransfer", "operations.PossessionRequest", "operations.MaintenanceBill",
    "finance.Account", "finance.JournalEntry", "finance.MonthClosing", "accounts.RolePermission",
    "staff.Employee", "staff.Payslip", "staff.EmployeeRecord",
    "documents.IssuedDocument", "documents.SocietyDocument",
    "crm.Lead", "operations.Complaint", "staff.Department", "staff.Designation",
    "society.Society", "society.Phase", "society.Block",
]
# ---- Backup and scheduled jobs (Phase 8b) ----
BACKUP_DIR = BASE_DIR / "backups"
BACKUP_KEEP = 14
# ---- Channels, CRM reminders and AI knowledge (before deployment) ----
NOTIFY_WHATSAPP = os.environ.get("NOTIFY_WHATSAPP", "1") == "1"
NOTIFY_SMS = os.environ.get("NOTIFY_SMS", "0") == "1"
NOTIFY_EMAIL = os.environ.get("NOTIFY_EMAIL", "1") == "1"
FOLLOWUP_REMINDER_MINUTES = 60     # remind the owner this long before a follow-up is due
FOLLOWUP_ESCALATE_HOURS = 24       # tell the sales managers when a follow-up is this late
VISIT_REMINDER_HOURS = 2           # remind the lead this long before a site visit
AI_KNOWLEDGE = """Booking procedure: (1) choose a plot, (2) visit the office with your original CNIC, (3) pay the booking amount and the down payment, (4) sign the booking form, (5) receive the allotment letter, (6) pay the installments on their due dates.
Payment plans: monthly, quarterly, half-yearly or custom installments. The exact plan is agreed when the plot is booked.
A late payment charge applies when an installment is paid after its due date.
Possession is given after the full price is paid, the plot is inspected and the society approves the handover.
A plot can be transferred to another person with the society's approval and a transfer fee."""

# ---- Production hardening (active only when DJANGO_DEBUG=0) ----
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # Turn on only after HTTPS (domain + certificate) is set up; with IP-only HTTP keep it 0.
    _https = os.environ.get("DJANGO_HTTPS", "0") == "1"
    SECURE_SSL_REDIRECT = _https
    SESSION_COOKIE_SECURE = _https
    CSRF_COOKIE_SECURE = _https
    SECURE_HSTS_SECONDS = 31536000 if _https else 0
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {"console": {"class": "logging.StreamHandler"}},
        "root": {"handlers": ["console"], "level": "WARNING"},
    }
