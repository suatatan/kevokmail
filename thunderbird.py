"""Thunderbird profillerinden hesap ayarlarını okur (sadece okuma; Thunderbird'e dokunmaz).

prefs.js içindeki mail.account.* / mail.server.* / mail.identity.* ayarlarından
hesapları çıkarır ve bu uygulama için bir yapılandırma önerisi üretir.
Şifreler Thunderbird'de şifreli saklandığı (logins.json + key4.db) için aktarılmaz.
"""
from __future__ import annotations

import configparser
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

MS365_HOSTS = ("office365.com", "outlook.office.com", "outlook.com", "hotmail.com",
               "live.com", "microsoft.com", "partner.outlook.cn")
OAUTH2 = 10  # Thunderbird authMethod değeri
SKIP_TYPES = {"none", "rss", "nntp", "movemail", "im"}

_PREF_RE = re.compile(r'user_pref\(\s*"([^"]+)"\s*,\s*(.+?)\s*\);\s*$', re.M)


def thunderbird_roots() -> list[Path]:
    home = Path.home()
    roots = []
    if os.environ.get("THUNDERBIRD_HOME"):
        roots.append(Path(os.environ["THUNDERBIRD_HOME"]))
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA")
        if appdata:
            roots.append(Path(appdata) / "Thunderbird")
        # Microsoft Store sürümü
        local = os.environ.get("LOCALAPPDATA")
        if local:
            roots += list(Path(local, "Packages").glob("*Thunderbird*/LocalCache/Roaming/Thunderbird"))
    elif sys.platform == "darwin":
        roots.append(home / "Library" / "Thunderbird")
    else:
        roots += [home / ".thunderbird",
                  home / "snap" / "thunderbird" / "common" / ".thunderbird",
                  home / ".var" / "app" / "org.mozilla.Thunderbird" / ".thunderbird",
                  home / ".var" / "app" / "net.thunderbird.Thunderbird" / ".thunderbird"]
    return [r for r in roots if r.is_dir()]


def find_profiles() -> list[dict]:
    """[{name, path, default}]"""
    found, seen = [], set()
    for root in thunderbird_roots():
        ini = root / "profiles.ini"
        if ini.exists():
            cp = configparser.ConfigParser(interpolation=None)
            try:
                cp.read(ini, encoding="utf-8")
            except configparser.Error:
                cp = None
            for sec in (cp.sections() if cp else []):
                if not sec.startswith("Profile") or "Path" not in cp[sec]:
                    continue
                p = cp[sec]["Path"]
                path = (root / p) if cp[sec].get("IsRelative", "1") == "1" else Path(p)
                _add(found, seen, path, cp[sec].get("Name", path.name), cp[sec].get("Default") == "1")
        # profiles.ini yoksa / eksikse klasörleri tara
        for prefs in list(root.glob("*/prefs.js")) + list(root.glob("Profiles/*/prefs.js")):
            _add(found, seen, prefs.parent, prefs.parent.name, False)
    found.sort(key=lambda p: (not p["default"], p["name"].lower()))
    return found


def _add(found, seen, path: Path, name: str, default: bool):
    try:
        key = str(path.resolve())
    except OSError:
        return
    if key in seen or not (path / "prefs.js").exists():
        return
    seen.add(key)
    found.append({"name": name, "path": str(path), "default": default})


def _parse_value(raw: str):
    raw = raw.strip()
    if raw in ("true", "false"):
        return raw == "true"
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw.strip('"')
    try:
        return int(raw)
    except ValueError:
        return raw


def read_prefs(profile_path: str | Path) -> dict:
    text = Path(profile_path, "prefs.js").read_text("utf-8", errors="replace")
    return {k: _parse_value(v) for k, v in _PREF_RE.findall(text)}


def _group(prefs: dict, prefix: str) -> dict[str, dict]:
    """'mail.server.server2.hostname' -> {'server2': {'hostname': ...}}"""
    out: dict[str, dict] = {}
    for k, v in prefs.items():
        if k.startswith(prefix):
            rest = k[len(prefix):]
            key, _, attr = rest.partition(".")
            if attr:
                out.setdefault(key, {})[attr] = v
    return out


def _is_ms365(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in MS365_HOSTS)


