"""Configuration loaded from environment / repo-root .env (no extra deps)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv():
    path = ROOT / ".env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _abs_path(value, default_relative):
    path = Path(value or default_relative)
    if not path.is_absolute():
        path = ROOT / path
    return path


_load_dotenv()


class Settings:
    def __init__(self):
        self.root = ROOT
        self.host = os.getenv("APP_HOST", "127.0.0.1")
        self.port = int(os.getenv("APP_PORT", "8000"))
        db_url = os.getenv("DATABASE_URL", "sqlite:///./data/platform.db")
        if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:////"):
            rel = db_url[len("sqlite:///"):]
            db_path = _abs_path(rel, "data/platform.db")
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self.database_url = "sqlite:///" + db_path.as_posix()
        else:
            self.database_url = db_url
        self.jwt_secret = os.getenv("JWT_SECRET", "dev-secret-change-me")
        self.jwt_algorithm = "HS256"
        self.jwt_expires_minutes = int(os.getenv("JWT_EXPIRES_MINUTES", "720"))
        self.admin_email = os.getenv("ADMIN_EMAIL", "admin@koi.com").strip().lower()
        self.admin_password = os.getenv("ADMIN_PASSWORD", "admin123")
        self.s3_endpoint = os.getenv("S3_ENDPOINT", "http://127.0.0.1:9000")
        self.s3_public_endpoint = os.getenv(
            "S3_PUBLIC_ENDPOINT", self.s3_endpoint
        )
        self.s3_key = os.getenv("S3_KEY", "minioadmin")
        self.s3_secret = os.getenv("S3_SECRET", "minioadmin")
        self.s3_region = os.getenv("S3_REGION", "us-east-1")
        self.source_bucket = os.getenv("SOURCE_BUCKET", "source-videos")
        self.annotation_bucket = os.getenv("ANNOTATION_BUCKET", "annotations")
        self.qa_bucket = os.getenv("QA_BUCKET", "qa-reviewed")
        self.presign_expires = int(os.getenv("PRESIGN_EXPIRES", "900"))
        # Fernet key (urlsafe base64 32 bytes) for encrypting storage secrets at
        # rest.  The fallback matches .env.example so a fresh local checkout
        # works; production must set a unique FERNET_KEY.
        self.fernet_key = os.getenv(
            "FERNET_KEY", "ZcrrYB4rtT125dKf3Z-Sbpu-W0wFBmcSrvg6LhLUE5k="
        )
        self.launch_token_expires_seconds = int(
            os.getenv("LAUNCH_TOKEN_EXPIRES_SECONDS", "300")
        )
        self.auto_scan_interval_seconds = int(
            os.getenv("AUTO_SCAN_INTERVAL_SECONDS", "300")
        )
        self.upload_part_max_bytes = int(
            os.getenv("UPLOAD_PART_MAX_BYTES", str(8 * 1024 * 1024))
        )


settings = Settings()
