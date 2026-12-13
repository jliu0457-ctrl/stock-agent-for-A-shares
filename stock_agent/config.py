"""Small .env reader; never expose secret values through public configuration."""
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent.parent
LOCAL_DIR = ROOT / "local"
DEFAULTS = {
    "DEEPSEEK_API_KEY": "",
    "DEEPSEEK_BASE_URL": "https://api.deepseek.com",
    "DEEPSEEK_MODEL": "deepseek-flash",
    "HITHINK_API_KEY": "",
    "HITHINK_BASE_URL": "https://fuyao.aicubes.cn",
    "MARKET_PROVIDER": "demo",
    "PORT": "8765",
}


def load_settings(path=None):
    values = dict(DEFAULTS)
    env_file = Path(path) if path else LOCAL_DIR / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if key in values:
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                values[key] = value
    for key in values:
        if key in os.environ:
            values[key] = os.environ[key].strip()
    return values
