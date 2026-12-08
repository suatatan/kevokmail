"""Yerel vektör dizini (ChromaDB) — anlamsal arama ve RAG.

- Mailler parçalara (chunk) bölünür, embedding'leri çıkarılıp data/vectordb altında saklanır.
- Embedding: Ollama (varsayılan bge-m3, tamamen yerel) veya OpenAI (text-embedding-3-small).
- Senkron artımlıdır: her klasörde en yeni mailden başlar; bir sayfada yeni mail kalmayınca durur.
- Arama ve RAG için modele bütün kutu değil, yalnızca en alakalı birkaç parça gönderilir;
  bu sayede yerel modeller de hızlı çalışır.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone

import requests

import ai
from config import DATA_DIR

DB_DIR = DATA_DIR / "vectordb"
STATE_PATH = DATA_DIR / "index_state.json"
CHUNK = 1200
OVERLAP = 150
MAX_CHUNKS_PER_MSG = 12
PAGE = 50


class IndexError_(Exception):
    pass


# --------------------------------------------------------------------------- #
# Embedding
# --------------------------------------------------------------------------- #
def embed_info(cfg: dict) -> tuple[str, str]:
    ix = cfg.get("index", {})
    prov = ix.get("embed_provider", "ollama")
    model = ix.get("openai_model") if prov == "openai" else ix.get("ollama_model")
    return prov, model or ("text-embedding-3-small" if prov == "openai" else "bge-m3")


def embed(cfg: dict, texts: list[str]) -> list[list[float]]:
    prov, model = embed_info(cfg)
    out: list[list[float]] = []
    if prov == "openai":
        base, headers = ai._openai_base(cfg)
        for i in range(0, len(texts), 64):
            try:
                r = requests.post(f"{base}/embeddings", headers=headers, timeout=120,
                                  json={"model": model, "input": texts[i:i + 64]})
            except requests.RequestException as ex:
                raise IndexError_(f"OpenAI embedding sunucusuna ulaşılamadı: {ex}") from ex
            if r.status_code >= 400:
                raise IndexError_(f"OpenAI embedding hatası ({r.status_code}): {r.text[:300]}")
            data = sorted(r.json()["data"], key=lambda d: d["index"])
            out += [d["embedding"] for d in data]
        return out

    url = (cfg.get("ollama", {}).get("url") or "http://localhost:11434").rstrip("/")
    for i in range(0, len(texts), 16):
        batch = texts[i:i + 16]
        try:
            r = requests.post(f"{url}/api/embed", json={"model": model, "input": batch}, timeout=600)
        except requests.RequestException as ex:
            raise IndexError_(f"Ollama'ya ulaşılamadı ({url}). Ollama çalışıyor mu? {ex}") from ex
        if r.status_code == 404 and "model" in r.text.lower():
            raise IndexError_(f"Ollama'da '{model}' modeli yok. Önce: ollama pull {model}")
        if r.status_code == 404:  # eski Ollama sürümleri
            for t in batch:
                r2 = requests.post(f"{url}/api/embeddings", json={"model": model, "prompt": t}, timeout=600)
                if r2.status_code >= 400:
                    raise IndexError_(f"Ollama embedding hatası: {r2.text[:300]}")
                out.append(r2.json()["embedding"])
            continue
        if r.status_code >= 400:
            raise IndexError_(f"Ollama embedding hatası: {r.text[:300]}")
        out += r.json()["embeddings"]
    return out


# --------------------------------------------------------------------------- #
# Parçalama
# --------------------------------------------------------------------------- #
def _body_text(m: dict) -> str:
    body = ai.html_to_text(m.get("body", "")) if m.get("body_type") == "html" else (m.get("body") or "")
    return re.sub(r"\n{3,}", "\n\n", body).strip()


def chunks_for(m: dict) -> list[str]:
    head = (f"Konu: {m.get('subject', '')}\nKimden: {m.get('from_name', '')} <{m.get('from_email', '')}>\n"
            f"Kime: {m.get('to', '')}\nTarih: {(m.get('date') or '')[:16]}\nKlasör: {m.get('folder', '')}")
    if m.get("attachments"):
        head += "\nEkler: " + ", ".join(m["attachments"])
    body = _body_text(m)
    parts, i = [], 0
    while i < len(body) and len(parts) < MAX_CHUNKS_PER_MSG:
        end = min(len(body), i + CHUNK)
        if end < len(body):  # kelime/satır sonunda kes
            cut = max(body.rfind("\n", i + CHUNK // 2, end), body.rfind(". ", i + CHUNK // 2, end))
            if cut > i:
                end = cut + 1
        parts.append(body[i:end].strip())
        if end >= len(body):
            break
        i = max(end - OVERLAP, i + 1)
    return [f"{head}\n\n{p}" for p in parts] or [head]


# --------------------------------------------------------------------------- #
# Dizin
# --------------------------------------------------------------------------- #
class MailIndex:
    def __init__(self):
        self._client = None
        self._client_lock = threading.Lock()
        self._lock = threading.Lock()
        self.status = {"running": False, "phase": "", "folder": "", "scanned": 0, "added": 0,
                       "total": 0, "known": 0, "started_at": None, "error": None, "last_sync": None}
        self._stop = threading.Event()

    # ---- ChromaDB ----
    def _chroma(self):
        with self._client_lock:  # aynı anda iki iş parçacığı istemci oluşturmasın (ChromaDB yarış hatası)
            return self._chroma_unlocked()

    def _chroma_unlocked(self):
        if self._client is None:
            try:
                import chromadb
                from chromadb.config import Settings
            except ImportError as ex:
                raise IndexError_("'chromadb' paketi kurulu değil: pip install chromadb") from ex
            DB_DIR.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(DB_DIR),
                                                     settings=Settings(anonymized_telemetry=False))
        return self._client

    @staticmethod
    def _name(cfg: dict, backend_name: str) -> str:
        prov, model = embed_info(cfg)
        raw = f"mail_{backend_name}_{prov}_{model}"
        return re.sub(r"[^a-zA-Z0-9_-]", "_", raw)[:60].strip("_-")

    def collection(self, cfg: dict, backend_name: str):
        return self._chroma().get_or_create_collection(
            self._name(cfg, backend_name), metadata={"hnsw:space": "cosine"})

    def count_messages(self, cfg: dict, backend_name: str) -> dict:
        try:
            col = self.collection(cfg, backend_name)
        except IndexError_ as ex:
            return {"messages": 0, "chunks": 0, "error": str(ex)}
        n = col.count()
        if not n:
            return {"messages": 0, "chunks": 0}
        metas = col.get(include=["metadatas"], where={"chunk": 0})["metadatas"]
        return {"messages": len(metas), "chunks": n}

    def reset(self, cfg: dict, backend_name: str):
        self.stop()
        try:
            self._chroma().delete_collection(self._name(cfg, backend_name))
        except Exception:  # noqa: BLE001 - zaten yoksa
            pass
        st = self._state()
        st.pop(self._name(cfg, backend_name), None)
        self._save_state(st)

    def remove(self, cfg: dict, backend_name: str, keys: list[str]):
        """Silinen mailleri dizinden çıkar (dizin yoksa sessizce geç)."""
        if not keys:
            return
        try:
            self.collection(cfg, backend_name).delete(where={"key": {"$in": list(keys)}})
        except Exception:  # noqa: BLE001
            pass

    def reindex_async(self, cfg: dict, backend, items: list[tuple[str, str, str]]):
        """Taşınan mailleri arka planda yeni klasörüyle dizine ekler. items: (msg_id, folder_id, folder_name)"""
        def work():
            try:
                col = self.collection(cfg, backend.name)
                if not col.count():
                    return  # dizin hiç oluşturulmamış
                key_of = getattr(backend, "index_key", lambda x: x)
                for msg_id, fid, fname in items:
                    m = backend.get_message(msg_id)
                    m["folder"] = fname
                    k = key_of(m["id"])
                    docs = chunks_for(m)
                    meta = {"key": k, "msg_id": m["id"], "subject": m.get("subject") or "",
                            "from_name": m.get("from_name") or "", "from_email": m.get("from_email") or "",
                            "date": m.get("date") or "", "folder": fname, "folder_id": fid}
                    col.upsert(ids=[f"{k}::{i}" for i in range(len(docs))], documents=docs,
                               embeddings=embed(cfg, docs), metadatas=[{**meta, "chunk": i} for i in range(len(docs))])
            except Exception:  # noqa: BLE001 - sonraki senkron telafi eder
                pass
        threading.Thread(target=work, daemon=True).start()

    # ---- durum dosyası (klasör bazında tam tarandı mı?) ----
    def _state(self) -> dict:
        try:
            return json.loads(STATE_PATH.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_state(self, st: dict):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(st, ensure_ascii=False), "utf-8")

    # ---- senkron ----
    def start_sync(self, cfg: dict, backend) -> dict:
        with self._lock:
            if self.status["running"]:
                return self.status
            self._stop.clear()
            self.status.update(running=True, phase="Başlıyor", folder="", scanned=0, added=0, total=0,
                               known=0, error=None, started_at=time.time())
        threading.Thread(target=self._sync, args=(cfg, backend), daemon=True).start()
        return self.status

    def stop(self):
        self._stop.set()

    def _sync(self, cfg: dict, backend):
        try:
            self._do_sync(cfg, backend)
            self.status["phase"] = "Durduruldu" if self._stop.is_set() else "Tamamlandı"
            self.status["last_sync"] = datetime.now(timezone.utc).isoformat()
        except Exception as ex:  # noqa: BLE001
            self.status["error"] = str(ex)
            self.status["phase"] = "Hata"
        finally:
            self.status["running"] = False

    def _do_sync(self, cfg: dict, backend):
        key_of = getattr(backend, "index_key", lambda x: x)
        col = self.collection(cfg, backend.name)
        cname = self._name(cfg, backend.name)
        max_per = int(cfg.get("index", {}).get("max_per_folder", 500) or 0)
        unlimited = max_per <= 0
        limit_of = (lambda total: total) if unlimited else (lambda total: min(total, max_per))
        bulk = hasattr(backend, "list_messages_full")

        self.status["phase"] = "Mevcut dizin okunuyor"
        known = set()
        if col.count():
            for meta in col.get(include=["metadatas"], where={"chunk": 0})["metadatas"]:
                known.add(meta["key"])

        special = backend.special_folder_ids() if hasattr(backend, "special_folder_ids") else {}
        skip = {special.get(k) for k in ("deleted", "junk", "drafts", "outbox")} - {None}
        folders = [f for f in backend.list_folders() if f["id"] not in skip]
        state = self._state()
        fstate = state.setdefault(cname, {})
        # İlerleme: hedeflenen toplam mail ve dizinde zaten olanlar
        self.status["total"] = sum(limit_of(f.get("total") or 0) for f in folders)
        self.status["known"] = len(known)
        self.status["started_at"] = time.time()

        pending_docs, pending_ids, pending_meta = [], [], []

        def flush():
            if not pending_docs:
                return
            self.status["phase"] = "Embedding hesaplanıyor"
            vecs = embed(cfg, pending_docs)
            col.upsert(ids=list(pending_ids), documents=list(pending_docs),
                       embeddings=vecs, metadatas=list(pending_meta))
            pending_docs.clear(); pending_ids.clear(); pending_meta.clear()

        def add(m, f):
            m["folder"] = f["name"]
            k = key_of(m["id"])
            meta_base = {
                "key": k, "msg_id": m["id"], "subject": m.get("subject") or "",
                "from_name": m.get("from_name") or "", "from_email": m.get("from_email") or "",
                "date": m.get("date") or "", "folder": f["name"], "folder_id": f["id"],
            }
            for i, doc in enumerate(chunks_for(m)):
                pending_ids.append(f"{k}::{i}")
                pending_docs.append(doc)
                pending_meta.append({**meta_base, "chunk": i})
            known.add(k)
            self.status["added"] += 1
            if len(pending_docs) >= 64:
                flush()

        for f in folders:
            if self._stop.is_set():
                break
            self.status["folder"] = f["name"]
            st = fstate.get(f["id"], {})
            # Tam tarandıysa ve sınır aynıysa: yalnızca en yeni sayfalara bak (artımlı)
            complete = st.get("complete", False) and st.get("max", 500) == max_per
            cap = limit_of(f.get("total") or 0) or (10**9 if unlimited else max_per)
            offset = 0
            while offset < cap and not self._stop.is_set():
                self.status["phase"] = "Mailler okunuyor"
                n = min(PAGE, cap - offset)
                if bulk:
                    page = backend.list_messages_full(f["id"], offset=offset, limit=n)
                else:
                    page = backend.list_messages(f["id"], offset=offset, limit=n)
                if not page:
                    break
                new = [m for m in page if key_of(m["id"]) not in known]
                self.status["scanned"] += len(page)
                if complete and not new:
                    break
                for m in new:
                    if self._stop.is_set():
                        break
                    if not bulk:
                        try:
                            m = backend.get_message(m["id"])
                        except Exception:  # noqa: BLE001 - silinmiş/taşınmış olabilir
                            continue
                    add(m, f)
                offset += len(page)
                if len(page) < n:
                    break
            flush()
            if not self._stop.is_set():
                fstate[f["id"]] = {"complete": True, "max": max_per, "at": time.time()}
                self._save_state(state)
        flush()

    # ---- sorgu ----
    def query(self, cfg: dict, backend_name: str, text: str, n_chunks=40):
        col = self.collection(cfg, backend_name)
        if not col.count():
            raise IndexError_("Arama dizini boş. Önce Ayarlar › Akıllı arama › 'Dizini güncelle'.")
        vec = embed(cfg, [text])[0]
        res = col.query(query_embeddings=[vec], n_results=min(n_chunks, col.count()),
                        include=["documents", "metadatas", "distances"])
        return list(zip(res["documents"][0], res["metadatas"][0], res["distances"][0]))

    def search(self, cfg: dict, backend_name: str, text: str, k=25, snippet=160) -> list[dict]:
        """Her mail için en iyi eşleşen parçayı döndürür (alaka sırasıyla)."""
        best: dict[str, dict] = {}
        for doc, meta, dist in self.query(cfg, backend_name, text, n_chunks=k * 4):
            key = meta["key"]
            if key in best:
                continue
            body = doc.split("\n\n", 1)[-1].replace("\n", " ")
            best[key] = {
                "id": meta["msg_id"], "subject": meta["subject"] or "(konu yok)",
                "from_name": meta["from_name"], "from_email": meta["from_email"],
                "date": meta["date"] or None, "folder": meta["folder"], "is_read": True,
                "has_attachments": False, "preview": body[:snippet],
                "score": round(1 - float(dist), 3),
            }
            if len(best) >= k:
                break
        return list(best.values())

    def retrieve(self, cfg: dict, backend_name: str, question: str, max_chunks=8, max_msgs=6):
        max_chunks = max(max_chunks, max_msgs + 2)
        """RAG için bağlam: farklı maillerden en alakalı parçalar."""
        picked, per_msg = [], {}
        for doc, meta, dist in self.query(cfg, backend_name, question, n_chunks=40):
            key = meta["key"]
            if key not in per_msg and len(per_msg) >= max_msgs:
                continue
            if per_msg.get(key, 0) >= 2:
                continue
            per_msg[key] = per_msg.get(key, 0) + 1
            picked.append((doc, meta, dist))
            if len(picked) >= max_chunks:
                break
        # Aynı mailin parçalarını birleştir, kaynak numarası ver
        sources, order = [], {}
        for doc, meta, dist in picked:
            key = meta["key"]
            if key not in order:
                order[key] = len(sources)
                sources.append({"n": len(sources) + 1, "id": meta["msg_id"], "subject": meta["subject"],
                                "from_name": meta["from_name"], "from_email": meta["from_email"],
                                "date": meta["date"], "folder": meta["folder"], "texts": []})
            sources[order[key]]["texts"].append(doc)
        return sources


INDEX = MailIndex()
