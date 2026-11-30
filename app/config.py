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

    @classmethod
    def from_env(cls):
        return cls(
            db_path=Path(os.getenv("DB_PATH", ROOT / "data" / "requests.sqlite3")),
            admin_key=os.getenv("ADMIN_KEY") or DEFAULT_ADMIN_KEY,
            rate_limit=int(os.getenv("RATE_LIMIT", "30")),
            trust_proxy=os.getenv("TRUST_PROXY", "") == "1",
            embed_origins=split_list(os.getenv("EMBED_ORIGINS", "")),
        )
