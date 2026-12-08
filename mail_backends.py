"""Posta arka uçları: Microsoft Graph (Exchange Online), EWS (Exchange Server) ve Demo.

Hepsi aynı arayüzü sunar; mesajlar sözlük olarak döner:
  özet:  {id, subject, from_name, from_email, date, is_read, preview, has_attachments}
  tam:   özet + {to, cc, body, body_type ('html'|'text'), attachments: [ad]}
"""
from __future__ import annotations

import re
import threading
import uuid
from datetime import datetime, timedelta, timezone

from config import DATA_DIR


class NotAuthenticated(Exception):
    pass


class BackendError(Exception):
    pass


def _addr_list(text: str) -> list[str]:
    parts = (text or "").replace(";", ",").split(",")
    return [p.strip() for p in parts if p.strip()]


# --------------------------------------------------------------------------- #
# Microsoft Graph (Microsoft 365 / Exchange Online)
# --------------------------------------------------------------------------- #
class GraphBackend:
    """Cihaz kodu (device code) akışıyla oturum açar; token yerelde önbelleğe alınır."""

    name = "graph"
    BASE = "https://graph.microsoft.com/v1.0"
    SCOPES = ["Mail.ReadWrite", "Mail.Send", "User.Read"]
    CACHE_PATH = DATA_DIR / "graph_token_cache.bin"

    def __init__(self, cfg: dict):
        import msal
        import requests

        g = cfg.get("graph", {})
        if not g.get("client_id"):
            raise BackendError("Ayarlar'da Graph 'Client ID' (uygulama kimliği) girilmeli.")
        self._requests = requests
        self._session = requests.Session()
        self.cache = msal.SerializableTokenCache()
        if self.CACHE_PATH.exists():
            self.cache.deserialize(self.CACHE_PATH.read_text("utf-8"))
        try:
            self.app = msal.PublicClientApplication(
                g["client_id"],
                authority=f"https://login.microsoftonline.com/{g.get('tenant') or 'common'}",
                token_cache=self.cache,
            )
        except Exception as ex:  # noqa: BLE001  (ağ hatası, geçersiz tenant vb.)
            raise BackendError(f"Microsoft oturum hizmetine ulaşılamadı: {ex}") from ex
        self.flow_state: dict = {"status": "idle"}
        self._lock = threading.Lock()

    # ---- oturum ----
    def _save_cache(self):
        if self.cache.has_state_changed:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            self.CACHE_PATH.write_text(self.cache.serialize(), "utf-8")
            try:
                self.CACHE_PATH.chmod(0o600)
            except OSError:
                pass

    def _token(self) -> str:
        with self._lock:
            accounts = self.app.get_accounts()
            if accounts:
                res = self.app.acquire_token_silent(self.SCOPES, account=accounts[0])
                if res and "access_token" in res:
                    self._save_cache()
                    return res["access_token"]
        raise NotAuthenticated("Microsoft 365 oturumu açık değil.")

    def auth_status(self) -> dict:
        try:
            self._token()
            return {"authenticated": True, "user": self.app.get_accounts()[0].get("username")}
        except NotAuthenticated:
            return {"authenticated": False, "flow": self.flow_state}

    def start_login(self) -> dict:
        flow = self.app.initiate_device_flow(scopes=self.SCOPES)
        if "user_code" not in flow:
            raise BackendError(flow.get("error_description") or "Cihaz kodu alınamadı.")
        self.flow_state = {
            "status": "pending",
            "user_code": flow["user_code"],
            "verification_uri": flow.get("verification_uri", "https://microsoft.com/devicelogin"),
            "message": flow.get("message", ""),
        }
        threading.Thread(target=self._finish_login, args=(flow,), daemon=True).start()
        return self.flow_state

    def _finish_login(self, flow):
        res = self.app.acquire_token_by_device_flow(flow)  # kullanıcı giriş yapana dek bekler
        if "access_token" in res:
            self._save_cache()
            self.flow_state = {"status": "done"}
        else:
            self.flow_state = {"status": "error", "error": res.get("error_description", "Giriş başarısız.")}

    def logout(self):
        for acc in self.app.get_accounts():
            self.app.remove_account(acc)
        self.CACHE_PATH.unlink(missing_ok=True)
        self.flow_state = {"status": "idle"}

    # ---- HTTP ----
    def _req(self, method: str, path: str, **kw):
        headers = kw.pop("headers", {})
        headers["Authorization"] = f"Bearer {self._token()}"
        r = self._session.request(method, self.BASE + path, headers=headers, timeout=60, **kw)
        if r.status_code == 401:
            raise NotAuthenticated("Oturum süresi doldu, yeniden giriş yapın.")
        if r.status_code >= 400:
            try:
                msg = r.json()["error"]["message"]
            except Exception:
                msg = r.text[:300]
            raise BackendError(f"Graph hatası ({r.status_code}): {msg}")
        return r.json() if r.content else {}

    @staticmethod
    def _summary(m: dict) -> dict:
        frm = (m.get("from") or {}).get("emailAddress", {})
        return {
            "id": m["id"],
            "subject": m.get("subject") or "(konu yok)",
            "from_name": frm.get("name", ""),
            "from_email": frm.get("address", ""),
            "date": m.get("receivedDateTime"),
            "is_read": m.get("isRead", True),
            "preview": m.get("bodyPreview", ""),
            "has_attachments": m.get("hasAttachments", False),
        }

    # ---- posta ----
    def list_folders(self) -> list[dict]:
        data = self._req("GET", "/me/mailFolders", params={
            "$top": "100", "$select": "id,displayName,unreadItemCount,totalItemCount"})
        inbox_id = self._req("GET", "/me/mailFolders/inbox", params={"$select": "id"})["id"]
        folders = [{
            "id": f["id"], "name": f["displayName"],
            "unread": f.get("unreadItemCount", 0), "total": f.get("totalItemCount", 0),
            "is_inbox": f["id"] == inbox_id,
        } for f in data.get("value", [])]
        folders.sort(key=lambda f: (not f["is_inbox"], f["name"].lower()))
        return folders

    def list_messages(self, folder_id: str, offset=0, limit=40, query: str = "") -> list[dict]:
        select = "id,subject,from,receivedDateTime,isRead,bodyPreview,hasAttachments"
        params = {"$top": str(limit), "$select": select}
        if query:
            # Graph: $search ile $orderby/$skip birlikte kullanılamaz
            params["$search"] = '"' + query.replace('"', "") + '"'
        else:
            params["$orderby"] = "receivedDateTime desc"
            params["$skip"] = str(offset)
        data = self._req("GET", f"/me/mailFolders/{folder_id}/messages", params=params)
        return [self._summary(m) for m in data.get("value", [])]

    SPECIAL = {"sent": "sentitems", "drafts": "drafts", "deleted": "deleteditems",
               "junk": "junkemail", "outbox": "outbox"}

    def special_folder_ids(self) -> dict:
        """{'sent': id, 'drafts': id, 'deleted': id, 'junk': id, 'outbox': id}"""
        if getattr(self, "_special", None) is None:
            ids = {}
            for key, wk in self.SPECIAL.items():
                try:
                    ids[key] = self._req("GET", f"/me/mailFolders/{wk}", params={"$select": "id"})["id"]
                except BackendError:
                    pass  # bazı posta kutularında (ör. outbox) olmayabilir
            self._special = ids
        return self._special

    def _folder_name(self, folder_id: str) -> str:
        names = self.__dict__.setdefault("_fnames", {})
        if folder_id not in names:
            try:
                names[folder_id] = self._req("GET", f"/me/mailFolders/{folder_id}",
                                             params={"$select": "displayName"})["displayName"]
            except BackendError:
                names[folder_id] = ""
        return names[folder_id]

    def recent_messages(self, limit=15) -> list[dict]:
        """Tüm klasörlerdeki en yeni mesajlar (gönderilmiş/taslak/silinmiş/gereksiz hariç)."""
        excl = set(self.special_folder_ids().values())
        out, path = [], "/me/messages"
        params = {"$top": "50", "$orderby": "receivedDateTime desc",
                  "$select": "id,subject,from,receivedDateTime,isRead,bodyPreview,hasAttachments,parentFolderId"}
        for _ in range(4):  # en fazla 200 mesaj tara
            data = self._req("GET", path, params=params)
            for m in data.get("value", []):
                if m.get("parentFolderId") in excl:
                    continue
                s = self._summary(m)
                s["folder"] = self._folder_name(m.get("parentFolderId", ""))
                out.append(s)
                if len(out) >= limit:
                    return out
            nxt = data.get("@odata.nextLink")
            if not nxt:
                break
            path, params = nxt.replace(self.BASE, ""), None
        return out

    def list_messages_full(self, folder_id: str, offset=0, limit=50) -> list[dict]:
        """Dizinleme için: bir sayfa mesajı gövdeleriyle tek istekte getirir (düz metin gövde)."""
        data = self._req("GET", f"/me/mailFolders/{folder_id}/messages", params={
            "$top": str(limit), "$skip": str(offset), "$orderby": "receivedDateTime desc",
            "$select": "id,subject,from,toRecipients,ccRecipients,receivedDateTime,isRead,hasAttachments,body"},
            headers={"Prefer": 'outlook.body-content-type="text"'})
        fmt = lambda lst: ", ".join((r["emailAddress"].get("name") or r["emailAddress"].get("address", ""))
                                    for r in lst or [])
        out = []
        for m in data.get("value", []):
            d = self._summary(m)
            d.update({"to": fmt(m.get("toRecipients")), "cc": fmt(m.get("ccRecipients")),
                      "body": (m.get("body") or {}).get("content", ""), "body_type": "text", "attachments": []})
            out.append(d)
        return out

    def get_message(self, msg_id: str) -> dict:
        m = self._req("GET", f"/me/messages/{msg_id}", params={
            "$select": "id,subject,from,toRecipients,ccRecipients,receivedDateTime,isRead,"
                       "bodyPreview,hasAttachments,body"})
        out = self._summary(m)
        fmt = lambda lst: ", ".join(
            (r["emailAddress"].get("name") or r["emailAddress"].get("address", "")) +
            (f" <{r['emailAddress'].get('address')}>" if r["emailAddress"].get("name") else "")
            for r in lst or [])
        body = m.get("body") or {}
        out.update({
            "to": fmt(m.get("toRecipients")),
            "cc": fmt(m.get("ccRecipients")),
            "body": body.get("content", ""),
            "body_type": "html" if body.get("contentType", "").lower() == "html" else "text",
            "attachments": [],
        })
        out["inline_count"] = 0
        if m.get("hasAttachments") or "cid:" in out["body"]:
            att = self._req("GET", f"/me/messages/{msg_id}/attachments",
                            params={"$select": "name,size,isInline"})
            vals = att.get("value", [])
            out["attachments"] = [a.get("name", "") for a in vals if not a.get("isInline")]
            out["inline_count"] = sum(1 for a in vals if a.get("isInline"))
        return out

    def inline_image(self, msg_id: str, cid: str):
        """Mail gövdesindeki cid: görselini döndürür: (bytes, content_type) veya None."""
        import base64
        cache = self.__dict__.setdefault("_inline_cache", {})
        if msg_id not in cache:
            if len(cache) > 20:
                cache.clear()
            att = self._req("GET", f"/me/messages/{msg_id}/attachments")
            cache[msg_id] = {
                (a.get("contentId") or "").strip("<>").lower(): (a.get("contentBytes"), a.get("contentType"))
                for a in att.get("value", []) if a.get("contentId") and a.get("contentBytes")}
        hit = cache[msg_id].get(cid.strip("<>").lower())
        return (base64.b64decode(hit[0]), hit[1] or "image/png") if hit else None

    def mark_read(self, msg_id: str, is_read: bool):
        self._req("PATCH", f"/me/messages/{msg_id}", json={"isRead": bool(is_read)})

    def delete(self, msg_id: str):
        self._req("POST", f"/me/messages/{msg_id}/move", json={"destinationId": "deleteditems"})

    def move(self, msg_id: str, folder_id: str) -> str:
        """Mesajı taşır, yeni kimliği döndürür (Graph'ta taşıyınca kimlik değişir)."""
        return self._req("POST", f"/me/messages/{msg_id}/move", json={"destinationId": folder_id}).get("id", "")

    def forward(self, msg_id: str, to: str, cc: str, body: str):
        if not _addr_list(to):
            raise BackendError("En az bir alıcı girin.")
        rcpt = lambda s: [{"emailAddress": {"address": a}} for a in _addr_list(s)]
        payload = {"comment": body, "toRecipients": rcpt(to)}
        if _addr_list(cc):
            payload["message"] = {"ccRecipients": rcpt(cc)}
        self._req("POST", f"/me/messages/{msg_id}/forward", json=payload)

    def send(self, to: str, cc: str, subject: str, body: str):
        rcpt = lambda s: [{"emailAddress": {"address": a}} for a in _addr_list(s)]
        if not _addr_list(to):
            raise BackendError("En az bir alıcı girin.")
        self._req("POST", "/me/sendMail", json={
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": rcpt(to),
                "ccRecipients": rcpt(cc),
            },
            "saveToSentItems": True,
        })

    def reply(self, msg_id: str, body: str, reply_all=False):
        action = "replyAll" if reply_all else "reply"
        self._req("POST", f"/me/messages/{msg_id}/{action}", json={"comment": body})


