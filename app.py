"""KevokMail — AI destekli yerel Exchange e-posta istemcisi (sunucu).

Çalıştırma:  python app.py     (tarayıcıda http://127.0.0.1:8765 açılır)
"""
from __future__ import annotations

import os
import re
import threading
import urllib.parse
import webbrowser

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import ai
import config
import mail_backends as mb
import rag
import thunderbird

app = FastAPI(title="KevokMail")
STATIC = config.APP_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")

_state = {"cfg": config.load(), "backend": None, "backend_error": None}
_lock = threading.Lock()


def cfg() -> dict:
    return _state["cfg"]


def backend():
    with _lock:
        if _state["backend"] is None:
            try:
                _state["backend"] = mb.create(cfg())
                _state["backend_error"] = None
            except mb.BackendError as ex:
                _state["backend_error"] = str(ex)
                raise
        return _state["backend"]


# --------------------------------------------------------------------------- #
# Hata yönetimi
# --------------------------------------------------------------------------- #
@app.exception_handler(mb.NotAuthenticated)
async def _na(_: Request, ex: Exception):
    return JSONResponse({"error": str(ex), "auth_required": True}, status_code=401)


@app.exception_handler(mb.BackendError)
async def _be(_: Request, ex: Exception):
    return JSONResponse({"error": str(ex)}, status_code=400)


@app.exception_handler(ai.AIError)
async def _ae(_: Request, ex: Exception):
    return JSONResponse({"error": str(ex)}, status_code=400)


@app.exception_handler(rag.IndexError_)
async def _ie(_: Request, ex: Exception):
    return JSONResponse({"error": str(ex)}, status_code=400)


@app.exception_handler(Exception)
async def _any(_: Request, ex: Exception):
    return JSONResponse({"error": f"{type(ex).__name__}: {ex}"}, status_code=500)


# --------------------------------------------------------------------------- #
# Sayfa & ayarlar
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "favicon-32.png", media_type="image/png")


@app.get("/api/config")
def get_config():
    return config.public_view(cfg())


@app.post("/api/config")
async def set_config(request: Request):
    incoming = await request.json()
    new = config.apply_update(cfg(), incoming)
    config.save(new)
    conn_keys = ("mail_backend", "graph", "ews")
    reconnect = any(new.get(k) != cfg().get(k) for k in conn_keys)
    with _lock:
        _state["cfg"] = new
        if reconnect:
            _state["backend"] = None  # yeni bağlantı ayarlarıyla yeniden oluşturulsun
    return config.public_view(new)


class HiddenReq(BaseModel):
    folder_ids: list[str]


@app.post("/api/ui/hidden_folders")
def set_hidden(r: HiddenReq):
    new = dict(cfg())
    hidden = dict(new.get("hidden_folders") or {})
    hidden[cfg().get("mail_backend", "demo")] = r.folder_ids
    new["hidden_folders"] = hidden
    config.save(new)
    _state["cfg"] = new  # bağlantıyı sıfırlamadan
    return {"ok": True}


@app.get("/api/thunderbird")
def thunderbird_scan(path: str = ""):
    """Thunderbird profillerindeki hesapları listeler (sadece okur)."""
    path = path.strip().strip('"')
    if path:
        from pathlib import Path
        p = Path(path).expanduser()
        if p.name == "prefs.js":
            p = p.parent
        if not (p / "prefs.js").exists():
            raise mb.BackendError("Bu klasörde prefs.js bulunamadı. Thunderbird'de Yardım > "
                                  "Sorun giderme bilgileri > Profil klasörü yolunu kullanın.")
        return thunderbird.scan(str(p))
    return thunderbird.scan()


# --------------------------------------------------------------------------- #
# Oturum
# --------------------------------------------------------------------------- #
@app.get("/api/auth/status")
def auth_status():
    try:
        b = backend()
    except mb.BackendError as ex:
        return {"backend": cfg().get("mail_backend"), "authenticated": False,
                "config_error": str(ex)}
    return {"backend": b.name, **b.auth_status()}


@app.post("/api/auth/login")
def auth_login():
    b = backend()
    if not hasattr(b, "start_login"):
        return b.auth_status()
    return b.start_login()


@app.post("/api/auth/logout")
def auth_logout():
    backend().logout()
    return {"ok": True}


# --------------------------------------------------------------------------- #
# Posta
# --------------------------------------------------------------------------- #
@app.get("/api/folders")
def folders():
    return backend().list_folders()


@app.get("/api/messages")
def messages(folder_id: str, offset: int = 0, limit: int = 40, q: str = ""):
    return backend().list_messages(folder_id, offset=offset, limit=min(limit, 100), query=q.strip())


_DANGER = [
    re.compile(r"<script\b.*?</script\s*>", re.I | re.S),
    re.compile(r"<(iframe|object|embed|frameset|frame)\b.*?(</\1\s*>|/>)", re.I | re.S),
    re.compile(r"<meta\b[^>]*http-equiv\s*=\s*[\"']?\s*refresh[^>]*>", re.I),
    re.compile(r"<base\b[^>]*>", re.I),
    re.compile(r"<link\b[^>]*>", re.I),
]
_CID = re.compile(r"""(src\s*=\s*["']?)cid:([^"'\s>]+)""", re.I)


