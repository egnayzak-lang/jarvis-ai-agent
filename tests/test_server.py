"""The HTTP surface: pages, status, the no-key failure path, actions, notes."""

import server


def test_index_and_assets_are_served(client):
    page = client.get('/')
    assert page.status_code == 200
    assert 'JARVIS' in page.text
    for asset in ('app.js', 'style.css', 'hologram.js'):
        assert client.get('/assets/' + asset).status_code == 200


def test_status_without_a_key_is_a_clean_200(client):
    body = client.get('/api/status').json()
    assert body['online'] is True
    assert body['ai_configured'] is False
    assert body['key_source'] == 'none'
    assert body['key_store_available'] is False  # no keyring backend in CI


def test_chat_without_a_key_is_503_not_a_traceback(client):
    r = client.post('/api/chat', json={'message': 'مرحبا'})
    assert r.status_code == 503
    assert 'Gemini API Key' in r.json()['detail']


def test_agent_without_a_key_explains_itself(client):
    r = client.post('/api/agent', json={'message': 'افتح الملاحظات'})
    assert r.status_code == 200
    assert r.json()['matched'] is False
    assert 'Settings' in r.json()['reply']


def test_saving_a_key_without_a_keyring_backend_is_a_clean_503(client):
    r = client.put('/api/settings/gemini', json={'api_key': 'AIza-not-a-real-key-123'})
    assert r.status_code == 503
    assert '.env' in r.json()['detail']


def test_testing_a_key_that_is_not_stored(client):
    r = client.post('/api/settings/gemini/test')
    assert r.status_code == 400


def test_history_roundtrip(client):
    assert client.get('/api/history').json() == []
    server.save('user', 'سؤال')
    server.save('assistant', 'جواب')
    rows = client.get('/api/history').json()
    assert [r['role'] for r in rows] == ['user', 'assistant']
    assert client.delete('/api/history').json()['ok'] is True
    assert client.get('/api/history').json() == []


def test_tools_listing(client):
    body = client.get('/api/tools').json()
    assert 'vscode' in body['apps']
    assert 'facebook' in body['sites']
    assert 'open_app' in body['tools']
    assert body['confirmable'] == ['open_app', 'save_note']


def test_action_opens_a_known_site(client):
    body = client.post('/api/action', json={'message': 'افتح فيسبوك'}).json()
    assert body['matched'] and body['kind'] == 'website'
    assert body['url'] == 'https://www.facebook.com'


def test_action_asks_before_launching_an_app(client):
    body = client.post('/api/action', json={'message': 'افتح الحاسبة'}).json()
    assert body['kind'] == 'confirm'
    assert body['tool'] == 'open_app' and body['argument'] == 'calculator'


def test_action_launching_an_app_off_windows(client):
    body = client.post('/api/action', json={'message': 'افتح الحاسبة', 'confirm': True}).json()
    assert 'Windows فقط' in body['reply']


def test_action_searches(client):
    body = client.post('/api/action', json={'message': 'ابحث عن تعلم بايثون'}).json()
    assert body['kind'] == 'website' and 'google.com/search' in body['url']


def test_action_opens_a_typed_domain(client):
    body = client.post('/api/action', json={'message': 'افتح example.com/docs'}).json()
    assert body['url'] == 'https://example.com/docs'


def test_action_ignores_ordinary_chat(client):
    assert client.post('/api/action', json={'message': 'إيه أخبارك'}).json()['matched'] is False


def test_action_rejects_a_domain_with_a_credential_trick(client):
    body = client.post('/api/action', json={'message': 'افتح example.com@evil.tld'}).json()
    assert body.get('matched') is False or 'evil.tld' not in body.get('url', '')


def test_note_needs_confirmation_then_saves(client, isolated_home):
    first = client.post('/api/notes', json={'text': 'اشتري لبن'}).json()
    assert first['needs_confirmation'] is True
    second = client.post('/api/notes', json={'text': 'اشتري لبن', 'confirm': True}).json()
    assert second['ok'] is True
    files = list((isolated_home / 'Documents' / 'JARVIS_Notes').glob('*.txt'))
    assert len(files) == 1


def test_host_header_guard_blocks_foreign_hosts(client):
    r = client.get('/api/status', headers={'Host': 'attacker.example'})
    assert r.status_code == 421
    assert client.get('/api/status', headers={'Host': 'localhost:8000'}).status_code == 200


def test_chat_with_a_bogus_key_fails_cleanly(client, monkeypatch):
    monkeypatch.setattr(server, 'get_api_key', lambda: 'AIzaSy-not-a-real-key')
    r = client.post('/api/chat', json={'message': 'مرحبا'})
    assert r.status_code == 502
    assert 'Gemini' in r.json()['detail']
    assert 'Traceback' not in r.text


def test_agent_with_a_bogus_key_fails_cleanly(client, monkeypatch):
    monkeypatch.setattr(server, 'get_api_key', lambda: 'AIzaSy-not-a-real-key')
    r = client.post('/api/agent', json={'message': 'افتح الملاحظات'})
    assert r.status_code == 502


def test_confirmation_endpoint_refuses_non_confirmable_tools(client):
    r = client.post('/api/agent', json={'message': 'x', 'approved': True, 'tool': 'read_text'})
    assert r.status_code == 400


def test_confirmed_save_note_through_the_agent_endpoint(client, isolated_home):
    r = client.post('/api/agent', json={
        'message': 'x', 'approved': True, 'tool': 'save_note', 'argument': 'ملاحظة'
    })
    assert r.status_code == 200 and r.json()['matched'] is True
    assert list((isolated_home / 'Documents' / 'JARVIS_Notes').glob('*.txt'))


def test_empty_message_is_rejected(client):
    assert client.post('/api/chat', json={'message': ''}).status_code == 422


def test_identity_question_answered_without_a_key(client):
    r = client.post('/api/action', json={'message': 'مين اللي عملك؟'})
    assert r.status_code == 200
    body = r.json()
    assert body['matched'] is True and body['topic'] == 'identity'
    assert 'Omar Waled' in body['reply']


def test_identity_question_on_the_chat_endpoint_without_a_key(client):
    r = client.post('/api/chat', json={'message': 'who made you'})
    assert r.status_code == 200
    assert 'Omar Waled' in r.json()['reply']


def test_identity_answer_is_saved_in_history(client):
    client.post('/api/chat', json={'message': 'مين طورك'})
    roles = [row['role'] for row in client.get('/api/history').json()]
    assert roles == ['user', 'assistant']
