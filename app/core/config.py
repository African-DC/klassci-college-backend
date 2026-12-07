"""Configuration globale — lue depuis les variables d'environnement / .env."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Application
    APP_ENV: str = "development"
    APP_NAME: str = "KLASSCI Collège API"
    DEBUG: bool = False
    SPOTLIGHT_TIMING_ENABLED: bool = False  # honored only in APP_ENV=test
    # Supported topology for the API launcher: one container, one or two workers.
    API_WORKERS: int = Field(default=1, ge=1, le=2)

    @property
    def public_upload_slots_per_worker(self) -> int:
        """Partition the four public upload slots without increasing their total."""
        return 4 // self.API_WORKERS

    # Database (template — remplacé par tenant dans database.py)
    DATABASE_URL: str  # ex: mysql+aiomysql://user:pass@host:3306/{tenant}
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    # Privileged arbitrary SQL is disabled unless explicitly enabled for maintenance.
    RAW_SQL_EXECUTION_ENABLED: bool = False
    # Delai laisse a `alembic upgrade` par base. Un depassement ne suspend
    # rien : il TUE la migration en cours et laisse la base a moitie migree.
    # Genereux a dessein — attendre coute moins cher que reparer a la main.
    ALEMBIC_TIMEOUT_SECONDS: int = 900

    # Redis
    REDIS_URL: str  # ex: redis://localhost:6379/0

    # JWT
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    # 60 min : réduit la fréquence des refresh (donc les courses de rotation du
    # refresh token qui déconnectaient les utilisateurs actifs). La durée réelle
    # de session reste bornée par la fenêtre d'inactivité (cookie FE, 30 min).
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]

    # Tenant
    LOCAL_TENANT_ID: str = "local"  # tenant utilisé en dev local

    # Uploads : racine des fichiers servis sous /uploads (photos, signatures,
    # logos, documents). Doit pointer sur un volume persistant : un chemin
    # temporaire est vidé à chaque recréation du conteneur, donc les photos
    # d'élèves et le tampon de l'établissement disparaissent au redéploiement.
    UPLOAD_ROOT: str = "/app/uploads"

    # Sas de dépôt : racine des fichiers reçus d'un téléphone et pas encore
    # confirmés par un opérateur. Elle est DISTINCTE d'`UPLOAD_ROOT`, et ce
    # n'est pas un rangement : `UPLOAD_ROOT` est montée en entier sous
    # `/uploads` par un `StaticFiles` sans authentification ni cloisonnement de
    # tenant. Y déposer la photo d'un mineur en attente de validation la
    # rendrait publique à qui devine huit caractères hexadécimaux.
    #
    # Elle n'a pas besoin de survivre à un redéploiement : une session de dépôt
    # dure dix minutes. Elle doit en revanche être le MÊME dossier pour le
    # backend et pour le worker, sinon le balayeur des fichiers orphelins
    # regarde un dossier vide pendant qu'ils s'accumulent ailleurs.
    HANDOFF_ROOT: str = "/app/handoff"

    # Public login URL template — utilisé pour générer le lien envoyé dans
    # l'email de bienvenue tenant et l'URL affichée côté super-admin.
    # {slug} est remplacé par le slug du tenant.
    # Default = pattern single-domain (B-Lean) : ?c=<slug> en query param.
    # Flip vers subdomain plus tard sans changer de code :
    #   PUBLIC_LOGIN_URL_TEMPLATE="https://{slug}.college.klassci.com/login"
    PUBLIC_LOGIN_URL_TEMPLATE: str = "https://college.klassci.com/login?c={slug}"

    # Base URL publique du frontend — sert à construire l'URL de vérification
    # encodée dans le QR code des documents officiels :
    #   {PUBLIC_BASE_URL}/verifier/{tenant}/{token}
    #
    # AUCUNE valeur par défaut, et surtout pas un domaine d'établissement.
    # Elle en portait un : toute installation qui oubliait de la renseigner
    # imprimait donc des QR pointant vers l'école d'à côté — et un certificat
    # authentique s'y vérifiait en « document inconnu », ce qui le fait passer
    # pour un faux. Vide, le code refuse de fabriquer un lien plutôt que d'en
    # fabriquer un qui désigne quelqu'un d'autre.
    PUBLIC_BASE_URL: str = ""

    # Sceau numérique institutionnel KLASSCI. La clé privée est une graine
    # Ed25519 brute de 32 octets encodée en base64url. Elle est indépendante
    # de SECRET_KEY afin que la rotation JWT n'invalide jamais les documents.
    DOCUMENT_SEAL_ACTIVE_KEY_ID: str = "klassci-college-2026-01"
    DOCUMENT_SEAL_PRIVATE_KEY_B64: str = ""
    # JSON {"key-id": "base64url-public-key"}. Conserver les anciennes clés
    # publiques ici après chaque rotation pour valider les sceaux historiques.
    DOCUMENT_SEAL_PUBLIC_KEYS_JSON: str = "{}"
    # À renseigner avec l'ancienne SECRET_KEY avant toute rotation JWT afin de
    # conserver la vérification des documents KCEV1 déjà distribués.
    DOCUMENT_SEAL_LEGACY_SECRET_KEY: str = ""
    DOCUMENT_SEAL_DEFAULT_VALIDITY_DAYS: int = 365

    # Host allowlist — protection CSRF / host header injection
    # Pattern regex matchant les hôtes acceptés en production multi-tenant.
    # Default couvre <tenant>.college.klassci.com (sous-domaines KLASSCI College).
    # Localhost et IPs numériques sont toujours acceptés (dev) en plus du regex.
    ALLOWED_HOST_PATTERN: str = r"^[a-z0-9][a-z0-9\-]{0,61}\.college\.klassci\.com$"
    # Optionnel : liste explicite supplémentaire (CSV via env var)
    EXTRA_ALLOWED_HOSTS: list[str] = []

    # Puppeteer microservice (génération bulletins PDF)
    PUPPETEER_URL: str = "http://localhost:3001"

    # SMTP (email notifications)
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = ""
    SMTP_FROM_NAME: str = "KLASSCI College"

    # Twilio (SMS notifications)
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_PHONE_NUMBER: str = ""

    # MailPulse (notifications email + WhatsApp) — fallback quand les settings
    # tenant sont vides. La clé API réelle vit dans school_settings par tenant.
    MAILPULSE_BASE_URL: str = "https://mailpulse-two.vercel.app"
    MAILPULSE_CONTACTS_ENDPOINT: str = "/api/v1/contacts"
    MAILPULSE_MESSAGES_ENDPOINT: str = "/api/v1/messages"
    MAILPULSE_TIMEOUT: int = 20
    MAILPULSE_SENDER_NAME: str = "KLASSCI"
    MAILPULSE_DEFAULT_LANGUAGE: str = "fr"

    # DigitalOcean Spaces (stockage bulletins PDF)
    DO_SPACES_KEY: str | None = None
    DO_SPACES_SECRET: str | None = None
    DO_SPACES_REGION: str = "nyc3"
    DO_SPACES_ENDPOINT: str = "https://nyc3.digitaloceanspaces.com"
    DO_SPACES_BUCKET: str = "klassci-bulletins"

    # Sentry (observabilité — no-op si SENTRY_DSN vide)
    APP_VERSION: str = "0.1.0-alpha"
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1
    SENTRY_ENVIRONMENT: str = ""  # défaut: APP_ENV

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )


settings = Settings()
