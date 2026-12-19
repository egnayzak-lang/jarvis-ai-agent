"""Model fallback and error reporting: what a retired or busy model looks like."""
import pytest

import server


class Chunk:
    def __init__(self, text):
        self.text = text


class Models:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.tried = []

    def generate_content_stream(self, model, contents, config=None):
        self.tried.append(model)
        result = self.behaviour(model)
        if isinstance(result, Exception):
            raise result
        for text in result:
            yield Chunk(text)

    def generate_content(self, model, contents, config=None):
        self.tried.append(model)
        result = self.behaviour(model)
        if isinstance(result, Exception):
            raise result
        return type('Response', (), {'text': ''.join(result)})()


class Client:
    def __init__(self, behaviour):
        self.models = Models(behaviour)


def busy(model):
    return RuntimeError("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'high demand'}}")


def retired(model):
    return RuntimeError("404 NOT_FOUND. {'error': {'code': 404, 'message': 'no longer available'}}")


def test_chain_starts_with_the_configured_model(monkeypatch):
    monkeypatch.setattr(server, 'DEFAULT_MODEL', 'primary-model')
    monkeypatch.setattr(server, 'FALLBACK_MODELS', ['backup-a', 'backup-b', 'primary-model'])
    assert server.model_chain() == ['primary-model', 'backup-a', 'backup-b']


def test_a_busy_model_falls_through_to_the_next_one(monkeypatch):
    monkeypatch.setattr(server, 'DEFAULT_MODEL', 'busy-model')
    monkeypatch.setattr(server, 'FALLBACK_MODELS', ['working-model'])
    client = Client(lambda model: busy(model) if model == 'busy-model' else ['ok'])
    chunks = list(server.stream_model(client, 'hi'))
    assert [c.text for c in chunks] == ['ok']
    assert client.models.tried == ['busy-model', 'working-model']


def test_a_retired_model_name_also_falls_through(monkeypatch):
    monkeypatch.setattr(server, 'DEFAULT_MODEL', 'gemini-2.5-flash')
    monkeypatch.setattr(server, 'FALLBACK_MODELS', ['gemini-flash-lite-latest'])
    client = Client(lambda model: retired(model) if model == 'gemini-2.5-flash' else ['ok'])
    assert [c.text for c in list(server.stream_model(client, 'hi'))] == ['ok']


def test_a_failure_after_the_first_chunk_is_not_retried(monkeypatch):
    monkeypatch.setattr(server, 'DEFAULT_MODEL', 'flaky')
    monkeypatch.setattr(server, 'FALLBACK_MODELS', ['backup'])

    class Halfway(Models):
        def generate_content_stream(self, model, contents, config=None):
            self.tried.append(model)
            yield Chunk('part')
            raise RuntimeError('503 UNAVAILABLE')

    client = Client(lambda model: ['unused'])
    client.models = Halfway(lambda model: [])
    seen = []
    with pytest.raises(RuntimeError):
        for chunk in server.stream_model(client, 'hi'):
            seen.append(chunk.text)
    assert seen == ['part']
    assert client.models.tried == ['flaky']


def test_a_permanent_error_is_not_retried(monkeypatch):
    monkeypatch.setattr(server, 'DEFAULT_MODEL', 'primary')
    monkeypatch.setattr(server, 'FALLBACK_MODELS', ['backup'])
    client = Client(lambda model: RuntimeError('400 INVALID_ARGUMENT. bad request'))
    with pytest.raises(RuntimeError):
        list(server.stream_model(client, 'hi'))
    assert client.models.tried == ['primary']


def test_non_streamed_calls_use_the_same_chain(monkeypatch):
    monkeypatch.setattr(server, 'DEFAULT_MODEL', 'busy-model')
    monkeypatch.setattr(server, 'FALLBACK_MODELS', ['working-model'])
    client = Client(lambda model: busy(model) if model == 'busy-model' else ['hello'])
    assert server.generate_model(client, 'hi').text == 'hello'


def test_error_text_is_short_and_specific():
    text = server.error_text(RuntimeError(
        "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently "
        "experiencing high demand.'}}"))
    assert text.startswith('503 UNAVAILABLE')
    assert 'high demand' in text
    assert len(text) < 220


def test_error_text_falls_back_to_the_exception_type():
    text = server.error_text(ValueError('something odd'))
    assert text.startswith('ValueError:')


def test_the_tools_clause_is_only_in_the_agent_prompt(db):
    plain = server.build_prompt('مرحبا', None)
    with_tools = server.build_prompt('مرحبا', None, tools_enabled=True)
    marker = server.TOOLS_PROMPT.strip()[:40]
    assert marker in with_tools
    assert marker not in plain
