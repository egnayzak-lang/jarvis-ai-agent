"""The server-side voice loop, run end to end against fake speech engines."""
import io
import wave

import pytest

import server
import voice


class FakeSTT(voice.SpeechToText):
    name = 'fake-stt'

    def __init__(self, text='مين اللي عملك؟'):
        self.text = text
        self.calls = []

    def transcribe(self, audio, mime_type='audio/webm'):
        self.calls.append({'bytes': len(audio), 'mime': mime_type})
        return self.text


class FakeTTS(voice.TextToSpeech):
    name = 'fake-tts'

    def __init__(self, wav_bytes=b'RIFFfakewav', mime='audio/wav'):
        self.wav = wav_bytes
        self.mime = mime
        self.spoken = []

    def synthesize(self, text):
        self.spoken.append(text)
        return self.wav, self.mime


@pytest.fixture
def engines(monkeypatch):
    stt, tts = FakeSTT(), FakeTTS()
    monkeypatch.setattr(server, 'VOICE_ENGINES', (stt, tts))
    return stt, tts


def collect(ws, until='done', limit=40):
    """Read frames until the terminal event, returning them in order."""
    frames = []
    for _ in range(limit):
        message = ws.receive()
        frames.append(message)
        if message.get('type') == 'websocket.close':
            break
        text = message.get('text')
        if text and f'"type":"{until}"' in text.replace(' ', ''):
            break
    return frames


def json_frames(frames):
    import json
    out = []
    for frame in frames:
        if frame.get('text'):
            out.append(json.loads(frame['text']))
    return out


def audio_frames(frames):
    return [f['bytes'] for f in frames if f.get('bytes') is not None]


def test_status_reports_unavailable_without_a_key(client):
    body = client.get('/api/voice/status').json()
    assert body['available'] is False
    assert body['reason'] == 'no_key'


def test_status_reports_the_engines_in_use(client, engines):
    body = client.get('/api/voice/status').json()
    assert body == {'available': True, 'stt': 'fake-stt', 'tts': 'fake-tts',
                    'has_key': False}


def test_audio_in_transcript_reply_and_audio_out(client, engines):
    stt, tts = engines
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        ready = ws.receive_json()
        assert ready['type'] == 'ready'
        ws.send_json({'type': 'start', 'mime': 'audio/webm'})
        ws.send_bytes(b'opus' * 100)
        ws.send_json({'type': 'stop'})
        frames = collect(ws)

    events = json_frames(frames)
    kinds = [e['type'] for e in events]
    assert kinds[0] == 'transcript'
    assert events[0]['text'] == 'مين اللي عملك؟'
    assert 'reply' in kinds and 'audio' in kinds and kinds[-1] == 'done'
    # The deterministic identity answer comes back without any API key.
    reply = next(e for e in events if e['type'] == 'reply')['text']
    assert 'Omar Waled' in reply
    assert audio_frames(frames) == [b'RIFFfakewav']
    assert tts.spoken == [reply]
    assert stt.calls == [{'bytes': 400, 'mime': 'audio/webm'}]


def test_the_turn_is_saved_to_the_conversation(client, engines):
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        ws.receive_json()
        ws.send_json({'type': 'start'})
        ws.send_bytes(b'x' * 10)
        ws.send_json({'type': 'stop'})
        frames = collect(ws)
    done = [e for e in json_frames(frames) if e['type'] == 'done'][-1]
    cid = done['conversation_id']
    assert isinstance(cid, int)
    history = client.get('/api/history', params={'conversation_id': cid}).json()
    messages = history['messages'] if isinstance(history, dict) else history
    assert [m['role'] for m in messages] == ['user', 'assistant']
    assert messages[0]['content'] == 'مين اللي عملك؟'


def test_a_typed_message_is_spoken_without_a_microphone(client, engines):
    stt, tts = engines
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        ws.receive_json()
        ws.send_json({'type': 'text', 'message': 'مين عملك؟'})
        frames = collect(ws)
    events = json_frames(frames)
    assert events[0]['type'] == 'transcript'
    assert audio_frames(frames) == [b'RIFFfakewav']
    assert stt.calls == []
    assert 'Omar Waled' in tts.spoken[0]


def test_empty_transcript_is_reported_not_answered(client, engines):
    stt, _ = engines
    stt.text = ''
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        ws.receive_json()
        ws.send_json({'type': 'start'})
        ws.send_bytes(b'zz' * 5)
        ws.send_json({'type': 'stop'})
        event = ws.receive_json()
    assert event['type'] == 'empty'


def test_stop_without_audio_is_an_error(client, engines):
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        ws.receive_json()
        ws.send_json({'type': 'start'})
        ws.send_json({'type': 'stop'})
        event = ws.receive_json()
    assert event['type'] == 'error'


def test_oversized_recording_is_refused(client, engines, monkeypatch):
    monkeypatch.setattr(server, 'VOICE_MAX_AUDIO', 10)
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        ws.receive_json()
        ws.send_json({'type': 'start'})
        ws.send_bytes(b'a' * 8)
        ws.send_bytes(b'b' * 8)
        event = ws.receive_json()
    assert event['type'] == 'error'


def test_a_foreign_host_is_refused(client, engines):
    with pytest.raises(Exception):
        with client.websocket_connect('/ws/voice', headers={'host': 'evil.example'}) as ws:
            ws.receive_json()


def test_no_key_closes_the_socket_with_a_reason(client):
    with client.websocket_connect('/ws/voice', headers={'host': '127.0.0.1'}) as ws:
        event = ws.receive_json()
    assert event['type'] == 'error'
    assert event['reason'] == 'no_key'


def test_pcm_is_wrapped_in_a_playable_wav():
    pcm = b'\x00\x01' * 2400
    data = voice.pcm_to_wav(pcm)
    with wave.open(io.BytesIO(data)) as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == voice.TTS_SAMPLE_RATE
        assert handle.readframes(2400) == pcm


def test_engines_refuse_to_build_without_a_key():
    with pytest.raises(voice.VoiceUnavailable) as excinfo:
        voice.build_engines('')
    assert excinfo.value.reason == 'no_key'
