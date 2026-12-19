"""Constrained local actions for JARVIS. No shell, no arbitrary code, no deletes.

Every function here answers with a small dict the web UI can show directly:
``{'reply': <Arabic text>}`` plus, where useful, ``url`` (open in a browser tab)
or ``needs_confirmation`` (the action only runs after the user approves).

Security rules enforced in this file:
* only the allowlisted executables in ``APPS`` can be launched, by name, never by path;
* files are read or listed only under the user's home directory, after resolving
  symlinks, and only with the extensions in ``TEXT_EXTENSIONS``;
* only public HTTPS addresses can be opened (no loopback, private, link-local,
  reserved or single-label hosts);
* nothing here executes a shell command or deletes anything.
"""

from __future__ import annotations

import ipaddress
import pathlib
import re
import subprocess
import sys
from datetime import datetime
from urllib.parse import quote_plus, urlparse

# Allowlisted programs: display name -> argv list. argv[0] is resolved by the OS
# through PATH, so a value can never smuggle arguments or a path into the call.
APPS = {
    'vscode': ['code'],
    'notepad': ['notepad.exe'],
    'calculator': ['calc.exe'],
    'explorer': ['explorer.exe'],
    'paint': ['mspaint.exe'],
    'terminal': ['wt.exe'],
    'taskmanager': ['taskmgr.exe'],
    'settings': ['control.exe'],
}

# What people and models actually say, mapped onto the keys above. Without this
# the model asks for "code" (the executable) and the allowlist refuses it.
APP_ALIASES = {
    'code': 'vscode', 'vscode': 'vscode', 'visualstudiocode': 'vscode', 'vs': 'vscode',
    'كود': 'vscode', 'فياسكود': 'vscode',
    'notepad': 'notepad', 'notepad.exe': 'notepad', 'مفكرة': 'notepad', 'المفكرة': 'notepad',
    'calc': 'calculator', 'calc.exe': 'calculator', 'calculator': 'calculator',
    'الحاسبة': 'calculator', 'الآلةالحاسبة': 'calculator', 'آلةحاسبة': 'calculator',
    'explorer': 'explorer', 'explorer.exe': 'explorer', 'files': 'explorer',
    'مستكشفالملفات': 'explorer', 'الملفات': 'explorer',
    'paint': 'paint', 'mspaint': 'paint', 'mspaint.exe': 'paint', 'الرسام': 'paint',
    'terminal': 'terminal', 'wt': 'terminal', 'wt.exe': 'terminal', 'cmd': 'terminal',
    'powershell': 'terminal', 'الطرفية': 'terminal', 'التيرمنال': 'terminal',
    'taskmanager': 'taskmanager', 'taskmgr': 'taskmanager', 'taskmgr.exe': 'taskmanager',
    'مديرالمهام': 'taskmanager',
    'settings': 'settings', 'control': 'settings', 'control.exe': 'settings',
    'الإعدادات': 'settings', 'اعدادات': 'settings',
}


def app_key(argument: str) -> str:
    """Normalise what was asked for into an APPS key, or '' if it is not allowed."""
    raw = str(argument or '').strip().lower()
    for strip in (' ', '\u200f', '\u200e'):
        raw = raw.replace(strip, '')
    if raw in APPS:
        return raw
    if raw in APP_ALIASES:
        return APP_ALIASES[raw]
    if raw.endswith('.exe') and raw[:-4] in APP_ALIASES:
        return APP_ALIASES[raw[:-4]]
    return ''

TEXT_EXTENSIONS = ('.txt', '.py', '.md', '.json', '.csv', '.log', '.ini', '.yml', '.yaml')
MAX_READ_BYTES = 100_000
MAX_LISTED_ENTRIES = 40
MAX_NOTE_CHARS = 5000
HOME = pathlib.Path.home().resolve()

# Hostnames that must never be opened even though they contain a dot.
BLOCKED_HOSTNAMES = ('localhost', 'localhost.localdomain', 'ip6-localhost', 'broadcasthost')
BLOCKED_SUFFIXES = ('.localhost', '.local', '.internal', '.home.arpa', '.test', '.invalid', '.example')