def _clean_html(html: str, msg_id: str) -> str:
    """Gövdeyi boşaltabilecek/yönlendirebilecek etiketleri çıkarır, cid: görsellerini bağlar."""
    for rx in _DANGER:
        html = rx.sub("", html)
    q = urllib.parse.quote(msg_id, safe="")
    return _CID.sub(lambda m: f"{m.group(1)}/api/inline?id={q}&cid={urllib.parse.quote(m.group(2), safe='')}", html)


@app.get("/api/message")
def message(id: str):
    m = backend().get_message(id)
    if m.get("body_type") == "html":
        m["raw_html_length"] = len(m.get("body") or "")
        m["body"] = _clean_html(m.get("body") or "", id)
        m["body_text"] = ai.html_to_text(m["body"])
    else:
        m["body_text"] = m.get("body") or ""
    return m


@app.get("/api/message/source")
def message_source(id: str):
    """Ham HTML (hata ayıklama için), düz metin olarak."""
    m = backend().get_message(id)
    return PlainTextResponse(m.get("body") or "", media_type="text/plain; charset=utf-8")


@app.get("/api/inline")
def inline(id: str, cid: str):
    b = backend()
    hit = b.inline_image(id, cid) if hasattr(b, "inline_image") else None
    if not hit:
        return Response(status_code=404)
    data, ctype = hit
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "private, max-age=3600"})


class ReadReq(BaseModel):
    id: str
    is_read: bool = True


@app.post("/api/message/read")
def mark_read(r: ReadReq):
    backend().mark_read(r.id, r.is_read)
    return {"ok": True}


class IdReq(BaseModel):
    id: str


@app.post("/api/message/delete")
def delete(r: IdReq):
    backend().delete(r.id)
    _unindex([r.id])
    return {"ok": True}


class IdsReq(BaseModel):
    ids: list[str]
    is_read: bool = True


def _bulk(fn, ids):
    ok, errors = 0, []
    for i in ids:
        try:
            fn(i)
            ok += 1
        except Exception as ex:  # noqa: BLE001
            errors.append(str(ex))
    return {"ok": ok, "failed": len(errors), "errors": errors[:3]}


def _unindex(ids):
    b = backend()
    key_of = getattr(b, "index_key", lambda x: x)
    rag.INDEX.remove(cfg(), b.name, [key_of(i) for i in ids])


@app.post("/api/messages/delete")
def delete_many(r: IdsReq):
    res = _bulk(backend().delete, r.ids)
    _unindex(r.ids)
    return res


@app.post("/api/messages/read")
def read_many(r: IdsReq):
    b = backend()
    return _bulk(lambda i: b.mark_read(i, r.is_read), r.ids)


class MoveReq(BaseModel):
    ids: list[str]
    folder_id: str


@app.post("/api/messages/move")
def move_many(r: MoveReq):
    b = backend()
    fname = next((f["name"] for f in b.list_folders() if f["id"] == r.folder_id), "")
    moved = []

    def one(i):
        new_id = b.move(i, r.folder_id)
        if new_id:
            moved.append((new_id, r.folder_id, fname))

    res = _bulk(one, r.ids)
    _unindex(r.ids)
    if moved:
        rag.INDEX.reindex_async(cfg(), b, moved)
    return res


class ForwardReq(BaseModel):
    id: str
    to: str
    cc: str = ""
    body: str = ""


@app.post("/api/forward")
def forward(r: ForwardReq):
    backend().forward(r.id, r.to, r.cc, r.body)
    return {"ok": True}


class SendReq(BaseModel):
    to: str
    cc: str = ""
    subject: str = ""
    body: str = ""


@app.post("/api/send")
def send(r: SendReq):
    backend().send(r.to, r.cc, r.subject, r.body)
    return {"ok": True}


class ReplyReq(BaseModel):
    id: str
    body: str
    reply_all: bool = False


@app.post("/api/reply")
def reply(r: ReplyReq):
    backend().reply(r.id, r.body, r.reply_all)
    return {"ok": True}


# --------------------------------------------------------------------------- #
# AI
# --------------------------------------------------------------------------- #
class AIMsgReq(BaseModel):
    id: str
    instruction: str = ""


@app.post("/api/ai/summarize")
def ai_summarize(r: AIMsgReq):
    return {"text": ai.summarize(cfg(), backend().get_message(r.id))}


@app.post("/api/ai/reply")
def ai_reply(r: AIMsgReq):
    return {"text": ai.draft_reply(cfg(), backend().get_message(r.id), r.instruction)}


class BriefReq(BaseModel):
    limit: int = 15


def _recent_full(limit: int) -> list[dict]:
    """Tüm klasörlerden en yeni mesajları tam metinleriyle getirir."""
    b = backend()
    out = []
    for s in b.recent_messages(limit):
        m = b.get_message(s["id"])
        m["folder"] = s.get("folder", "")
        out.append(m)
    return out


