<div align="center">

<img src="static/logo.svg" alt="KevokMail logo" width="112">

# KevokMail

**A local-first, AI-powered email client for Microsoft Exchange — with RAG search over your whole mailbox.**

![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![ChromaDB](https://img.shields.io/badge/ChromaDB-vector%20store-FF6B6B)
![LLMs](https://img.shields.io/badge/LLM-Claude%20%7C%20OpenAI%20%7C%20Ollama-7C3AED)
![License](https://img.shields.io/badge/license-MIT-blue)

[Türkçe README](README.tr.md)

![KevokMail – AI summary of an email](docs/screenshots/01-summary.png)

</div>

KevokMail is a lightweight mail client that runs entirely on your machine. It connects to
**Exchange Online (Microsoft Graph)** or **on-premises Exchange Server (EWS)**, and adds an
AI layer on top: summaries, thread untangling, daily briefings, reply drafting, and
**"ask your mailbox"** answers grounded in a local vector index of your mail.

You choose the model: **Claude**, **OpenAI** (or any OpenAI-compatible server), or a fully local
model through **Ollama**. In Ollama mode your mail never leaves your computer.

> The UI is in Turkish. The screenshots were taken in the built-in **demo mode** with sample data.

## Highlights

| | |
|---|---|
| 🧵 **Thread summary** | Untangles long reply chains full of quoted history into a chronology: who said what, where things stand now, what is still open, and what is expected from you. Very long threads are summarized in parts and then merged (map-reduce), so small local models can handle them too. |
| 🗞️ **Briefing** | Reads the 15 newest emails across all folders and sorts them into *act now*, *awaiting reply* and *FYI*. The result is cached; tokens are spent only when you press refresh. |
| 🔎 **Ask your mailbox (RAG)** | Answers questions with numbered citations that link back to the source emails. You can also switch to **results only** mode: instant vector search, no LLM call. |
| ✨ **Semantic search** | Searches by meaning instead of keywords, across every folder. |
| 🧠 **Local vector index** | Stores emails in ChromaDB as chunks. Indexing pulls messages from the server in bulk pages, shows progress and an ETA, can be stopped and resumed, and after the first run only adds new mail. |
| 📬 **A real mail client** | Right-click menu, multi-select with Ctrl/Shift, bulk delete/move/mark, drag & drop to folders, forward, hiding folders you don't use, inline images, a plain-text view. |
| 🏷️ **Clean subjects** | `RE: [DKIM Violation] RE: Budget` is shown as **Budget**, with the prefixes moved to a subtle tag at the end. |
| 🦅 **Thunderbird import** | Detects your Thunderbird profiles and pre-fills the account settings. |

<table>
<tr>
<td><img src="docs/screenshots/02-thread-summary.png" alt="Thread summary"></td>
<td><img src="docs/screenshots/04-ask-your-mailbox.png" alt="Ask your mailbox (RAG)"></td>
</tr>
<tr>
<td align="center"><sub>Thread summary of a long reply chain</sub></td>
<td align="center"><sub>Ask your mailbox: an answer with citations</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/03-briefing.png" alt="Briefing"></td>
<td><img src="docs/screenshots/05-bulk-move.png" alt="Bulk actions"></td>
</tr>
<tr>
<td align="center"><sub>Briefing across all folders (cached)</sub></td>
<td align="center"><sub>Multi-select, right-click menu, move to folder</sub></td>
</tr>
</table>

## Architecture

```mermaid
flowchart LR
    UI["Browser UI<br/>static/index.html"] -->|REST, 127.0.0.1 only| API["FastAPI<br/>app.py"]
    API --> MB["mail_backends.py"]
    MB -->|Microsoft Graph| M365[("Exchange Online")]
    MB -->|EWS| EX[("Exchange Server")]
    API --> AI["ai.py<br/>prompts"]
    AI --> C["Claude API"]
    AI --> O["OpenAI / compatible"]
    AI --> L["Ollama (local)"]
    API --> RAG["rag.py"]
    RAG --> V[("ChromaDB<br/>data/vectordb")]
    RAG -->|embeddings| L
    RAG -->|embeddings| O
```

- **Backend:** Python, FastAPI. `msal` handles Graph sign-in (device code flow), `exchangelib` handles EWS.
- **Frontend:** a single HTML file with vanilla JS. There is no build step.
- **RAG:** emails are split into overlapping chunks and embedded, either with `bge-m3` through Ollama (multilingual, good for Turkish) or with `text-embedding-3-small` from OpenAI, then stored in ChromaDB. A query retrieves the top chunks, groups them per email, and only those few chunks are sent to the LLM. That is why a local model stays fast even on a large mailbox.
- **Safety:** the server binds to `127.0.0.1` only. Email HTML is rendered in a sandboxed iframe with no scripts, and meta-refresh, base and link tags are stripped. Email content is passed to the model as untrusted data, and the prompts tell the model not to follow instructions found inside emails.

## Quick start

Requires **Python 3.10+**.

```bash
git clone https://github.com/suatatan/kevokmail.git
cd kevokmail
```

- **Windows:** double-click `baslat.bat`
- **macOS / Linux:** `./baslat.sh`

The script creates a virtual environment, installs the dependencies, pulls the latest version
with `git pull`, and opens http://127.0.0.1:8787. The app starts in **demo mode**, so you can
try every feature right away. Connect a real account from **⚙ Ayarlar** (Settings).

### Connecting your mailbox

- **On-premises Exchange (EWS):** enter your email, password and server (or turn on Autodiscover).
- **Microsoft 365 / Exchange Online:** EWS is being retired in Exchange Online, so KevokMail uses Microsoft Graph. Register an app in Entra ID, enable *public client flows*, grant `Mail.ReadWrite`, `Mail.Send` and `User.Read`, then paste the client ID into Settings. Step-by-step instructions are in [README.tr.md](README.tr.md#microsoft-365--exchange-online-graph).
- **Thunderbird:** use Settings → *Thunderbird hesaplarını bul* to import an existing account.

### Enabling AI and RAG

| Provider | Setup |
|---|---|
| Ollama (fully local) | `ollama pull qwen2.5` (chat) and `ollama pull bge-m3` (embeddings) |
| Claude | Paste an Anthropic API key |
| OpenAI | Paste an API key. You can also change the base URL to point at an OpenAI-compatible server such as LM Studio or vLLM |

Then go to Settings → *Akıllı arama* → **Dizini güncelle** to build the vector index. You can
index the newest *N* emails per folder or the whole mailbox.

## Privacy

- Everything runs on `127.0.0.1`. Settings, the token cache and the vector index live in `data/`, which is git-ignored.
- AI runs only when you click an AI action. With Ollama for both chat and embeddings, no email content leaves your machine.
- With Claude or OpenAI, only the email(s), or the retrieved chunks, relevant to that action are sent.

## Project layout

```
app.py             FastAPI server and REST API
mail_backends.py   Microsoft Graph, EWS and demo backends
ai.py              Prompts and Claude / OpenAI / Ollama clients
rag.py             Chunking, embeddings, ChromaDB index, semantic search, RAG retrieval
thunderbird.py     Thunderbird profile reader
config.py          Settings stored in data/config.json
static/index.html  The whole UI
```

## Roadmap

- Downloading and sending attachments
- HTML compose with signatures
- Calendar view
- Hybrid search (BM25 + vectors) and re-ranking

## License

[MIT](LICENSE) © Suat Atan
