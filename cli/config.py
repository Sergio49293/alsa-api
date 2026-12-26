"""Central configuration for paths, browser settings, traffic logging, and providers.

Values come from environment variables or a local .env file."""
import os
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _parse_bool(valor, defecto):
    if valor is None:
        return defecto
    return str(valor).strip().lower() in ("1", "true", "si", "sí", "yes", "on")


@dataclass
class Config:
    data_dir: Path = RAIZ / "data"
    browser_profile: Path = Path(os.path.expanduser("~/.alsa_comprar_profile"))
    stations: Path = RAIZ / "stations.json"
    headless: bool = True
    traffic: Path | None = None
    traffic_bodies: bool = False
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str | None = None
    llm_model: str = "openai/gpt-4o-mini"
    alsa_login_identifier: str | None = field(default=None, repr=False)
    alsa_login_password: str | None = field(default=None, repr=False)
    telegram_token: str | None = field(default=None, repr=False)
    telegram_chat: str | None = None

    # Files stored under data_dir.
    @property
    def personal_data_path(self):
        """Use data/personal-data.json, with a fallback to the legacy root-level datos.json."""
        for p in (self.data_dir / "personal-data.json", RAIZ / "datos.json"):
            if p.exists():
                return p
        return self.data_dir / "personal-data.json"

    @property
    def purchases_path(self):
        return self.data_dir / "compras.json"

    @property
    def tickets_path(self):
        return self.data_dir / "billetes.json"

    @property
    def session_path(self):
        return self.data_dir / "sesion.json"

    @property
    def monitor_log_path(self):
        return self.data_dir / "monitor_availability.log"

    @classmethod
    def from_environment(cls, env=None):
        e = os.environ if env is None else env
        c = cls()
        if e.get("ALSA_DATA_DIR"):
            c.data_dir = Path(e["ALSA_DATA_DIR"])
        if e.get("ALSA_BROWSER_PROFILE"):
            c.browser_profile = Path(os.path.expanduser(e["ALSA_BROWSER_PROFILE"]))
        if e.get("ALSA_STATIONS"):
            c.stations = Path(e["ALSA_STATIONS"])
        c.headless = _parse_bool(e.get("ALSA_HEADLESS"), True)
        t = e.get("ALSA_TRAFFIC")
        if t and t.strip().lower() not in ("0", "false", "no", "off", ""):
            c.traffic = c.data_dir / "traffic.jsonl" if _parse_bool(t, False) else Path(t)
        c.traffic_bodies = _parse_bool(e.get("ALSA_TRAFFIC_BODIES"), False)
        c.llm_base_url = e.get("LLM_BASE_URL") or c.llm_base_url
        c.llm_api_key = e.get("LLM_API_KEY") or e.get("OPENROUTER_API_KEY")
        c.llm_model = e.get("LLM_MODEL") or e.get("OPENROUTER_MODEL") or c.llm_model
        c.alsa_login_identifier = (e.get("ALSA_LOGIN_IDENTIFIER") or
                                   e.get("ALSA_LOGIN_USER"))
        c.alsa_login_password = e.get("ALSA_LOGIN_PASSWORD")
        c.telegram_token = e.get("TELEGRAM_BOT_TOKEN")
        c.telegram_chat = e.get("TELEGRAM_CHAT_ID")
        return c
