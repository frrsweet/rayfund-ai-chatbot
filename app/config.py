import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ADMIN_KEY = "dev"


def split_list(value):
    return tuple(item.strip() for item in value.split(",") if item.strip())


@dataclass
class Settings:
    root: Path = ROOT
    db_path: Path = ROOT / "data" / "requests.sqlite3"
    admin_key: str = DEFAULT_ADMIN_KEY
    rate_limit: int = 30
    trust_proxy: bool = False
    embed_origins: tuple = field(default_factory=tuple)
    global_rate_limit: int = 600
    captcha_threshold: int = 12
    captcha_window: int = 120
    captcha_cooldown: int = 600
    recaptcha_site_key: str = ""
    recaptcha_secret_key: str = ""

    @classmethod
    def from_env(cls):
        return cls(
            db_path=Path(os.getenv("DB_PATH", ROOT / "data" / "requests.sqlite3")),
            admin_key=os.getenv("ADMIN_KEY") or DEFAULT_ADMIN_KEY,
            rate_limit=int(os.getenv("RATE_LIMIT", "30")),
            trust_proxy=os.getenv("TRUST_PROXY", "") == "1",
            embed_origins=split_list(os.getenv("EMBED_ORIGINS", "")),
            global_rate_limit=int(os.getenv("GLOBAL_RATE_LIMIT", "600")),
            captcha_threshold=int(os.getenv("CAPTCHA_THRESHOLD", "12")),
            captcha_window=int(os.getenv("CAPTCHA_WINDOW", "120")),
            captcha_cooldown=int(os.getenv("CAPTCHA_COOLDOWN", "600")),
            recaptcha_site_key=os.getenv("RECAPTCHA_SITE_KEY", ""),
            recaptcha_secret_key=os.getenv("RECAPTCHA_SECRET_KEY", ""),
        )
