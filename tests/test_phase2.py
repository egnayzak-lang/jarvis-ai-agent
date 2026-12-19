"""Function calling, memories, and the single-call agent stream."""
from types import SimpleNamespace

import pytest

import server


class FakeChunk:
    def __init__(self, text='', calls=None):
        self.text = text
        self.function_calls = calls or []


class FakeCall:
    def __init__(self, name, argument):
        self.name = name
        self.args = {'argument': argument}


class FakeModels:
    """Streams whatever the test queued, in order, and records the calls."""

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def generate_content_stream(self, model, contents, config=None):
        self.seen.append({'contents': contents, 'tools': getattr(config, 'tools', None)})
        for chunk in self.script.pop(0):
            yield chunk


class FakeClient:
    script: list = []
    last: 'FakeModels | None' = None

    def __init__(self, api_key=None):
        self.models = FakeModels(FakeClient.script)
        FakeClient.last = self.models


@pytest.fixture
def fake(monkeypatch):
    import google.genai as genai_module
    monkeypatch.setattr(genai_module, 'Client', FakeClient)
    monkeypatch.setattr(server, 'get_api_key', lambda: 'fake-key')

    def load(script):
        FakeClient.script = script
        FakeClient.last = None

    return load


def sse_events(text):
    import json
    return [json.loads(line[5:]) for line in text.split('\n\n')
            if line.startswith('data: ')]


def test_tool_schema_is_sent_to_the_model(client, fake):
    fake([[FakeChunk('أهلاً بيك')]])
    client.post('/api/agent/stream', json={'message': 'هاي'})
    tools = FakeClient.last.seen[0]['tools']
    names = [d.name for d in tools[0].function_declarations]
    assert 'open_app' in names and 'remember' in names and 'list_folder' in names


def test_a_plain_answer_streams_without_a_tool(client, fake):
    fake([[FakeChunk('أهلاً '), FakeChunk('يا عمر')]])
    body = client.post('/api/agent/stream', json={'message': 'هاي'}).text
    events = sse_events(body)
    assert [e.get('delta') for e in events if 'delta' in e] == ['أهلاً ', 'يا عمر']
    assert events[-1]['done'] is True
    assert events[-1]['tools'] == []


def test_a_tool_call_is_executed_and_reported(client, fake, isolated_home):
    (isolated_home / 'note.txt').write_text('محتوى', encoding='utf-8')
    fake([
        [FakeChunk('', [FakeCall('read_text', 'note.txt')])],
        [FakeChunk('قرأت الملف')],
    ])
    body = client.post('/api/agent/stream', json={'message': 'اقرأ note.txt'}).text
    events = sse_events(body)
    tool_events = [e for e in events if 'tool' in e]
    assert tool_events and tool_events[0]['tool']['tool'] == 'read_text'
    assert 'محتوى' in tool_events[0]['tool']['reply']
    # the follow-up turn includes the tool result and produces the wording
    assert 'نتيجة read_text' in FakeClient.last.seen[1]['contents']
    assert events[-1]['tools'][0]['tool'] == 'read_text'
    assert any(e.get('delta') == 'قرأت الملف' for e in events)


def test_a_tool_that_needs_confirmation_stops_the_stream(client, fake):
    fake([[FakeChunk('', [FakeCall('open_app', 'notepad')])]])
    body = client.post('/api/agent/stream', json={'message': 'افتح المفكرة'}).text
    events = sse_events(body)
    assert events[0]['confirm']['tool'] == 'open_app'
    assert not any('done' in e for e in events)
    assert FakeClient.last.seen and len(FakeClient.last.seen) == 1


def test_demo_mode_blocks_a_tool_chosen_by_the_model(client, fake, monkeypatch):
    monkeypatch.setenv('JARVIS_DEMO_MODE', '1')
    fake([
        [FakeChunk('', [FakeCall('read_text', 'note.txt')])],
        [FakeChunk('مش متاح هنا')],
    ])
    body = client.post('/api/agent/stream', json={'message': 'اقرأ note.txt'}).text
    tool_events = [e for e in sse_events(body) if 'tool' in e]
    assert 'أوامر الجهاز' in tool_events[0]['tool']['reply']


def test_unknown_tool_names_are_ignored(client, fake):
    fake([[FakeChunk('', [FakeCall('run_shell', 'rm -rf /')]), FakeChunk('مش هعمل ده')]])
    body = client.post('/api/agent/stream', json={'message': 'امسح كل حاجة'}).text
    events = sse_events(body)
    assert not any('tool' in e for e in events)
    assert events[-1]['done'] is True


def test_stream_without_a_key_is_an_error_event(client):
    body = client.post('/api/agent/stream', json={'message': 'هاي'}).text
    assert 'Settings' in body
    assert '"error"' in body


def test_stream_answers_identity_without_a_key(client):
    body = client.post('/api/agent/stream', json={'message': 'مين صاحبك'}).text
    assert 'Omar Waled' in body
    assert '"done": true' in body


def test_non_streaming_agent_returns_the_same_answer(client, fake):
    fake([[FakeChunk('رد واحد')]])
    body = client.post('/api/agent', json={'message': 'هاي'}).json()
    assert body['matched'] is True
    assert body['kind'] == 'chat'
    assert body['reply'] == 'رد واحد'


def test_non_streaming_agent_reports_a_tool(client, fake, isolated_home):
    (isolated_home / 'a.txt').write_text('x', encoding='utf-8')
    fake([[FakeChunk('', [FakeCall('read_text', 'a.txt')])], [FakeChunk('تم')]])
    body = client.post('/api/agent', json={'message': 'اقرأ a.txt'}).json()
    assert body['kind'] == 'tool'
    assert body['tools'][0]['tool'] == 'read_text'


# ------------------------------------------------------------------ memories
def test_remember_saves_a_memory_and_the_prompt_uses_it(client, fake):
    client.post('/api/memories', json={'text': 'اجتماعي يوم التلات الساعة ٦'})
    rows = client.get('/api/memories').json()
    assert any('الثلاثاء' in r['text'] or 'التلات' in r['text'] for r in rows)
    fake([[FakeChunk('تمام')]])
    client.post('/api/agent/stream', json={'message': 'فكرني'})
    assert 'اجتماعي يوم التلات' in FakeClient.last.seen[0]['contents']


def test_the_remember_tool_is_executed(client, fake):
    fake([[FakeChunk('', [FakeCall('remember', 'بيسافر القاهرة كل خميس')])],
          [FakeChunk('حفظت')]])
    client.post('/api/agent/stream', json={'message': 'افتكر إني بسافر القاهرة كل خميس'})
    assert any('القاهرة' in r['text'] for r in client.get('/api/memories').json())


def test_memories_can_be_deleted(client):
    created = client.post('/api/memories', json={'text': 'حاجة مؤقتة'}).json()
    rows = client.get('/api/memories').json()
    target = rows[-1]['id']
    assert client.delete('/api/memories/%d' % target).json()['ok'] is True
    assert all(r['id'] != target for r in client.get('/api/memories').json())
    assert created  # the reply shape is a dict


def test_empty_memory_is_refused(client):
    assert 'مفيش' in client.post('/api/memories', json={'text': '   '}).json()['reply']
