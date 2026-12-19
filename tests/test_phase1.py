"""Streaming, conversations, the demo guard, the rate limit and /api/health."""
from types import SimpleNamespace

import pytest

import server


# --------------------------------------------------------------- demo mode
@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv('JARVIS_DEMO_MODE', '1')


def test_demo_mode_refuses_to_launch_an_app(client, demo):
    body = client.post('/api/action', json={'message': 'افتح الحاسبة', 'confirm': True}).json()
    assert body['kind'] == 'error'
    assert 'أوامر الجهاز' in body['reply']


def test_demo_mode_still_opens_websites(client, demo):
    body = client.post('/api/action', json={'message': 'افتح يوتيوب'}).json()
    assert body['kind'] == 'website'


def test_demo_mode_refuses_notes(client, demo):
    body = client.post('/api/notes', json={'text': 'x', 'confirm': True}).json()
    assert body['ok'] is False
    assert 'أوامر الجهاز' in body['reply']


def test_demo_mode_refuses_an_approved_tool(client, demo):
    body = client.post('/api/agent', json={
        'message': 'x', 'approved': True, 'tool': 'save_note', 'argument': 'y'
    }).json()
    assert body['kind'] == 'error'


def test_demo_mode_is_reported(client, demo):
    assert client.get('/api/status').json()['demo_mode'] is True
    assert client.get('/api/tools').json()['notes'] is False


def test_local_mode_is_the_default(client):
    assert client.get('/api/status').json()['demo_mode'] is False