def _find_attr(d: dict, *needles: str):
    for k, v in d.items():
        kl = k.lower()
        if any(n in kl for n in needles) and isinstance(v, str) and v:
            return v
    return ""


def list_accounts(profile_path: str | Path) -> list[dict]:
    prefs = read_prefs(profile_path)
    accounts = _group(prefs, "mail.account.")
    servers = _group(prefs, "mail.server.")
    identities = _group(prefs, "mail.identity.")
    order = [a.strip() for a in str(prefs.get("mail.accountmanager.accounts", "")).split(",") if a.strip()]
    order += [a for a in accounts if a not in order]

    result = []
    for acc_key in order:
        acc = accounts.get(acc_key, {})
        srv = servers.get(acc.get("server", ""), {})
        stype = str(srv.get("type", "")).lower()
        if not srv or stype in SKIP_TYPES:
            continue
        ident_keys = [i.strip() for i in str(acc.get("identities", "")).split(",") if i.strip()]
        ident = identities.get(ident_keys[0], {}) if ident_keys else {}

        email = ident.get("useremail") or (srv.get("userName") if "@" in str(srv.get("userName", "")) else "")
        username = str(srv.get("userName", "") or "")
        ews_url = srv.get("ews_url") or _find_attr(srv, "ews_url", "ewsurl")
        if not ews_url:
            v = _find_attr(srv, "url")
            ews_url = v if "/ews/" in v.lower() else ""
        host = urlparse(ews_url).hostname if ews_url else str(srv.get("hostname", "") or "")
        oauth = srv.get("authMethod") == OAUTH2
        app_id = _find_attr(srv, "application_id", "applicationid", "client_id", "clientid", "app_id")
        tenant = _find_attr(srv, "tenant")

        is_ews = stype in ("ews", "owl", "exquilla") or bool(ews_url)
        ms365 = _is_ms365(host)

        if ms365:
            backend = "graph"
            note = ("Microsoft 365 hesabı. Graph ile bağlanmak için Entra uygulama kimliği (Client ID) "
                    "gerekir" + (" — Thunderbird'deki kimlik bulundu, Graph izinleri yoksa kendi "
                                 "uygulamanızı kaydedin." if app_id else "; README'deki adımlara bakın."))
        elif is_ews:
            backend = "ews"
            note = "Şirket içi Exchange (EWS). Şifrenizi girip kaydetmeniz yeterli."
        else:
            backend = "ews"
            note = (f"Thunderbird bu hesaba {stype.upper() or 'IMAP'} ile bağlanıyor. Sunucu bir Exchange "
                    "ise EWS genellikle aynı adreste çalışır; çalışmazsa Autodiscover'ı deneyin.")

        suggestion: dict = {"mail_backend": backend}
        if backend == "graph":
            domain = email.rpartition("@")[2].lower()
            consumer = domain in ("outlook.com", "hotmail.com", "live.com", "msn.com")
            suggestion["graph"] = {"client_id": app_id,
                                   "tenant": tenant or ("common" if consumer or not domain else domain)}
        else:
            # EWS için tam URL'den sunucu adını al; kullanıcı adı e-postayla aynıysa boş bırak
            suggestion["ews"] = {
                "email": email,
                "username": "" if username == email else username,
                "server": host,
                "autodiscover": not host,
            }

        result.append({
            "id": acc_key,
            "name": srv.get("name") or email or host,
            "email": email,
            "full_name": ident.get("fullName", ""),
            "type": stype or "?",
            "host": host,
            "ews_url": ews_url,
            "oauth": oauth,
            "suggestion": suggestion,
            "note": note,
            "exchange_likely": ms365 or is_ews,
        })
    # Exchange olanlar önce
    result.sort(key=lambda a: not a["exchange_likely"])
    return result


def scan(profile_path: str | None = None) -> dict:
    profiles = [{"name": Path(profile_path).name, "path": profile_path, "default": True}] \
        if profile_path else find_profiles()
    out = []
    for p in profiles:
        try:
            accs = list_accounts(p["path"])
            out.append({**p, "accounts": accs})
        except OSError as ex:
            out.append({**p, "accounts": [], "error": str(ex)})
    return {"profiles": out, "searched": [str(r) for r in thunderbird_roots()]}
