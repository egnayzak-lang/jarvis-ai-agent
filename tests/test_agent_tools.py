"""Every constrained tool, its allowlist, and its guards."""
import sys

import pytest

import agent_tools
from agent_tools import execute


def test_search_web_builds_a_google_query():
    out = execute('search_web', 'تعلم بايثون')
    assert out['url'].startswith('https://www.google.com/search?q=')
    assert '%D8' in out['url'] or '%D8%AA' in out['url'] or 'q=' in out['url']
    assert 'فتحت البحث' in out['reply']


def test_search_web_without_a_topic():
    assert 'حدد موضوع البحث' in execute('search_web', '  ')['reply']


@pytest.mark.parametrize('url', [
    'example.com',
    'https://example.com/docs?x=1',
    'https://sub.example.co.uk/a/b',
])
def test_open_website_accepts_public_https(url):
    out = execute('open_website', url)
    assert out['url'].startswith('https://example.com') or 'sub.example.co.uk' in out['url']


@pytest.mark.parametrize('url', [
    'http://example.com',              # plain http
    'file:///etc/passwd',              # local file scheme
    'javascript:alert(1)',
    'https://localhost/admin',         # loopback name
    'https://foo.localhost/',
    'https://127.0.0.1:8000/',         # loopback address
    'https://0.0.0.0/',
    'https://[::1]/',
    'https://192.168.1.10/router',     # private
    'https://10.0.0.5/',
    'https://169.254.169.254/latest/meta-data/',  # link-local metadata
    'https://user:pass@example.com/',  # credentials in the URL
    'https://example.com:8443/',       # non-standard port
    'https://intranet/',               # single label
    'https://example.com@evil.tld',    # userinfo trick
])
def test_open_website_rejects_unsafe_addresses(url):
    out = execute('open_website', url)
    assert 'url' not in out
    assert 'غير مسموح' in out['reply']


def test_open_app_allowlist_rejects_anything_else():
    out = execute('open_app', 'powershell -c calc', approved=True)
    assert 'url' not in out and 'غير مدعوم' in out['reply']


def test_open_app_needs_confirmation_before_running(monkeypatch):
    called = []
    monkeypatch.setattr(agent_tools.subprocess, 'Popen', lambda *a, **k: called.append((a, k)))
    out = execute('open_app', 'notepad')
    assert out.get('needs_confirmation') is True
    assert called == []


def test_open_app_on_windows_launches_the_allowlisted_argv(monkeypatch):
    calls = []
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(agent_tools.subprocess, 'Popen', lambda argv, **kw: calls.append((argv, kw)))
    out = execute('open_app', 'notepad', approved=True)
    assert calls and calls[0][0] == ['notepad.exe']
    assert calls[0][1]['shell'] is False
    assert 'تم إرسال أمر فتح' in out['reply']


def test_open_app_outside_windows_says_so(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    out = execute('open_app', 'calculator', approved=True)
    assert 'Windows فقط' in out['reply']


def test_open_app_reports_a_missing_binary(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')

    def boom(*a, **k):
        raise OSError('missing')

    monkeypatch.setattr(agent_tools.subprocess, 'Popen', boom)
    out = execute('open_app', 'paint', approved=True)
    assert 'تعذر تشغيل' in out['reply']


def test_list_folder_lists_home(isolated_home):
    out = execute('list_folder', '')
    assert 'notes.txt' in out['reply']
    assert '📁 project' in out['reply']


def test_list_folder_subdirectory(isolated_home):
    out = execute('list_folder', 'project')
    assert 'app.py' in out['reply']


@pytest.mark.parametrize('path', ['..', '../..', '/etc', '/etc/passwd', '../../../../etc'])
def test_list_folder_blocks_escapes(path):
    out = execute('list_folder', path)
    assert 'داخل مجلد المستخدم' in out['reply'] or 'مش موجود' in out['reply']


def test_list_folder_missing_directory():
    assert 'مش موجود' in execute('list_folder', 'nope')['reply']


def test_read_text_inside_home(isolated_home):
    assert 'hello from the test home' in execute('read_text', 'notes.txt')['reply']


@pytest.mark.parametrize('path', ['../../etc/passwd', '/etc/passwd', '/etc/hosts'])
def test_read_text_blocks_path_traversal(path):
    out = execute('read_text', path)
    assert 'غير مسموح' in out['reply']


def test_read_text_blocks_symlink_escape(isolated_home):
    link = isolated_home / 'escape.txt'
    try:
        link.symlink_to('/etc/hostname')
    except (OSError, NotImplementedError):
        pytest.skip('symlinks unavailable')
    out = execute('read_text', 'escape.txt')
    assert 'غير مسموح' in out['reply']


def test_read_text_blocks_disallowed_extensions(isolated_home):
    (isolated_home / 'id_rsa').write_text('secret', encoding='utf-8')
    (isolated_home / '.env').write_text('GEMINI_API_KEY=x', encoding='utf-8')
    assert 'نوع الملف غير مسموح' in execute('read_text', 'id_rsa')['reply']
    assert 'نوع الملف غير مسموح' in execute('read_text', '.env')['reply']


def test_read_text_blocks_large_files(isolated_home):
    big = isolated_home / 'big.txt'
    big.write_text('x' * 200_000, encoding='utf-8')
    assert 'كبير' in execute('read_text', 'big.txt')['reply']


def test_read_text_missing_file():
    assert 'مش موجود' in execute('read_text', 'ghost.txt')['reply']


def test_save_note_requires_confirmation(isolated_home):
    out = execute('save_note', 'فكرة')
    assert out.get('needs_confirmation') is True
    assert not (isolated_home / 'Documents' / 'JARVIS_Notes').exists()


def test_save_note_writes_the_file(isolated_home):
    out = execute('save_note', 'اشتري لبن', approved=True)
    assert 'تم حفظ الملاحظة' in out['reply']
    written = list((isolated_home / 'Documents' / 'JARVIS_Notes').glob('note_*.txt'))
    assert len(written) == 1
    assert written[0].read_text(encoding='utf-8') == 'اشتري لبن'


def test_save_note_rejects_empty_text():
    assert 'فاضية' in execute('save_note', '   ', approved=True)['reply']


def test_unknown_tool_is_refused():
    assert 'أداة غير متاحة' in execute('run_shell', 'rm -rf /')['reply']
    assert 'أداة غير متاحة' in execute('delete_file', 'notes.txt')['reply']


@pytest.mark.parametrize('spoken,expected', [
    ('code', 'vscode'),
    ('Code.exe', 'vscode'),
    ('VS Code', 'vscode'),
    ('الحاسبة', 'calculator'),
    ('مدير المهام', 'taskmanager'),
    ('الطرفية', 'terminal'),
    ('photoshop', ''),
    ('', ''),
])
def test_app_aliases_resolve_to_allowlisted_keys(spoken, expected):
    assert agent_tools.app_key(spoken) == expected


def test_open_app_accepts_the_executable_name_the_model_says():
    out = execute('open_app', 'code')
    assert out.get('needs_confirmation') is True
    assert 'vscode' in out['reply']


def test_open_app_names_the_allowed_programs_when_it_refuses():
    out = execute('open_app', 'photoshop')
    assert 'غير مدعوم' in out['reply']
    assert 'vscode' in out['reply']
