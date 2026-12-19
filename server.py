"""JARVIS AI server.

FastAPI app that serves the web UI, keeps local SQLite conversations, talks to
Gemini (bring your own key), and runs the constrained local tools in
``agent_tools.py`` after the user confirms them.

Security posture:
* binds to loopback locally (``run_web.bat`` / ``desktop.py``) and rejects any
  request whose Host header is not an allowed name, which blocks DNS-rebinding;
* ``JARVIS_DEMO_MODE=1`` turns a public deployment into a read-only demo: the
  tools that act on the machine are refused, so a hosted copy never runs them;
* the Gemini key comes from the OS credential store (through ``keyring``) or the
  environment, and is never returned to the browser;
* no endpoint executes a shell command or touches arbitrary paths.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import quote_plus

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import identity
from agent_tools import APPS, CONFIRMABLE_TOOLS, TOOL_NAMES, execute as execute_agent_tool

BASE = pathlib.Path(__file__).resolve().parent
load_dotenv(BASE / '.env')
DB = BASE / 'jarvis_history.db'
app = FastAPI(title='JARVIS AI', docs_url=None, redoc_url=None)
KEY_SERVICE = 'JARVIS_AI_Omar_Waled'
KEY_ACCOUNT = 'Gemini_API_Key'
DEFAULT_MODEL = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash')
VERSION = '1.1.0'


def demo_mode() -> bool:
    return os.getenv('JARVIS_DEMO_MODE', '').strip().lower() in ('1', 'true', 'yes', 'on')


def rate_limit_per_minute() -> int:
    try:
        return max(0, int(os.getenv('JARVIS_RATE_LIMIT', '0')))
    except ValueError:
        return 0


def allowed_hosts() -> set[str]:
    """Loopback names, plus anything listed in ``JARVIS_ALLOWED_HOSTS``.

    The default is loopback only: this app is meant to run on the user's own
    machine, and the guard is what stops a web page from driving it through
    DNS rebinding.
    """
    names = {'127.0.0.1', 'localhost', '[::1]', '::1'}
    for raw in os.getenv('JARVIS_ALLOWED_HOSTS', '').split(','):
        if raw.strip():
            names.add(raw.strip().lower())
    return names


# ---------------------------------------------------------------- key storage
def keyring_backend():
    """Return the keyring module when a real backend exists, else None."""
    try:
        import keyring
    except Exception:
        return None
    try:
        backend = keyring.get_keyring()
    except Exception:
        return None
    # keyring.backends.fail.Keyring has priority 0 and raises on every call.
    if getattr(backend, 'priority', 0) <= 0:
        return None
    return keyring


def stored_key() -> str:
    kr = keyring_backend()
    if kr is None:
        return ''
    try:
        return (kr.get_password(KEY_SERVICE, KEY_ACCOUNT) or '').strip()
    except Exception:
        return ''


def get_api_key() -> str:
    """The Gemini key from the OS store, falling back to the environment."""
    return stored_key() or os.getenv('GEMINI_API_KEY', '').strip()


def key_state() -> dict:
    kr = keyring_backend()
    if stored_key():
        source = 'keyring'
    elif os.getenv('GEMINI_API_KEY', '').strip():
        source = 'env'
    else:
        source = 'none'
    return {
        'ai_configured': bool(get_api_key()),
        'key_source': source,
        'key_store_available': kr is not None,
        'key_store': type(kr.get_keyring()).__name__ if kr is not None else None,
    }


class KeyIn(BaseModel):
    api_key: str = Field(min_length=10, max_length=512)


@app.put('/api/settings/gemini')
def set_gemini_key(payload: KeyIn):
    value = payload.api_key.strip()
    if not value or any(ch in value for ch in '\r\n\t '):
        raise HTTPException(400, 'المفتاح غير صالح.')
    kr = keyring_backend()
    if kr is None:
        raise HTTPException(
            503,
            'مخزن بيانات الاعتماد في النظام مش متاح. حط المفتاح في ملف .env باسم GEMINI_API_KEY.',
        )
    try:
        kr.set_password(KEY_SERVICE, KEY_ACCOUNT, value)
    except Exception:
        raise HTTPException(500, 'تعذر حفظ المفتاح في مخزن بيانات الاعتماد.')
    return {'ok': True, 'configured': True}


@app.delete('/api/settings/gemini')
def delete_gemini_key():
    kr = keyring_backend()
    if kr is not None:
        try:
            if kr.get_password(KEY_SERVICE, KEY_ACCOUNT):
                kr.delete_password(KEY_SERVICE, KEY_ACCOUNT)
        except Exception:
            raise HTTPException(500, 'تعذر حذف المفتاح.')
    return {'ok': True, 'configured': bool(os.getenv('GEMINI_API_KEY', '').strip())}


@app.post('/api/settings/gemini/test')
def test_gemini_key():
    key = get_api_key()
    if not key:
        raise HTTPException(400, 'احفظ مفتاح Gemini أولًا.')
    try:
        from google import genai
        result = genai.Client(api_key=key).models.generate_content(
            model=DEFAULT_MODEL, contents='Reply with OK only.'
        )
        return {'ok': bool(getattr(result, 'text', ''))}
    except Exception:
        raise HTTPException(502, 'فشل الاتصال. راجع المفتاح واسم الموديل والإنترنت.')


# ------------------------------------------------------------ storage helpers
def conn() -> sqlite3.Connection:
    connection = sqlite3.connect(DB, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute(
        'CREATE TABLE IF NOT EXISTS messages ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, '
        'content TEXT NOT NULL, created_at TEXT NOT NULL)'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS conversations ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, '
        'created_at TEXT NOT NULL, updated_at TEXT NOT NULL)'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS memories ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, created_at TEXT NOT NULL)'
    )
    columns = {row['name'] for row in connection.execute('PRAGMA table_info(messages)')}
    if 'conversation_id' not in columns:
        connection.execute('ALTER TABLE messages ADD COLUMN conversation_id INTEGER')
    # Older databases have messages without a conversation: adopt them into one.
    orphan = connection.execute(
        'SELECT COUNT(*) AS n FROM messages WHERE conversation_id IS NULL'
    ).fetchone()['n']
    if orphan:
        now = datetime.now(timezone.utc).isoformat()
        cursor = connection.execute(
            'INSERT INTO conversations(title, created_at, updated_at) VALUES (?,?,?)',
            ('محادثة سابقة', now, now),
        )
        connection.execute(
            'UPDATE messages SET conversation_id=? WHERE conversation_id IS NULL',
            (cursor.lastrowid,),
        )
        connection.commit()
    return connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def latest_conversation(c: sqlite3.Connection) -> int | None:
    row = c.execute(
        'SELECT id FROM conversations ORDER BY updated_at DESC, id DESC LIMIT 1'
    ).fetchone()
    return int(row['id']) if row else None


def ensure_conversation(c: sqlite3.Connection, conversation_id: int | None = None,
                        title: str | None = None) -> int:
    if conversation_id is not None:
        row = c.execute('SELECT id FROM conversations WHERE id=?', (conversation_id,)).fetchone()
        if row:
            return int(row['id'])
    if conversation_id is None:
        existing = latest_conversation(c)
        if existing is not None:
            return existing
    now = _now()
    cursor = c.execute(
        'INSERT INTO conversations(title, created_at, updated_at) VALUES (?,?,?)',
        (title or 'محادثة جديدة', now, now),
    )
    return int(cursor.lastrowid)


def save(role: str, content: str, conversation_id: int | None = None) -> int:
    with closing(conn()) as c, c:
        cid = ensure_conversation(c, conversation_id)
        c.execute(
            'INSERT INTO messages (role, content, created_at, conversation_id) VALUES (?,?,?,?)',
            (role, content, _now(), cid),
        )
        c.execute('UPDATE conversations SET updated_at=? WHERE id=?', (_now(), cid))
        if role == 'user':
            row = c.execute('SELECT title FROM conversations WHERE id=?', (cid,)).fetchone()
            if row and row['title'] in (None, '', 'محادثة جديدة'):
                c.execute('UPDATE conversations SET title=? WHERE id=?',
                          (content.strip()[:60], cid))
        return cid


def conversation_messages(conversation_id: int, limit: int = 100) -> list[dict]:
    with closing(conn()) as c:
        rows = c.execute(
            'SELECT role, content, created_at FROM messages WHERE conversation_id=? '
            'ORDER BY id DESC LIMIT ?',
            (conversation_id, limit),
        ).fetchall()
    return [{'role': r['role'], 'content': r['content'], 'created_at': r['created_at']}
            for r in reversed(rows)]


# ------------------------------------------------------------------ middleware
_HITS: dict[str, list[float]] = {}


@app.middleware('http')
async def guard_requests(request: Request, call_next):
    """Refuse foreign Host headers (DNS rebinding) and rate-limit the API."""
    host = (request.headers.get('host') or '').lower()
    hostname = host.rsplit(':', 1)[0] if ':' in host and not host.endswith(']') else host
    if hostname not in allowed_hosts():
        return JSONResponse({'detail': 'Host not allowed'}, status_code=421)

    limit = rate_limit_per_minute()
    if limit and request.url.path.startswith('/api/'):
        client = request.client.host if request.client else 'unknown'
        now = time.monotonic()
        window = [t for t in _HITS.get(client, []) if now - t < 60.0]
        if len(window) >= limit:
            return JSONResponse(
                {'detail': 'طلبات كتير في وقت قصير. استنى دقيقة وجرب تاني.'},
                status_code=429,
            )
        window.append(now)
        _HITS[client] = window
    return await call_next(request)


# ---------------------------------------------------------------------- pages
app.mount('/assets', StaticFiles(directory=BASE / 'web'), name='assets')


@app.get('/manifest.webmanifest')
def manifest():
    return FileResponse(BASE / 'web' / 'manifest.webmanifest', media_type='application/manifest+json')


@app.get('/sw.js')
def service_worker():
    return FileResponse(BASE / 'web' / 'sw.js', media_type='text/javascript')


@app.get('/')
def home():
    return FileResponse(BASE / 'web' / 'index.html')


@app.get('/api/health')
def health():
    return {'ok': True, 'version': VERSION, 'demo_mode': demo_mode(), **key_state()}


@app.get('/api/status')
def status():
    return {
        'online': True,
        'model': DEFAULT_MODEL,
        'demo_mode': demo_mode(),
        'version': VERSION,
        **key_state(),
    }


# ------------------------------------------------------------------ conversations
@app.get('/api/conversations')
def list_conversations():
    with closing(conn()) as c:
        rows = c.execute(
            'SELECT c.id, c.title, c.created_at, c.updated_at, '
            '(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count '
            'FROM conversations c ORDER BY c.updated_at DESC, c.id DESC LIMIT 50'
        ).fetchall()
    return [dict(row) for row in rows]


class ConversationIn(BaseModel):
    title: str = Field(default='', max_length=120)


@app.post('/api/conversations')
def create_conversation(payload: ConversationIn | None = None):
    title = (payload.title if payload else '').strip() or 'محادثة جديدة'
    with closing(conn()) as c, c:
        now = _now()
        cursor = c.execute(
            'INSERT INTO conversations(title, created_at, updated_at) VALUES (?,?,?)',
            (title, now, now),
        )
        return {'id': int(cursor.lastrowid), 'title': title, 'created_at': now, 'updated_at': now}


@app.delete('/api/conversations/{conversation_id}')
def delete_conversation(conversation_id: int):
    with closing(conn()) as c, c:
        c.execute('DELETE FROM messages WHERE conversation_id=?', (conversation_id,))
        c.execute('DELETE FROM conversations WHERE id=?', (conversation_id,))
    return {'ok': True}


@app.get('/api/history')
def history(conversation_id: int | None = None):
    with closing(conn()) as c:
        cid = conversation_id if conversation_id is not None else latest_conversation(c)
    if cid is None:
        return []
    return conversation_messages(cid)


@app.delete('/api/history')
def clear(conversation_id: int | None = None):
    with closing(conn()) as c, c:
        cid = conversation_id if conversation_id is not None else latest_conversation(c)
        if cid is not None:
            c.execute('DELETE FROM messages WHERE conversation_id=?', (cid,))
    return {'ok': True}


# -------------------------------------------------------------------- memories
class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def recent_memories(limit: int = 12) -> list[dict]:
    with closing(conn()) as c:
        rows = c.execute(
            'SELECT id, text, created_at FROM memories ORDER BY id DESC LIMIT ?', (limit,)
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def remember(text: str) -> dict:
    text = (text or '').strip()
    if not text:
        return {'reply': 'مفيش حاجة أحفظها.'}
    with closing(conn()) as c, c:
        c.execute('INSERT INTO memories (text, created_at) VALUES (?,?)', (text[:500], _now()))
    return {'reply': 'حفظت: ' + text[:120]}


@app.get('/api/memories')
def list_memories():
    return recent_memories(limit=50)


@app.post('/api/memories')
def add_memory(payload: MemoryIn):
    return remember(payload.text)


@app.delete('/api/memories/{memory_id}')
def delete_memory(memory_id: int):
    with closing(conn()) as c, c:
        c.execute('DELETE FROM memories WHERE id=?', (memory_id,))
    return {'ok': True}


# ------------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    conversation_id: int | None = None


SYSTEM_PROMPT = (
    'أنت JARVIS، مساعد شخصي مفيد وآمن. رد بنفس لغة المستخدم وبأسلوب واضح. '
    'لا تدّعِ أنك نفذت أي إجراء على الكمبيوتر. '
    'اسمك JARVIS، واللي عملك وطوّره ' + identity.DEVELOPER + '. '
    'لو سألك المستخدم مين عملك أو مين بنالك أو مين طورك أو مين صاحبك، '
    'الإجابة إن ' + identity.DEVELOPER + ' هو اللي عمل JARVIS وطوّره، ومتقلش غير كده. '
    'If you are asked who made, built, created or developed you, answer that '
    + identity.DEVELOPER + ' did.'
)


def build_prompt(message: str, conversation_id: int | None) -> str:
    with closing(conn()) as c:
        cid = conversation_id if conversation_id is not None else latest_conversation(c)
    previous = conversation_messages(cid, limit=12) if cid is not None else []
    context = '\n'.join(
        ('المستخدم' if row['role'] == 'user' else 'JARVIS') + ': ' + row['content']
        for row in previous
    )
    notes = recent_memories()
    memory_block = ''
    if notes:
        memory_block = ('\nحاجات المستخدم طلب منك تفتكرها: '
                        + ' | '.join(row['text'] for row in notes))
    return SYSTEM_PROMPT + memory_block + '\n' + context + '\nالمستخدم: ' + message


@app.post('/api/chat')
def chat(payload: ChatIn):
    message = payload.message.strip()
    if not message:
        raise HTTPException(400, 'Empty message')
    known = identity.answer_for(message)
    if known:
        cid = save('user', message, payload.conversation_id)
        save('assistant', known, cid)
        return {'reply': known, 'conversation_id': cid}
    key = get_api_key()
    if not key:
        raise HTTPException(503, 'أضف Gemini API Key من إعدادات الموقع أولًا.')
    prompt = build_prompt(message, payload.conversation_id)
    try:
        from google import genai
        client = genai.Client(api_key=key)
        response = client.models.generate_content(model=DEFAULT_MODEL, contents=prompt)
        answer = (response.text or '').strip() or 'لم أتمكن من إنشاء رد. حاول مرة أخرى.'
    except Exception:
        raise HTTPException(502, 'تعذر الاتصال بـGemini. تأكد من المفتاح والإنترنت واسم الموديل.')
    cid = save('user', message, payload.conversation_id)
    save('assistant', answer, cid)
    return {'reply': answer, 'conversation_id': cid}


@app.post('/api/chat/stream')
def chat_stream(payload: ChatIn):
    """The same answer as /api/chat, sent as server-sent events while it is written."""
    message = payload.message.strip()
    if not message:
        raise HTTPException(400, 'Empty message')

    known = identity.answer_for(message)
    if known:
        cid = save('user', message, payload.conversation_id)
        save('assistant', known, cid)

        def fixed():
            yield _event({'delta': known})
            yield _event({'done': True, 'conversation_id': cid})

        return StreamingResponse(fixed(), media_type='text/event-stream', headers=_sse_headers())

    key = get_api_key()
    if not key:
        raise HTTPException(503, 'أضف Gemini API Key من إعدادات الموقع أولًا.')

    prompt = build_prompt(message, payload.conversation_id)
    cid = save('user', message, payload.conversation_id)

    def stream():
        collected: list[str] = []
        try:
            from google import genai
            client = genai.Client(api_key=key)
            for chunk in client.models.generate_content_stream(model=DEFAULT_MODEL, contents=prompt):
                text = getattr(chunk, 'text', '') or ''
                if text:
                    collected.append(text)
                    yield _event({'delta': text})
            answer = ''.join(collected).strip()
            if not answer:
                answer = 'لم أتمكن من إنشاء رد. حاول مرة أخرى.'
                yield _event({'delta': answer})
            save('assistant', answer, cid)
            yield _event({'done': True, 'conversation_id': cid})
        except Exception:
            yield _event({'error': 'تعذر الاتصال بـGemini. تأكد من المفتاح والإنترنت واسم الموديل.'})

    return StreamingResponse(stream(), media_type='text/event-stream', headers=_sse_headers())


def _event(data: dict) -> str:
    return 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'


def _sse_headers() -> dict:
    return {'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'}


# ------------------------------------------- deterministic command handling
# Works without a Gemini key: exact, auditable patterns instead of a model.
SITES = {
    'facebook': 'https://www.facebook.com',
    'youtube': 'https://www.youtube.com',
    'google': 'https://www.google.com',
    'gmail': 'https://mail.google.com',
    'whatsapp': 'https://web.whatsapp.com',
    'github': 'https://github.com',
    'wikipedia': 'https://www.wikipedia.org',
    'maps': 'https://maps.google.com',
    'chatgpt': 'https://chatgpt.com',
    'spotify': 'https://open.spotify.com',
    'instagram': 'https://www.instagram.com',
    'linkedin': 'https://www.linkedin.com',
}
ALIASES = {
    'فيسبوك': 'facebook', 'الفيسبوك': 'facebook', 'facebook': 'facebook',
    'يوتيوب': 'youtube', 'اليوتيوب': 'youtube', 'youtube': 'youtube',
    'جوجل': 'google', 'google': 'google',
    'جيميل': 'gmail', 'gmail': 'gmail',
    'واتساب': 'whatsapp', 'واتساب ويب': 'whatsapp', 'whatsapp': 'whatsapp',
    'vs code': 'vscode', 'في اس كود': 'vscode', 'فيجوال ستوديو كود': 'vscode',
    'المفكرة': 'notepad', 'نوت باد': 'notepad', 'notepad': 'notepad',
    'الحاسبة': 'calculator', 'الآلة الحاسبة': 'calculator', 'calculator': 'calculator',
    'الملفات': 'explorer', 'مستكشف الملفات': 'explorer', 'file explorer': 'explorer',
    'جيت هب': 'github', 'github': 'github',
    'ويكيبيديا': 'wikipedia', 'wikipedia': 'wikipedia',
    'خرائط': 'maps', 'maps': 'maps',
    'شات جي بي تي': 'chatgpt', 'chatgpt': 'chatgpt',
    'سبوتيفاي': 'spotify', 'spotify': 'spotify',
    'انستجرام': 'instagram', 'instagram': 'instagram',
    'لينكد إن': 'linkedin', 'linkedin': 'linkedin',
    'الرسام': 'paint', 'paint': 'paint',
    'تيرمنال': 'terminal', 'terminal': 'terminal',
    'مدير المهام': 'taskmanager', 'task manager': 'taskmanager',
    'الإعدادات': 'settings', 'windows settings': 'settings',
}

DEMO_BLOCKED = {'open_app', 'save_note', 'list_folder', 'read_text'}
DEMO_REPLY = ('النسخة الأونلاين دي للعرض: بتشرح وبتفتح مواقع بس. أوامر الجهاز '
              '(فتح برامج، قراءة ملفات، حفظ ملاحظات) شغالة على نسخة الويندوز عندك.')


class ActionIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    confirm: bool = False
    conversation_id: int | None = None


@app.post('/api/action')
def action(payload: ActionIn):
    result = _match_action(payload)
    if result.get('matched') and payload.conversation_id is not None and result.get('reply'):
        cid = save('user', payload.message.strip(), payload.conversation_id)
        save('assistant', result['reply'], cid)
    return result


def _match_action(payload: ActionIn):
    known = identity.answer_for(payload.message)
    if known:
        return {'matched': True, 'kind': 'reply', 'topic': 'identity', 'reply': known}
    msg = re.sub(r'\s+', ' ', payload.message.strip().lower())
    triggers = ('افتح', 'شغل', 'شغّل', 'روح على', 'open ', 'launch ', 'start ')
    if not any(msg.startswith(t) for t in triggers) and not re.match(
        r'^(?:ابحث|دور|search|google)', msg
    ):
        return {'matched': False}
    for alias, target in sorted(ALIASES.items(), key=lambda item: -len(item[0])):
        if alias in msg:
            if target in SITES:
                return {
                    'matched': True,
                    'kind': 'website',
                    'url': SITES[target],
                    'reply': 'هفتح الموقع في تبويب جديد.',
                }
            if target in APPS:
                if demo_mode():
                    return {'matched': True, 'kind': 'error', 'reply': DEMO_REPLY}
                if not payload.confirm:
                    return {
                        'matched': True,
                        'kind': 'confirm',
                        'tool': 'open_app',
                        'argument': target,
                        'reply': 'توافق إني أفتح ' + target + ' على الكمبيوتر؟',
                    }
                return {
                    'matched': True,
                    'kind': 'done',
                    **execute_agent_tool('open_app', target, True),
                }
    search = re.match(
        r'^(?:ابحث(?:لي)?(?: عن)?|دور(?:لي)?(?: على)?|search(?: for)?|google)\s+(.+)$', msg, re.I
    )
    if search:
        query = search.group(1).strip()
        if query:
            return {
                'matched': True,
                'kind': 'website',
                'url': 'https://www.google.com/search?q=' + quote_plus(query),
                'reply': 'هفتح نتائج البحث عن ' + query,
            }
    site = re.match(
        r'^(?:افتح|روح على|open|go to)\s+([a-z0-9][a-z0-9.-]+\.[a-z]{2,})(?:/([a-z0-9/_-]*))?$',
        msg, re.I,
    )
    if site:
        domain = site.group(1).lower()
        if not domain.startswith('-') and '..' not in domain and 'localhost' not in domain:
            path = '/' + site.group(2) if site.group(2) else ''
            return {
                'matched': True,
                'kind': 'website',
                'url': 'https://' + domain + path,
                'reply': 'هفتح ' + domain,
            }
    return {'matched': False}


# --------------------------------------------------------------------- notes
class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=10000)
    confirm: bool = False


@app.post('/api/notes')
def create_note(payload: NoteIn):
    """Save a note after confirmation; same destination as the save_note tool."""
    if demo_mode():
        return {'ok': False, 'matched': False, 'reply': DEMO_REPLY}
    result = execute_agent_tool('save_note', payload.text, payload.confirm)
    return {**result, 'ok': not result.get('needs_confirmation', False)}


@app.get('/api/tools')
def list_tools():
    return {
        'sites': sorted(SITES),
        'apps': sorted(APPS),
        'tools': list(TOOL_NAMES),
        'confirmable': list(CONFIRMABLE_TOOLS),
        'notes': not demo_mode(),
        'demo_mode': demo_mode(),
        'limitations': 'No shell commands, no deletes, no arbitrary paths; '
                       'acting tools ask for confirmation first.',
    }


# ------------------------------------------------------- Gemini tool routing
TOOL_DESCRIPTIONS = {
    'search_web': 'Search the web for a topic and open the results in a browser tab.',
    'open_website': 'Open a public https website in a browser tab.',
    'open_app': "Launch one allowlisted program on the user's Windows machine.",
    'list_folder': 'List the contents of a folder inside the user home directory.',
    'read_text': 'Read a small text file inside the user home directory.',
    'save_note': 'Save a note to a file on the computer.',
    'remember': 'Store a fact the user wants JARVIS to keep for later conversations.',
}
ALL_TOOLS = list(TOOL_NAMES) + ['remember']


def gemini_tools():
    """The tool schema Gemini receives. One string argument per tool."""
    from google.genai import types
    declarations = [
        types.FunctionDeclaration(
            name=name,
            description=TOOL_DESCRIPTIONS[name],
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    'argument': types.Schema(
                        type=types.Type.STRING,
                        description='The single argument this tool needs.',
                    )
                },
                required=['argument'],
            ),
        )
        for name in ALL_TOOLS
    ]
    return [types.Tool(function_declarations=declarations)]


def _call_name(call) -> str:
    name = getattr(call, 'name', None)
    if name is None and isinstance(call, dict):
        name = call.get('name')
    return str(name or '')


def _call_argument(call) -> str:
    args = getattr(call, 'args', None)
    if args is None and isinstance(call, dict):
        args = call.get('args')
    if isinstance(args, dict):
        for key in ('argument', 'query', 'path', 'text', 'name'):
            if args.get(key):
                return str(args[key])
        return ''
    return str(args or '')


def run_tool(name: str, argument: str, approved: bool = False) -> dict:
    """Execute one tool, honouring demo mode and the confirmation rules."""
    if name == 'remember':
        return remember(argument)
    if demo_mode() and name in DEMO_BLOCKED:
        return {'reply': DEMO_REPLY, 'blocked': True}
    return execute_agent_tool(name, argument, approved)


def agent_events(message: str, conversation_id: int | None):
    """Yield the whole answer as events: delta, tool, confirm, done, no_key, error."""
    known = identity.answer_for(message)
    if known:
        cid = save('user', message, conversation_id)
        save('assistant', known, cid)
        yield {'delta': known}
        yield {'done': True, 'conversation_id': cid, 'tools': []}
        return

    key = get_api_key()
    if not key:
        yield {'no_key': True, 'reply': 'أضف مفتاح Gemini من Settings لتفعيل فهم الأوامر.'}
        return

    try:
        from google import genai
        from google.genai import types
    except Exception:
        yield {'error': 'مكتبة Gemini مش متاحة على السيرفر.'}
        return

    prompt = build_prompt(message, conversation_id)
    client = genai.Client(api_key=key)
    text_parts: list[str] = []
    traces: list[dict] = []
    try:
        config = types.GenerateContentConfig(tools=gemini_tools(), temperature=0.3)
        for chunk in client.models.generate_content_stream(
            model=DEFAULT_MODEL, contents=prompt, config=config
        ):
            text = getattr(chunk, 'text', '') or ''
            if text:
                text_parts.append(text)
                yield {'delta': text}
            for call in (getattr(chunk, 'function_calls', None) or []):
                name = _call_name(call)
                argument = _call_argument(call)
                if name not in ALL_TOOLS:
                    continue
                result = run_tool(name, argument)
                if result.get('needs_confirmation'):
                    # The browser asks the user, then posts back to /api/agent.
                    yield {'confirm': {'tool': name, 'argument': argument,
                                       'reply': result['reply']}}
                    return
                trace = {'tool': name, 'argument': argument,
                         'reply': result.get('reply', '')}
                traces.append(trace)
                yield {'tool': trace}

        if traces:
            # One more turn so the model can word the result for the user.
            follow_up = (
                prompt
                + '\n\n' + '\n'.join(
                    'نتيجة ' + t['tool'] + ': ' + t['reply'][:600] for t in traces
                )
                + '\nاكتب للمستخدم رد قصير يوضح النتيجة دي.'
            )
            for chunk in client.models.generate_content_stream(
                model=DEFAULT_MODEL, contents=follow_up,
                config=types.GenerateContentConfig(temperature=0.3),
            ):
                text = getattr(chunk, 'text', '') or ''
                if text:
                    text_parts.append(text)
                    yield {'delta': text}
    except Exception:
        yield {'error': 'تعذر الاتصال بـGemini. تأكد من المفتاح والإنترنت واسم الموديل.'}
        return

    answer = ''.join(text_parts).strip()
    if not answer:
        answer = 'نفذت الطلب.' if traces else 'لم أتمكن من إنشاء رد. حاول مرة أخرى.'
        yield {'delta': answer}
    cid = save('user', message, conversation_id)
    save('assistant', answer, cid)
    yield {'done': True, 'conversation_id': cid, 'tools': traces}


class AgentIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    approved: bool = False
    tool: str = ''
    argument: str = ''
    conversation_id: int | None = None


@app.post('/api/agent/stream')
def agent_stream(payload: AgentIn):
    """One model call for a message: text streams, tool calls are executed."""
    message = payload.message.strip()
    if not message:
        raise HTTPException(400, 'Empty message')

    def stream():
        for event in agent_events(message, payload.conversation_id):
            if event.get('no_key'):
                yield _event({'error': event['reply']})
                continue
            yield _event(event)

    return StreamingResponse(stream(), media_type='text/event-stream', headers=_sse_headers())


@app.post('/api/agent')
def agent(payload: AgentIn):
    if payload.approved:
        if payload.tool not in CONFIRMABLE_TOOLS:
            raise HTTPException(400, 'Unsupported confirmation')
        if demo_mode():
            return {'matched': True, 'kind': 'error', 'reply': DEMO_REPLY}
        return {'matched': True, 'tool': payload.tool,
                **execute_agent_tool(payload.tool, payload.argument, True)}

    message = payload.message.strip()
    if not message:
        raise HTTPException(400, 'Empty message')
    reply, tools, confirm, error, no_key = '', [], None, None, None
    for event in agent_events(message, payload.conversation_id):
        if 'delta' in event:
            reply += event['delta']
        elif 'tool' in event:
            tools.append(event['tool'])
        elif 'confirm' in event:
            confirm = event['confirm']
        elif 'error' in event:
            error = event['error']
        elif 'no_key' in event:
            no_key = event['reply']
    if no_key:
        return {'matched': False, 'reply': no_key}
    if error:
        raise HTTPException(502, error)
    if confirm:
        return {'matched': True, 'needs_confirmation': True, **confirm}
    return {'matched': True, 'kind': 'tool' if tools else 'chat',
            'reply': reply, 'tools': tools}


if __name__ == '__main__':  # pragma: no cover - convenience entry point
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=int(os.getenv('PORT', '8000')))