def _brief_path():
    return config.DATA_DIR / f"briefing_{cfg().get('mail_backend', 'demo')}.json"


@app.get("/api/ai/briefing")
def ai_briefing_cached():
    """Kayıtlı son brifing (AI çağrılmaz)."""
    import json
    try:
        return json.loads(_brief_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {"text": None}


@app.post("/api/ai/briefing")
def ai_briefing(r: BriefReq):
    import json
    from datetime import datetime, timezone

    msgs = _recent_full(max(1, min(r.limit, 30)))
    text = ai.briefing(cfg(), msgs) if msgs else "Özetlenecek mesaj yok."
    out = {"text": text, "count": len(msgs), "created_at": datetime.now(timezone.utc).isoformat(),
           "messages": [{"id": m["id"], "subject": m.get("subject"), "from_name": m.get("from_name")}
                        for m in msgs]}
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _brief_path().write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


@app.post("/api/ai/thread")
def ai_thread(r: AIMsgReq):
    return {"text": ai.thread_summary(cfg(), backend().get_message(r.id))}


# --------------------------------------------------------------------------- #
# Vektör dizini, akıllı arama, RAG
# --------------------------------------------------------------------------- #
@app.get("/api/index/status")
def index_status():
    b = backend()
    prov, model = rag.embed_info(cfg())
    return {**rag.INDEX.status, **rag.INDEX.count_messages(cfg(), b.name),
            "embed_provider": prov, "embed_model": model}


@app.post("/api/index/sync")
def index_sync():
    return rag.INDEX.start_sync(cfg(), backend())


@app.post("/api/index/stop")
def index_stop():
    rag.INDEX.stop()
    return {"ok": True}


@app.post("/api/index/reset")
def index_reset():
    rag.INDEX.reset(cfg(), backend().name)
    return {"ok": True}


@app.get("/api/search/semantic")
def semantic_search(q: str, k: int = 25):
    if not q.strip():
        return []
    return rag.INDEX.search(cfg(), backend().name, q.strip(), k=min(k, 50))


class RagReq(BaseModel):
    question: str
    mode: str = "answer"   # answer: AI cevap üretir (RAG) | results: sadece vektör sonuçları
    k: int = 6             # kullanılacak/gösterilecek mail sayısı


@app.post("/api/ai/rag")
def ai_rag(r: RagReq):
    k = max(1, min(r.k, 30))
    if r.mode == "results":
        return {"results": rag.INDEX.search(cfg(), backend().name, r.question, k=k, snippet=400)}
    sources = rag.INDEX.retrieve(cfg(), backend().name, r.question, max_chunks=k + 4, max_msgs=k)
    if not sources:
        return {"text": "Dizinde ilgili mail bulunamadı.", "sources": []}
    text = ai.rag_answer(cfg(), r.question, sources)
    return {"text": text, "sources": [{k_: v for k_, v in s.items() if k_ != "texts"} for s in sources]}


class AskReq(BaseModel):
    question: str
    id: str | None = None
    all_recent: bool = False


@app.post("/api/ai/ask")
def ai_ask(r: AskReq):
    if r.id:
        return {"text": ai.ask(cfg(), r.question, msg=backend().get_message(r.id))}
    if r.all_recent:
        return {"text": ai.ask(cfg(), r.question, inbox=_recent_full(15))}
    return {"text": ai.ask(cfg(), r.question)}


class ImproveReq(BaseModel):
    text: str
    instruction: str = ""


@app.post("/api/ai/improve")
def ai_improve(r: ImproveReq):
    return {"text": ai.improve(cfg(), r.text, r.instruction)}


# --------------------------------------------------------------------------- #
def _port_free(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        # Linux/macOS: kapanan önceki oturumun TIME_WAIT bağlantıları portu "dolu" göstermesin
        # (uvicorn da aynı seçeneği kullanır). Windows'ta bu seçenek dolu portu boş gösterir; orada kullanma.
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _pick_port() -> int:
    """MAIL_PORT verilmişse onu, yoksa 8787'den başlayarak ilk boş portu kullanır.
    (8765 bilerek kullanılmıyor: Anki'nin AnkiConnect eklentisi o portu kullanır.)"""
    if os.environ.get("MAIL_PORT"):
        port = int(os.environ["MAIL_PORT"])
        if not _port_free(port):
            raise SystemExit(f"Port {port} başka bir program tarafından kullanılıyor. "
                             "MAIL_PORT'u değiştirin veya boş bırakın.")
        return port
    for port in range(8787, 8807):
        if _port_free(port):
            return port
    raise SystemExit("8787-8806 arasında boş port bulunamadı. MAIL_PORT ile bir port belirtin.")


if __name__ == "__main__":
    import uvicorn

    port = _pick_port()
    url = f"http://127.0.0.1:{port}"
    print(f"\n  KevokMail çalışıyor: {url}\n  Kapatmak için Ctrl+C\n")
    if os.environ.get("MAIL_NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    # Sadece bu bilgisayardan erişilebilir (127.0.0.1)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
