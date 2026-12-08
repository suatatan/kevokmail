"""Ayarların yüklenmesi/kaydedilmesi. Her şey yerelde data/config.json içinde tutulur."""
import copy
import json
import os
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("MAIL_DATA_DIR", APP_DIR / "data"))
CONFIG_PATH = DATA_DIR / "config.json"
MASK = "••••••••"

DEFAULTS = {
    # demo | graph | ews
    "mail_backend": "demo",
    "graph": {"client_id": "", "tenant": "common"},
    "ews": {
        "server": "",          # örn. mail.sirket.com  (autodiscover kapalıyken)
        "email": "",
        "username": "",        # örn. SIRKET\\ahmet veya ahmet@sirket.com
        "password": "",
        "autodiscover": False,
        "verify_ssl": True,
    },
    # claude | ollama
    "ai_provider": "claude",
    "claude": {"api_key": "", "model": "claude-sonnet-5-5"},
    "ollama": {"url": "http://localhost:11434", "model": "llama3.1"},
    # OpenAI veya OpenAI uyumlu bir sunucu (LM Studio, vLLM, Azure proxy…)
    "openai": {"api_key": "", "model": "gpt-6-luna", "base_url": "https://api.openai.com/v1"},
    "ai_language": "Türkçe",
    # Görünüm tercihleri
    "ui": {"clean_subjects": True},
    # Sol menüde gizlenen klasörler: {arka_uç: [klasör_id, ...]}
    "hidden_folders": {},
    # Vektör dizini (akıllı arama + RAG)
    "index": {
        "embed_provider": "ollama",            # ollama | openai
        "ollama_model": "bge-m3",              # çok dilli, Türkçe için iyi
        "openai_model": "text-embedding-3-small",
        "max_per_folder": 500,                 # klasör başına en yeni N mail
        "auto_update": True,                   # dizin varsa açılışta yeni mailleri ekle
    },
}

# Arayüze maskeli gönderilecek alanlar (bölüm, anahtar)
SECRETS = [("ews", "password"), ("claude", "api_key"), ("openai", "api_key")]

_lock = threading.Lock()


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    with _lock:
        if CONFIG_PATH.exists():
            try:
                return _merge(DEFAULTS, json.loads(CONFIG_PATH.read_text("utf-8")))
            except (json.JSONDecodeError, OSError):
                pass
        cfg = copy.deepcopy(DEFAULTS)
        # Ortam değişkeni varsa API anahtarını oradan al
        cfg["claude"]["api_key"] = os.environ.get("ANTHROPIC_API_KEY", "")
        cfg["openai"]["api_key"] = os.environ.get("OPENAI_API_KEY", "")
        return cfg


def save(cfg: dict) -> None:
    with _lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, CONFIG_PATH)
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except OSError:
            pass


def public_view(cfg: dict) -> dict:
    """Gizli alanları maskelenmiş kopya."""
    view = copy.deepcopy(cfg)
    for section, key in SECRETS:
        if view.get(section, {}).get(key):
            view[section][key] = MASK
    return view


def apply_update(current: dict, incoming: dict) -> dict:
    """Arayüzden gelen ayarları uygular; maskeli (değişmemiş) gizli alanları korur."""
    incoming = copy.deepcopy(incoming or {})
    for section, key in SECRETS:
        if incoming.get(section, {}).get(key) == MASK:
            incoming[section][key] = current.get(section, {}).get(key, "")
    allowed = {k: v for k, v in incoming.items() if k in DEFAULTS}
    return _merge(current, allowed)