# --------------------------------------------------------------------------- #
# EWS (şirket içi Exchange Server)
# --------------------------------------------------------------------------- #
class EWSBackend:
    """exchangelib ile kullanıcı adı/şifre kullanarak bağlanır.

    Not: Microsoft 365'te EWS 2026-2027 arasında kapatılıyor; bu arka uç
    şirket içi Exchange Server içindir. Microsoft 365 için Graph'ı kullanın.
    """

    name = "ews"
    SEP = "|"  # id ve changekey'i tek kimlikte taşımak için

    def __init__(self, cfg: dict):
        e = cfg.get("ews", {})
        for k, label in (("email", "E-posta adresi"), ("password", "Şifre")):
            if not e.get(k):
                raise BackendError(f"Ayarlar'da EWS '{label}' girilmeli.")
        if not e.get("autodiscover") and not e.get("server"):
            raise BackendError("Ayarlar'da EWS sunucu adresi girilmeli (ya da Autodiscover'ı açın).")
        self.cfg = e
        self._account = None
        self._folders: dict = {}
        self._lock = threading.Lock()

    def _acc(self):
        with self._lock:
            if self._account is None:
                from exchangelib import DELEGATE, Account, Configuration, Credentials
                from exchangelib.protocol import BaseProtocol, NoVerifyHTTPAdapter

                if not self.cfg.get("verify_ssl", True):
                    BaseProtocol.HTTP_ADAPTER_CLS = NoVerifyHTTPAdapter
                creds = Credentials(self.cfg.get("username") or self.cfg["email"], self.cfg["password"])
                try:
                    if self.cfg.get("autodiscover"):
                        acc = Account(self.cfg["email"], credentials=creds,
                                      autodiscover=True, access_type=DELEGATE)
                    else:
                        server = self.cfg["server"].replace("https://", "").replace("http://", "")
                        server = server.split("/")[0]
                        conf = Configuration(server=server, credentials=creds)
                        acc = Account(self.cfg["email"], config=conf,
                                      autodiscover=False, access_type=DELEGATE)
                    acc.root.refresh()  # bağlantıyı/şifreyi hemen doğrula
                except Exception as ex:  # noqa: BLE001
                    raise BackendError(f"Exchange'e bağlanılamadı: {ex}") from ex
                self._account = acc
            return self._account

    def auth_status(self) -> dict:
        try:
            self._acc()
            return {"authenticated": True, "user": self.cfg["email"]}
        except BackendError as ex:
            return {"authenticated": False, "error": str(ex)}

    def _pack(self, item) -> str:
        return f"{item.id}{self.SEP}{item.changekey or ''}"

    def _unpack(self, msg_id: str):
        i, _, ck = msg_id.partition(self.SEP)
        return i, (ck or None)

    def _item(self, msg_id: str):
        items = list(self._acc().fetch(ids=[self._unpack(msg_id)]))
        if not items or isinstance(items[0], Exception):
            raise BackendError("Mesaj bulunamadı (taşınmış veya silinmiş olabilir).")
        return items[0]

    @staticmethod
    def _mb(mb) -> str:
        if not mb:
            return ""
        return f"{mb.name} <{mb.email_address}>" if mb.name else (mb.email_address or "")

    def _summary(self, it) -> dict:
        s = getattr(it, "sender", None) or getattr(it, "author", None)
        dt = getattr(it, "datetime_received", None)
        return {
            "id": self._pack(it),
            "subject": it.subject or "(konu yok)",
            "from_name": (s.name if s else "") or "",
            "from_email": (s.email_address if s else "") or "",
            "date": dt.isoformat() if dt else None,
            "is_read": bool(getattr(it, "is_read", True)),
            "preview": "",
            "has_attachments": bool(getattr(it, "has_attachments", False)),
        }

    def list_folders(self) -> list[dict]:
        acc = self._acc()
        out, self._folders = [], {}
        inbox_id = acc.inbox.id
        for f in acc.msg_folder_root.walk():
            if getattr(f, "folder_class", None) not in ("IPF.Note", None):
                continue
            self._folders[f.id] = f
            out.append({"id": f.id, "name": f.name, "unread": f.unread_count or 0,
                        "total": f.total_count or 0, "is_inbox": f.id == inbox_id})
            if len(out) >= 200:
                break
        out.sort(key=lambda f: (not f["is_inbox"], f["name"].lower()))
        return out

    def _folder(self, folder_id: str):
        if folder_id not in self._folders:
            self.list_folders()
        f = self._folders.get(folder_id)
        if f is None:
            raise BackendError("Klasör bulunamadı.")
        return f

    def list_messages(self, folder_id: str, offset=0, limit=40, query: str = "") -> list[dict]:
        from exchangelib import Q

        f = self._folder(folder_id)
        fields = ("subject", "sender", "datetime_received", "is_read", "has_attachments")

        def run(qs):
            qs = qs.only(*fields).order_by("-datetime_received")
            return [self._summary(it) for it in qs[offset:offset + limit] if not isinstance(it, Exception)]

        if not query:
            return run(f.all())
        try:
            res = run(f.filter(Q(subject__icontains=query) | Q(body__icontains=query)))
        except Exception:  # noqa: BLE001 - bazı sunucular bu kısıtlamayı desteklemez
            res = []
        if not res:
            # Outlook'un kullandığı dizin araması (AQS) ile tekrar dene
            try:
                res = run(f.filter(query.replace('"', "")))
            except Exception:  # noqa: BLE001
                pass
        return res

    def special_folder_ids(self) -> dict:
        acc, ids = self._acc(), {}
        for key, attr in (("sent", "sent"), ("drafts", "drafts"), ("deleted", "trash"),
                          ("junk", "junk"), ("outbox", "outbox")):
            try:
                ids[key] = getattr(acc, attr).id
            except Exception:  # noqa: BLE001 - bazı kutularda yok
                pass
        return ids

    def index_key(self, msg_id: str) -> str:
        """changekey her değişiklikte (ör. okundu) değişir; dizinde sabit anahtar kullan."""
        return msg_id.partition(self.SEP)[0] + self.SEP

    def recent_messages(self, limit=15) -> list[dict]:
        """Tüm klasörlerdeki en yeni mesajlar (gönderilmiş/taslak/silinmiş/gereksiz hariç)."""
        from exchangelib import FolderCollection

        acc = self._acc()
        self.list_folders()
        excl = set(self.special_folder_ids().values())
        folders = [f for fid, f in self._folders.items() if fid not in excl]
        fields = ("subject", "sender", "datetime_received", "is_read", "has_attachments", "parent_folder_id")
        try:
            # Tek istekte birden çok klasörde arama
            qs = FolderCollection(account=acc, folders=folders).all().only(*fields)
            items = list(qs.order_by("-datetime_received")[:limit])
        except Exception:  # noqa: BLE001 - sunucu desteklemezse klasör klasör topla
            items = []
            for f in folders:
                items += list(f.all().only(*fields).order_by("-datetime_received")[:limit])
            items.sort(key=lambda it: it.datetime_received, reverse=True)
            items = items[:limit]
        out = []
        for it in items:
            if isinstance(it, Exception):
                continue
            s = self._summary(it)
            pf = getattr(it, "parent_folder_id", None)
            f = self._folders.get(pf.id) if pf else None
            s["folder"] = f.name if f else ""
            out.append(s)
        return out

    def list_messages_full(self, folder_id: str, offset=0, limit=50) -> list[dict]:
        """Dizinleme için: bir sayfa mesajı gövdeleriyle toplu getirir (FindItem + toplu GetItem)."""
        f = self._folder(folder_id)
        base = ("subject", "sender", "datetime_received", "is_read", "has_attachments",
                "to_recipients", "cc_recipients")
        use_text = getattr(self, "_text_body_ok", True)
        try:
            qs = f.all().only(*base, "text_body" if use_text else "body").order_by("-datetime_received")
            items = [it for it in qs[offset:offset + limit] if not isinstance(it, Exception)]
        except Exception:  # noqa: BLE001 - Exchange 2010: text_body yok
            if not use_text:
                raise
            self._text_body_ok = False
            return self.list_messages_full(folder_id, offset, limit)
        out = []
        for it in items:
            d = self._summary(it)
            body = (it.text_body if use_text else it.body) or ""
            d.update({"to": ", ".join(self._mb(m) for m in (it.to_recipients or [])),
                      "cc": ", ".join(self._mb(m) for m in (it.cc_recipients or [])),
                      "body": str(body), "attachments": [],
                      "body_type": "text" if use_text else ("html" if "<" in str(body)[:200] else "text")})
            out.append(d)
        return out

    def get_message(self, msg_id: str) -> dict:
        from exchangelib import HTMLBody

        it = self._item(msg_id)
        out = self._summary(it)
        body = it.body or ""
        out.update({
            "to": ", ".join(self._mb(m) for m in (it.to_recipients or [])),
            "cc": ", ".join(self._mb(m) for m in (it.cc_recipients or [])),
            "body": str(body),
            "body_type": "html" if isinstance(body, HTMLBody) else "text",
            "attachments": [a.name for a in (it.attachments or []) if not getattr(a, "is_inline", False)],
            "inline_count": sum(1 for a in (it.attachments or []) if getattr(a, "is_inline", False)),
        })
        return out

    def inline_image(self, msg_id: str, cid: str):
        cache = self.__dict__.setdefault("_inline_cache", {})
        key = self.index_key(msg_id)
        if key not in cache:
            if len(cache) > 20:
                cache.clear()
            found = {}
            for a in (self._item(msg_id).attachments or []):
                c = (getattr(a, "content_id", None) or "").strip("<>").lower()
                if c and hasattr(a, "content"):
                    try:
                        found[c] = (a.content, getattr(a, "content_type", None))
                    except Exception:  # noqa: BLE001
                        pass
            cache[key] = found
        hit = cache[key].get(cid.strip("<>").lower())
        return (hit[0], hit[1] or "image/png") if hit else None

    def mark_read(self, msg_id: str, is_read: bool):
        it = self._item(msg_id)
        it.is_read = bool(is_read)
        it.save(update_fields=["is_read"])

    def delete(self, msg_id: str):
        self._item(msg_id).move_to_trash()

    def send(self, to: str, cc: str, subject: str, body: str):
        from exchangelib import Mailbox, Message

        if not _addr_list(to):
            raise BackendError("En az bir alıcı girin.")
        acc = self._acc()
        Message(
            account=acc, folder=acc.sent, subject=subject, body=body,
            to_recipients=[Mailbox(email_address=a) for a in _addr_list(to)],
            cc_recipients=[Mailbox(email_address=a) for a in _addr_list(cc)] or None,
        ).send_and_save()

    def move(self, msg_id: str, folder_id: str) -> str:
        it = self._item(msg_id)
        it.move(self._folder(folder_id))
        return self._pack(it) if it.id else ""

    def forward(self, msg_id: str, to: str, cc: str, body: str):
        from exchangelib import Mailbox

        if not _addr_list(to):
            raise BackendError("En az bir alıcı girin.")
        it = self._item(msg_id)
        subject = it.subject or ""
        if not subject.lower().startswith(("fw:", "fwd:", "ilt:")):
            subject = "FW: " + subject
        it.forward(subject=subject, body=body,
                   to_recipients=[Mailbox(email_address=a) for a in _addr_list(to)],
                   cc_recipients=[Mailbox(email_address=a) for a in _addr_list(cc)] or None)

    def reply(self, msg_id: str, body: str, reply_all=False):
        it = self._item(msg_id)
        subject = it.subject or ""
        if not subject.lower().startswith(("re:", "ynt:")):
            subject = "RE: " + subject
        (it.reply_all if reply_all else it.reply)(subject=subject, body=body)

    def logout(self):
        self._account = None