# ------------------------------------------------------------- rate limit
def test_rate_limit_returns_429_after_the_quota(client, monkeypatch):
    monkeypatch.setenv('JARVIS_RATE_LIMIT', '3')
    codes = [client.get('/api/status').status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
    assert 'استنى دقيقة' in client.get('/api/status').json()['detail']


def test_rate_limit_does_not_count_static_files(client, monkeypatch):
    monkeypatch.setenv('JARVIS_RATE_LIMIT', '2')
    for _ in range(5):
        assert client.get('/assets/app.js').status_code == 200


# ------------------------------------------------------------ health/status
def test_health_endpoint(client):
    body = client.get('/api/health').json()
    assert body['ok'] is True
    assert body['version'] == server.VERSION
    assert 'ai_configured' in body


# ----------------------------------------------------------- conversations
def test_new_conversation_and_history_are_scoped(client):
    first = client.post('/api/conversations', json={'title': ''}).json()
    second = client.post('/api/conversations', json={'title': 'تانية'}).json()
    assert first['id'] != second['id']
    server.save('user', 'سؤال في الأولى', first['id'])
    server.save('assistant', 'رد في الأولى', first['id'])
    server.save('user', 'سؤال في التانية', second['id'])

    assert [m['content'] for m in client.get(
        '/api/history?conversation_id=%d' % first['id']).json()] == ['سؤال في الأولى', 'رد في الأولى']
    assert [m['content'] for m in client.get(
        '/api/history?conversation_id=%d' % second['id']).json()] == ['سؤال في التانية']


def test_conversation_list_counts_messages(client):
    created = client.post('/api/conversations', json={'title': 'محادثة'}).json()
    server.save('user', 'أهلا', created['id'])
    server.save('assistant', 'أهلا بيك', created['id'])
    rows = client.get('/api/conversations').json()
    row = next(r for r in rows if r['id'] == created['id'])
    assert row['message_count'] == 2
    assert row['title'] == 'محادثة'


def test_conversation_title_comes_from_the_first_user_message(client):
    created = client.post('/api/conversations', json={'title': ''}).json()
    server.save('user', 'ازاي أتعلم بايثون؟', created['id'])
    rows = client.get('/api/conversations').json()
    assert next(r for r in rows if r['id'] == created['id'])['title'] == 'ازاي أتعلم بايثون؟'


def test_deleting_a_conversation_removes_its_messages(client):
    created = client.post('/api/conversations', json={'title': 'مؤقتة'}).json()
    server.save('user', 'هتتمسح', created['id'])
    assert client.delete('/api/conversations/%d' % created['id']).json()['ok'] is True
    assert client.get('/api/history?conversation_id=%d' % created['id']).json() == []
    assert all(r['id'] != created['id'] for r in client.get('/api/conversations').json())


def test_clearing_history_keeps_the_conversation(client):
    created = client.post('/api/conversations', json={'title': 'تتحافظ'}).json()
    server.save('user', 'هتتمسح', created['id'])
    client.delete('/api/history?conversation_id=%d' % created['id'])
    assert client.get('/api/history?conversation_id=%d' % created['id']).json() == []
    assert any(r['id'] == created['id'] for r in client.get('/api/conversations').json())


def test_old_messages_without_a_conversation_are_adopted(client):
    # a database written by the previous version has messages with no conversation
    with server.closing(server.conn()) as c, c:
        c.execute('INSERT INTO messages (role, content, created_at, conversation_id) '
                  "VALUES ('user', 'رسالة قديمة', '2026-01-01T00:00:00+00:00', NULL)")
    rows = client.get('/api/history').json()
    assert any(m['content'] == 'رسالة قديمة' for m in rows)


# ---------------------------------------------------------------- streaming
class FakeStreamingClient:
    """Stands in for genai.Client: yields the answer in three pieces."""

    def __init__(self, api_key=None):
        self.api_key = api_key
        self.models = self

    def generate_content_stream(self, model, contents):
        for piece in ('مرحبا ', 'يا ', 'عمر'):
            yield SimpleNamespace(text=piece)


@pytest.fixture
def fake_gemini(monkeypatch):
    import google.genai as genai_module
    monkeypatch.setattr(genai_module, 'Client', FakeStreamingClient)
    monkeypatch.setattr(server, 'get_api_key', lambda: 'fake-key')


def test_stream_sends_the_answer_in_pieces(client, fake_gemini):
    r = client.post('/api/chat/stream', json={'message': 'قول اهلا'})
    assert r.status_code == 200
    assert r.headers['content-type'].startswith('text/event-stream')
    body = r.text
    assert '"delta": "مرحبا "' in body
    assert '"delta": "عمر"' in body
    assert '"done": true' in body


def test_stream_saves_the_finished_answer(client, fake_gemini):
    client.post('/api/chat/stream', json={'message': 'قول اهلا'})
    rows = client.get('/api/history').json()
    assert rows[-1]['role'] == 'assistant'
    assert rows[-1]['content'] == 'مرحبا يا عمر'


def test_stream_without_a_key_is_a_clean_503(client):
    r = client.post('/api/chat/stream', json={'message': 'قول اهلا'})
    assert r.status_code == 503
    assert 'Gemini API Key' in r.json()['detail']


def test_stream_answers_the_identity_question_without_a_key(client):
    r = client.post('/api/chat/stream', json={'message': 'مين عملك'})
    assert r.status_code == 200
    assert 'Omar Waled' in r.text
    assert '"done": true' in r.text


def test_stream_reports_a_model_failure_as_an_event(client, monkeypatch):
    import google.genai as genai_module

    class Broken:
        def __init__(self, api_key=None):
            self.models = self

        def generate_content_stream(self, model, contents):
            raise RuntimeError('no network')
            yield  # pragma: no cover

    monkeypatch.setattr(genai_module, 'Client', Broken)
    monkeypatch.setattr(server, 'get_api_key', lambda: 'fake-key')
    body = client.post('/api/chat/stream', json={'message': 'هاي'}).text
    assert '"error"' in body
    assert 'Traceback' not in body


def test_stream_uses_the_conversation_it_is_given(client, fake_gemini):
    created = client.post('/api/conversations', json={'title': 'بث'}).json()
    body = client.post('/api/chat/stream', json={
        'message': 'هاي', 'conversation_id': created['id']}).text
    assert '"conversation_id": %d' % created['id'] in body


def test_an_action_turn_is_saved_to_the_conversation(client):
    created = client.post('/api/conversations', json={'title': ''}).json()
    client.post('/api/action', json={'message': 'مين عملك', 'conversation_id': created['id']})
    rows = client.get('/api/history?conversation_id=%d' % created['id']).json()
    assert [r['role'] for r in rows] == ['user', 'assistant']
    assert 'Omar Waled' in rows[1]['content']


def test_an_action_without_a_conversation_is_not_saved(client):
    client.post('/api/action', json={'message': 'افتح يوتيوب'})
    assert client.get('/api/history').json() == []
