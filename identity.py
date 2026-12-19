"""Who built JARVIS.

The answer to "who made you" must never depend on a model, a key or an internet
connection, so it is matched here and answered deterministically before any
model call.
"""

from __future__ import annotations

import re

DEVELOPER = 'Omar Waled'

ANSWER_AR = 'أنا JARVIS، اللي عملني وطوّرني ' + DEVELOPER + '.'
ANSWER_EN = "I'm JARVIS, built and developed by " + DEVELOPER + '.'

_TASHKEEL = re.compile(r'[\u0617-\u061A\u064B-\u0652\u0670\u0640]')
_ARABIC_CHARS = re.compile(r'[\u0600-\u06FF]')


def normalize(text: str) -> str:
    """Lower-case and fold Arabic letter variants so one pattern covers them all."""
    folded = _TASHKEEL.sub('', text or '')
    for src, dst in (('أ', 'ا'), ('إ', 'ا'), ('آ', 'ا'), ('ى', 'ي'), ('ة', 'ه'),
                     ('’', "'"), ('‘', "'")):
        folded = folded.replace(src, dst)
    return re.sub(r'\s+', ' ', folded).strip().lower()


_WHO = r'(?:مين|من|مَن)'
_WHO_EL = r'(?:اللي|اللى|الذي|التي)?\s*'
_SUFFIX = r'(?=[\s؟?!.,،]|$)'

_AR_PATTERNS = [
    # مين عملك / مين اللي عملك / من طورك / مين اللي بنالك
    re.compile(_WHO + r'\s+' + _WHO_EL + r'(?:عمل|بنى|بنا|طور|صمم|برمج|صنع|سوى|سوي)\s*(?:ل)?ك' + _SUFFIX),
    # مين صاحبك / مين مطورك / مين مبرمجك
    re.compile(_WHO + r'\s+' + _WHO_EL + r'(?:صاحب|مطور|صانع|مالك|مؤلف|مبرمج|مبرمج)\s*(?:ل)?ك' + _SUFFIX),
    # مين اللي عمل jarvis (no pronoun suffix)
    re.compile(_WHO + r'\s+' + _WHO_EL + r'(?:عمل|طور|صمم|برمج|بنى)\s+'
               r'(?:jarvis|جارفيس|الجارفيس|البرنامج ده|التطبيق ده)'),
]

_EN_PATTERNS = [
    re.compile(r'\bwho\s+(?:made|built|created|developed|designed|programmed|coded|wrote)\s+'
               r'(?:you|jarvis|this\s+app|this\s+assistant)\b', re.I),
    re.compile(r"\bwho(?:'s|\s+is)\s+your\s+(?:creator|maker|developer|author|builder|owner)\b", re.I),
    re.compile(r'\bwho\s+do\s+you\s+belong\s+to\b', re.I),
    re.compile(r'\bwho\s+owns\s+you\b', re.I),
]


def is_identity_question(text: str) -> bool:
    normalized = normalize(text)
    return any(p.search(normalized) for p in _AR_PATTERNS + _EN_PATTERNS)


def answer_for(text: str) -> str | None:
    """The deterministic answer, in the language the question was asked in."""
    if not is_identity_question(text):
        return None
    return ANSWER_AR if _ARABIC_CHARS.search(text or '') else ANSWER_EN