# --------------------------------------------------------------------------- #
# Demo (bağlantı olmadan arayüzü ve AI'ı denemek için)
# --------------------------------------------------------------------------- #
class DemoBackend:
    name = "demo"

    def __init__(self, cfg: dict | None = None):
        now = datetime.now(timezone.utc)
        mk = lambda **k: {"id": "demo-" + uuid.uuid5(uuid.NAMESPACE_URL, k["subject"]).hex[:12],
                          "is_read": False, "has_attachments": False,
                          "attachments": [], "cc": "", "to": "siz@ornek.com", "body_type": "text", **k}
        self.folders = {
            "inbox": {"id": "inbox", "name": "Gelen Kutusu", "is_inbox": True},
            "projects": {"id": "projects", "name": "Projeler", "is_inbox": False},
            "sent": {"id": "sent", "name": "Gönderilmiş Öğeler", "is_inbox": False},
            "deleted": {"id": "deleted", "name": "Silinmiş Öğeler", "is_inbox": False},
        }
        self.msgs = {"inbox": [
            mk(subject="Q4 bütçe onayı - yarın 12:00'ye kadar", from_name="Ayşe Demir",
               from_email="ayse.demir@ornek.com", date=(now - timedelta(minutes=25)).isoformat(),
               has_attachments=True, attachments=["Q4_butce_v3.xlsx"],
               body="Merhaba,\n\nEkteki Q4 bütçesinin son halini yarın öğlen 12:00'ye kadar onaylaman "
                    "gerekiyor; finans ekibi cuma günü kapanış yapacak.\n\nPazarlama kalemi geçen "
                    "çeyreğe göre %18 arttı, bunun gerekçesini 3. sayfaya ekledim. Bir sorun "
                    "görürsen bugün akşama kadar haber ver lütfen.\n\nTeşekkürler,\nAyşe"),
            mk(subject="Sunucu bakım bildirimi", from_name="BT Destek", from_email="it@ornek.com",
               date=(now - timedelta(hours=3)).isoformat(), body_type="html",
               body="<p>Sayın kullanıcı,</p><p><b>Cumartesi 02:00-05:00</b> arasında e-posta "
                    "sunucularında planlı bakım yapılacaktır. Bu sürede Outlook bağlantınız "
                    "kesilebilir.</p><p>Herhangi bir işlem yapmanız gerekmemektedir.</p>"
                    "<p>BT Destek Ekibi</p>"),
            mk(subject="Toplantı ertelendi mi?", from_name="Mehmet Kaya", from_email="mehmet@musteri.com",
               date=(now - timedelta(hours=6)).isoformat(),
               body="Selam,\n\nPerşembe 14:00'teki entegrasyon toplantımız hâlâ geçerli mi? Bizim "
                    "tarafta API dokümanları hazır, sizin test ortamı erişimini de konuşmak "
                    "istiyoruz. Uygunsa Teams linkini gönderebilir misiniz?\n\nMehmet"),
            mk(subject="RE: [EXTERNAL] RE: Q1 lansman planı – son karar", from_name="Can Öztürk",
               from_email="can.ozturk@partner.com", date=(now - timedelta(hours=1, minutes=10)).isoformat(),
               cc="ayse.demir@ornek.com, pazarlama@ornek.com",
               body="Merhaba,\n\nTamam, 14 Ocak'ta basın bülteniyle başlıyoruz. Bayi eğitimlerini bir hafta öne "
                    "çekebilir misiniz? Bir de demo videosunun son halini cuma gününe kadar görmemiz lazım.\n\n"
                    "Can\n\n-----Original Message-----\nFrom: Ayşe Demir\nSent: 5 Aralık 2026 16:40\n"
                    "Subject: RE: Q1 lansman planı\n\nCan Bey, bütçe onaylandı. Lansman tarihi için 14 Ocak ve "
                    "21 Ocak seçeneklerimiz var. Pazarlama ekibi 14 Ocak'ı tercih ediyor çünkü fuar haftasına "
                    "denk geliyor.\n\nAyşe\n\n-----Original Message-----\nFrom: Can Öztürk\nSent: 3 Aralık "
                    "2026 10:05\nSubject: Q1 lansman planı\n\nMerhaba Ayşe Hanım, Q1 lansmanı için tarih ve "
                    "bütçeyi netleştirmemiz gerekiyor. Bayi eğitimleri lansmandan önce bitmeli. Tahmini bütçe "
                    "450 bin TL.\n\nCan"),
            mk(subject="Fatura #2026-1184 ödeme hatırlatması", from_name="Muhasebe", from_email="muhasebe@tedarikci.com",
               date=(now - timedelta(hours=9)).isoformat(), has_attachments=True, attachments=["Fatura_2026-1184.pdf"],
               body="Sayın yetkili,\n\n2026-1184 numaralı faturanın son ödeme tarihi 15 Aralık'tır. Ödeme "
                    "yapıldıysa bu mesajı dikkate almayınız.\n\nSaygılarımızla,\nMuhasebe"),
            mk(subject="Haftalık bülten: Ürün güncellemeleri", from_name="Ürün Ekibi",
               from_email="bulten@ornek.com", date=(now - timedelta(days=1)).isoformat(), is_read=True,
               body="Bu hafta: yeni raporlama ekranı yayında, mobil uygulamada karanlık mod geldi, "
                    "fatura modülünde iki hata giderildi. Detaylar wiki'de."),
        ], "projects": [
            mk(subject="Entegrasyon projesi: test ortamı erişimi", from_name="Zeynep Arslan",
               from_email="zeynep@ornek.com", date=(now - timedelta(minutes=50)).isoformat(),
               body="Merhaba,\n\nMüşterinin test ortamı erişimi için VPN hesabını açtım. Kullanıcı "
                    "bilgilerini Mehmet Bey'e senin iletmen gerekiyor, ben dışarıya mail atamıyorum.\n\nZeynep"),
        ], "sent": [], "deleted": []}

    def auth_status(self):
        return {"authenticated": True, "user": "demo@ornek.com (Demo)"}

    def list_folders(self):
        return [{**f, "unread": sum(not m["is_read"] for m in self.msgs[k]),
                 "total": len(self.msgs[k])} for k, f in self.folders.items()]

    def _find(self, msg_id):
        for k, lst in self.msgs.items():
            for m in lst:
                if m["id"] == msg_id:
                    return k, m
        raise BackendError("Mesaj bulunamadı.")

    def list_messages(self, folder_id, offset=0, limit=40, query=""):
        lst = sorted(self.msgs.get(folder_id, []), key=lambda m: m["date"], reverse=True)
        if query:
            q = query.lower()
            lst = [m for m in lst if q in m["subject"].lower() or q in m["body"].lower()]
        out = []
        for m in lst[offset:offset + limit]:
            s = {k: m[k] for k in ("id", "subject", "from_name", "from_email", "date", "is_read",
                                   "has_attachments")}
            s["preview"] = re.sub(r"<[^>]+>", " ", m["body"]).replace("\n", " ")[:120]
            out.append(s)
        return out

    def special_folder_ids(self):
        return {"sent": "sent", "deleted": "deleted"}

    def recent_messages(self, limit=15):
        out = []
        for k in self.msgs:
            if k in ("sent", "deleted"):
                continue
            for m in self.list_messages(k, limit=limit):
                out.append({**m, "folder": self.folders[k]["name"]})
        out.sort(key=lambda m: m["date"], reverse=True)
        return out[:limit]

    def list_messages_full(self, folder_id, offset=0, limit=50):
        return [self.get_message(m["id"]) for m in self.list_messages(folder_id, offset, limit)]

    def get_message(self, msg_id):
        return dict(self._find(msg_id)[1])

    def mark_read(self, msg_id, is_read):
        self._find(msg_id)[1]["is_read"] = bool(is_read)

    def delete(self, msg_id):
        k, m = self._find(msg_id)
        self.msgs[k].remove(m)
        if k != "deleted":
            self.msgs["deleted"].append(m)

    def send(self, to, cc, subject, body):
        if not _addr_list(to):
            raise BackendError("En az bir alıcı girin.")
        self.msgs["sent"].append({
            "id": uuid.uuid4().hex, "subject": subject or "(konu yok)", "from_name": "Siz",
            "from_email": "demo@ornek.com", "to": to, "cc": cc, "body": body, "body_type": "text",
            "date": datetime.now(timezone.utc).isoformat(), "is_read": True,
            "has_attachments": False, "attachments": []})

    def move(self, msg_id, folder_id):
        if folder_id not in self.msgs:
            raise BackendError("Klasör bulunamadı.")
        k, m = self._find(msg_id)
        self.msgs[k].remove(m)
        self.msgs[folder_id].append(m)
        return m["id"]

    def forward(self, msg_id, to, cc, body):
        m = self._find(msg_id)[1]
        self.send(to, cc, "FW: " + m["subject"], body + "\n\n----- İletilen ileti -----\n" + m["body"])

    def reply(self, msg_id, body, reply_all=False):
        m = self._find(msg_id)[1]
        self.send(m["from_email"], m["cc"] if reply_all else "", "RE: " + m["subject"], body)

    def logout(self):
        pass


def create(cfg: dict):
    kind = cfg.get("mail_backend", "demo")
    if kind == "graph":
        return GraphBackend(cfg)
    if kind == "ews":
        return EWSBackend(cfg)
    return DemoBackend(cfg)
