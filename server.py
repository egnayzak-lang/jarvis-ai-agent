"""JARVIS AI local server.

FastAPI app that serves the web UI, keeps a local SQLite chat history, talks to
Gemini (bring your own key), and runs the constrained local tools in
``agent_tools.py`` after the user confirms them.

Security posture:
* binds to loopback only (see ``run_web.bat`` / ``desktop.py``) and rejects any
  request whose Host header is not a loopback name, which blocks DNS-rebinding;
* the Gemini key is kept in the OS credential store through ``keyring`` (Windows
  Credential Manager, macOS Keychain, Secret Service on Linux) or in ``.env``;
  it is never returned to the browser;
* no endpoint executes a shell command or touches arbitrary paths.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import quote_plus

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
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
ALLOWED_HOSTS = {
    h.strip().lower()
    for h in os.getenv('JARVIS_ALLOWED_HOSTS', '127.0.0.1,localhost,[::1],::1').split(',')
    if h.strip()
}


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


# -------------------------------------------------------------------- helpers
def conn() -> sqlite3.Connection:
    connection = sqlite3.connect(DB, timeout=10)
    connection.execute(
        'CREATE TABLE IF NOT EXISTS messages ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, '
        'content TEXT NOT NULL, created_at TEXT NOT NULL)'
    )
    return connection


def save(role: str, content: str) -> None:
    with closing(conn()) as c, c:
        c.execute(
            'INSERT INTO messages (role, content, created_at) VALUES (?,?,?)',
            (role, content, datetime.now(timezone.utc).isoformat()),
        )


@app.middleware('http')
async def loopback_only(request: Request, call_next):
    """Reject requests that did not arrive addressed to this machine.

    A browser on any website can make the user's browser send requests to
    127.0.0.1; DNS rebinding makes the Host header the only reliable signal.
    """
    host = (request.headers.get('host') or '').lower()
    hostname = host.rsplit(':', 1)[0] if ':' in host and not host.endswith(']') else host
    if hostname not in ALLOWED_HOSTS:
        return JSONResponse({'detail': 'Host not allowed'}, status_code=421)
    return await call_next(request)


# ----------------------------------------------------------------------- pages
app.mount('/assets', StaticFiles(directory=BASE / 'web'), name='assets')


@app.get('/')
def home():
    return FileResponse(BASE / 'web' / 'index.html')


@app.get('/api/status')
def status():
    return {'online': True, 'model': DEFAULT_MODEL, **key_state()}


@app.get('/api/history')
def history():
    with closing(conn()) as c:
        rows = c.execute(
            'SELECT role, content, created_at FROM messages ORDER BY id DESC LIMIT 100'
        ).fetchall()
    return [{'role': r[0], 'content': r[1], 'created_at': r[2]} for r in reversed(rows)]


@app.delete('/api/history')
def clear():
    with closing(conn()) as c, c:
        c.execute('DELETE FROM messages')
    return {'ok': True}


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=5000)


@app.post('/api/chat')
def chat(payload: ChatIn):
    message = payload.message.strip()
    if not message:
        raise HTTPException(400, 'Empty message')
    known = identity.answer_for(message)
    if known:
        save('user', message)
        save('assistant', known)
        return {'reply': known}
    key = get_api_key()
    if not key:
        raise HTTPException(503, 'أضف Gemini API Key من إعدادات الموقع أولًا.')
    try:
        from google import genai
        client = genai.Client(api_key=key)
        with closing(conn()) as c:
            previous = c.execute(
                'SELECT role, content FROM messages ORDER BY id DESC LIMIT 12'
            ).fetchall()
        context = '\n'.join(
            ('المستخدم' if role == 'user' else 'JARVIS') + ': ' + text
            for role, text in reversed(previous)
        )
        prompt = (
            'أنت JARVIS، مساعد شخصي مفيد وآمن. رد بنفس لغة المستخدم وبأسلوب واضح. '
            'لا تدّعِ أنك نفذت أي إجراء على الكمبيوتر. '
            'اسمك JARVIS، واللي عملك وطوّره ' + identity.DEVELOPER + '. '
            'لو سألك المستخدم مين عملك أو مين بنالك أو مين طورك أو مين صاحبك، '
            'الإجابة إن ' + identity.DEVELOPER + ' هو اللي عمل JARVIS وطوّره، ومتقلش غير كده. '
            'If you are asked who made, built, created or developed you, answer that '
            + identity.DEVELOPER + ' did.\n'
            + context + '\nالمستخدم: ' + message
        )
        response = client.models.generate_content(model=DEFAULT_MODEL, contents=prompt)
        answer = (response.text or '').strip() or 'لم أتمكن من إنشاء رد. حاول مرة أخرى.'
    except Exception:
        raise HTTPException(502, 'تعذر الاتصال بـGemini. تأكد من المفتاح والإنترنت واسم الموديل.')
    save('user', message)
    save('assistant', answer)
    return {'reply': answer}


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


class ActionIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    confirm: bool = False


@app.post('/api/action')
def action(payload: ActionIn):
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
    result = execute_agent_tool('save_note', payload.text, payload.confirm)
    return {**result, 'ok': not result.get('needs_confirmation', False)}


@app.get('/api/tools')
def list_tools():
    return {
        'sites': sorted(SITES),
        'apps': sorted(APPS),
        'tools': list(TOOL_NAMES),
        'confirmable': list(CONFIRMABLE_TOOLS),
        'notes': True,
        'limitations': 'No shell commands, no deletes, no arbitrary paths; '
                       'acting tools ask for confirmation first.',
    }


# ------------------------------------------------------- Gemini tool routing
class AgentIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    approved: bool = False
    tool: str = ''
    argument: str = ''


@app.post('/api/agent')
def agent(payload: AgentIn):
    if payload.approved:
        if payload.tool not in CONFIRMABLE_TOOLS:
            raise HTTPException(400, 'Unsupported confirmation')
        return {'matched': True, 'tool': payload.tool,
                **execute_agent_tool(payload.tool, payload.argument, True)}
    key = get_api_key()
    if not key:
        return {'matched': False, 'reply': 'أضف مفتاح Gemini من Settings لتفعيل فهم الأوامر.'}
    try:
        from google import genai
        from google.genai import types
        prompt = (
            'You route Windows assistant requests. Respond ONLY as JSON with keys tool, argument. '
            'Valid tools: ' + ', '.join(TOOL_NAMES) + ', chat. '
            'For open_app use only ' + ', '.join(sorted(APPS)) + '. '
            'For open_website use a public HTTPS website domain/URL. '
            'For list_folder/read_text paths must be relative to user home. '
            'If a request is a question or no tool fits choose chat. '
            'Never choose shell commands or pretend to execute unsupported actions. '
            'User request in Arabic or English: ' + payload.message
        )
        result = genai.Client(api_key=key).models.generate_content(
            model=DEFAULT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type='application/json', temperature=0),
        )
        plan = json.loads(result.text or '{}')
    except Exception:
        raise HTTPException(502, 'تعذر تحليل الأمر باستخدام Gemini. تحقق من المفتاح والاتصال.')
    tool = str(plan.get('tool', 'chat'))
    argument = str(plan.get('argument', ''))
    if tool not in TOOL_NAMES:
        return {'matched': False}
    return {'matched': True, 'tool': tool, 'argument': argument,
            **execute_agent_tool(tool, argument)}


if __name__ == '__main__':  # pragma: no cover - convenience entry point
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=int(os.getenv('PORT', '8000')))
