"""Speech in and out for JARVIS.

Two small interfaces, ``SpeechToText`` and ``TextToSpeech``, with one Gemini
implementation of each. The voice loop in ``server.py`` only ever talks to these
interfaces, so a different engine (local Whisper, a paid TTS, the browser's own
Web Speech API) can be dropped in without touching the socket code, and the
tests run the whole loop against fakes with no network and no microphone.

Nothing here invents audio: if the engine cannot run, it raises
``VoiceUnavailable`` and the caller tells the user why.
"""

from __future__ import annotations

import io
import os
import wave

# Both names were checked against the live API on 19 Dec 2026: 2.5-flash was
# already retired (404 for a new key) and these two answered in ~1.2 s and ~2.7 s.
STT_MODEL = os.getenv('GEMINI_STT_MODEL', 'gemini-flash-lite-latest')
TTS_MODEL = os.getenv('GEMINI_TTS_MODEL', 'gemini-3.8-flash-tts')
TTS_VOICE = 'Kore'
TTS_SAMPLE_RATE = 24000

TRANSCRIBE_PROMPT = (
    'فرّغ الكلام اللي في التسجيل ده كنص عربي أو إنجليزي زي ما اتقال بالظبط، '
    'من غير أي شرح أو تعليق. لو مفيش كلام مفهوم، اكتب: لا يوجد كلام.'
)


class VoiceUnavailable(Exception):
    """No usable engine: no key, no library, or the engine refused the input."""

    def __init__(self, reason: str, detail: str = ''):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


class SpeechToText:
    """Turn recorded audio into text."""

    name = 'abstract'

    def transcribe(self, audio: bytes, mime_type: str) -> str:  # pragma: no cover
        raise NotImplementedError


class TextToSpeech:
    """Turn text into audio the browser can play."""

    name = 'abstract'

    def synthesize(self, text: str) -> tuple[bytes, str]:  # pragma: no cover
        """Return (audio bytes, mime type)."""
        raise NotImplementedError


def pcm_to_wav(pcm: bytes, rate: int = TTS_SAMPLE_RATE,
               channels: int = 1, width: int = 2) -> bytes:
    """Wrap raw little-endian PCM in a WAV container the browser can play."""
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def _genai():
    try:
        from google import genai
        from google.genai import types
    except Exception as exc:  # pragma: no cover - only on a broken install
        raise VoiceUnavailable('no_library', 'مكتبة Gemini مش متاحة على السيرفر.') from exc
    return genai, types


class GeminiSpeechToText(SpeechToText):
    name = 'gemini'

    def __init__(self, key: str, model: str = STT_MODEL):
        if not key:
            raise VoiceUnavailable('no_key', 'مفيش مفتاح Gemini، فالصوت مش هيشتغل.')
        self.key = key
        self.model = model

    def transcribe(self, audio: bytes, mime_type: str = 'audio/webm') -> str:
        if not audio:
            raise VoiceUnavailable('empty', 'التسجيل فاضي.')
        genai, types = _genai()
        client = genai.Client(api_key=self.key)
        try:
            response = client.models.generate_content(
                model=self.model,
                contents=[
                    types.Part.from_bytes(data=audio, mime_type=mime_type),
                    TRANSCRIBE_PROMPT,
                ],
            )
        except Exception as exc:
            raise VoiceUnavailable('engine', f'تعذر تحويل الصوت لنص: {exc}') from exc
        text = (getattr(response, 'text', '') or '').strip()
        if text.startswith('لا يوجد كلام'):
            return ''
        return text


class GeminiTextToSpeech(TextToSpeech):
    name = 'gemini'

    def __init__(self, key: str, model: str = TTS_MODEL, voice: str = TTS_VOICE):
        if not key:
            raise VoiceUnavailable('no_key', 'مفيش مفتاح Gemini، فالصوت مش هيشتغل.')
        self.key = key
        self.model = model
        self.voice = voice

    def synthesize(self, text: str) -> tuple[bytes, str]:
        text = (text or '').strip()
        if not text:
            raise VoiceUnavailable('empty', 'مفيش نص يتقرا.')
        genai, types = _genai()
        client = genai.Client(api_key=self.key)
        try:
            response = client.models.generate_content(
                model=self.model,
                contents=text[:4000],
                config=types.GenerateContentConfig(
                    response_modalities=['AUDIO'],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                voice_name=self.voice,
                            )
                        )
                    ),
                ),
            )
            parts = response.candidates[0].content.parts
            pcm = b''.join(
                part.inline_data.data for part in parts
                if getattr(part, 'inline_data', None) and part.inline_data.data
            )
        except Exception as exc:
            raise VoiceUnavailable('engine', f'تعذر تحويل النص لصوت: {exc}') from exc
        if not pcm:
            raise VoiceUnavailable('engine', 'الموديل رجع صوت فاضي.')
        return pcm_to_wav(pcm), 'audio/wav'


class DemoSpeechToText(SpeechToText):
    """Stand-in used by ``JARVIS_FAKE_VOICE=1``: the audio is ignored."""

    name = 'demo'

    def __init__(self, text: str = 'مين اللي عملك؟'):
        self.text = text

    def transcribe(self, audio: bytes, mime_type: str = 'audio/webm') -> str:
        if not audio:
            raise VoiceUnavailable('empty', 'التسجيل فاضي.')
        return self.text


class DemoToneToSpeech(TextToSpeech):
    """A short tone, so the browser's audio path can be checked offline."""

    name = 'demo-tone'

    def synthesize(self, text: str) -> tuple[bytes, str]:
        import math
        import struct
        frames = bytearray()
        for i in range(int(TTS_SAMPLE_RATE * 0.5)):
            frames += struct.pack('<h', int(8000 * math.sin(2 * math.pi * 440 * i / TTS_SAMPLE_RATE)))
        return pcm_to_wav(bytes(frames)), 'audio/wav'


def demo_engines() -> tuple[SpeechToText, TextToSpeech]:
    return DemoSpeechToText(), DemoToneToSpeech()


def build_engines(key: str) -> tuple[SpeechToText, TextToSpeech]:
    """The pair the server uses when nothing has been swapped in."""
    return GeminiSpeechToText(key), GeminiTextToSpeech(key)