def _friendly_os_error(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return 'مفيش صلاحية للوصول للمسار ده.'
    if isinstance(exc, FileNotFoundError):
        return 'المسار ده مش موجود.'
    return 'تعذر الوصول للمسار.'


def _host_is_public(hostname: str) -> bool:
    """True only for a public DNS name or a public IP literal."""
    host = (hostname or '').strip().strip('[]').lower().rstrip('.')
    if not host or host in BLOCKED_HOSTNAMES:
        return False
    if any(host.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        return False
    # IP literal (IPv4 or IPv6): must be globally routable.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return bool(
            ip.is_global
            and not ip.is_private
            and not ip.is_loopback
            and not ip.is_link_local
            and not ip.is_multicast
            and not ip.is_reserved
            and not ip.is_unspecified
        )
    # DNS name: needs at least one dot and no whitespace/control characters.
    if '.' not in host or re.search(r'[\s/\\@?#]', host):
        return False
    labels = host.split('.')
    if any(not label or label.startswith('-') or label.endswith('-') for label in labels):
        return False
    return True


def safe_https_url(raw: str) -> str | None:
    """Return a normalised https URL, or None when it is not a public https address."""
    candidate = (raw or '').strip()
    if not candidate:
        return None
    if '://' not in candidate:
        candidate = 'https://' + candidate
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None
    if parsed.scheme != 'https':
        return None
    if parsed.username or parsed.password:
        return None
    try:
        if parsed.port is not None:
            return None
    except ValueError:
        return None
    if not parsed.hostname or not _host_is_public(parsed.hostname):
        return None
    return parsed.geturl()


def _resolve_in_home(argument: str) -> pathlib.Path | None:
    """Resolve a user-supplied path against HOME and reject anything outside it."""
    raw = (argument or '').strip().strip('"').strip("'")
    try:
        target = (HOME / raw).resolve() if raw else HOME
    except (OSError, RuntimeError):
        return None
    try:
        inside = target.is_relative_to(HOME)
    except AttributeError:  # Python < 3.9 safety net
        inside = HOME == target or HOME in target.parents
    return target if inside else None


def execute(tool: str, argument: str = '', approved: bool = False) -> dict:
    """Run one allowlisted tool and return a reply the UI can render."""
    arg = str(argument or '').strip()

    if tool == 'search_web':
        if not arg:
            return {'reply': 'حدد موضوع البحث.'}
        return {
            'reply': 'فتحت البحث في المتصفح.',
            'url': 'https://www.google.com/search?q=' + quote_plus(arg[:250]),
        }

    if tool == 'open_website':
        url = safe_https_url(arg)
        if not url:
            return {'reply': 'العنوان غير مسموح. المسموح مواقع HTTPS عامة فقط.'}
        return {'reply': 'فتحت الموقع.', 'url': url}

    if tool == 'open_app':
        name = app_key(arg)
        if not name:
            return {'reply': 'البرنامج غير مدعوم حاليًا: ' + (arg or '(فاضي)')
                             + '. المسموح: ' + ', '.join(sorted(APPS))}
        if not approved:
            return {'reply': 'هل تسمح بفتح ' + name + ' على جهازك؟', 'needs_confirmation': True}
        if sys.platform != 'win32':
            return {'reply': 'تشغيل البرامج متاح على Windows فقط.'}
        try:
            subprocess.Popen(APPS[name], shell=False, close_fds=True)
        except (OSError, ValueError):
            return {'reply': 'تعذر تشغيل ' + name + '؛ تأكد أنه مثبت.'}
        return {'reply': 'تم إرسال أمر فتح ' + name + '.'}

    if tool == 'list_folder':
        target = _resolve_in_home(arg)
        if target is None:
            return {'reply': 'المسار لازم يكون داخل مجلد المستخدم.'}
        if not target.is_dir():
            return {'reply': 'المجلد مش موجود: ' + (arg or '(فاضي)')}
        try:
            entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as exc:
            return {'reply': _friendly_os_error(exc)}
        shown = entries[:MAX_LISTED_ENTRIES]
        lines = []
        for path in shown:
            try:
                is_dir = path.is_dir()
            except OSError:
                is_dir = False
            lines.append(('📁 ' if is_dir else '📄 ') + path.name)
        reply = 'محتويات المجلد:\n' + ('\n'.join(lines) if lines else '(فاضي)')
        if len(entries) > len(shown):
            reply += '\n… و' + str(len(entries) - len(shown)) + ' عنصر تاني.'
        return {'reply': reply}

    if tool == 'read_text':
        target = _resolve_in_home(arg)
        if target is None:
            return {'reply': 'المسار غير مسموح. لازم يكون داخل مجلد المستخدم.'}
        if target.suffix.lower() not in TEXT_EXTENSIONS:
            return {'reply': 'نوع الملف غير مسموح للقراءة.'}
        try:
            if not target.is_file():
                return {'reply': 'الملف مش موجود أو إنه مش ملف عادي.'}
            if target.stat().st_size > MAX_READ_BYTES:
                return {'reply': 'الملف كبير جدًا (الحد 100 كيلوبايت).'}
            text = target.read_text(encoding='utf-8', errors='replace')
        except OSError as exc:
            return {'reply': _friendly_os_error(exc)}
        return {'reply': text[:6000]}

    if tool == 'save_note':
        if not arg:
            return {'reply': 'الملاحظة فاضية.'}
        if not approved:
            return {'reply': 'هل تسمح بحفظ الملاحظة على الجهاز؟', 'needs_confirmation': True}
        dest = HOME / 'Documents' / 'JARVIS_Notes'
        filename = 'note_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.txt'
        try:
            dest.mkdir(parents=True, exist_ok=True)
            (dest / filename).write_text(arg[:MAX_NOTE_CHARS], encoding='utf-8')
        except OSError as exc:
            return {'reply': _friendly_os_error(exc)}
        return {'reply': 'تم حفظ الملاحظة في ' + str(dest / filename)}

    return {'reply': 'الطلب يحتاج أداة غير متاحة حاليًا.'}


TOOL_NAMES = ('search_web', 'open_website', 'open_app', 'list_folder', 'read_text', 'save_note')
CONFIRMABLE_TOOLS = ('open_app', 'save_note')
