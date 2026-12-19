"""The 'who made you' answer must be right with no key, no model, no network."""
import pytest

import identity


@pytest.mark.parametrize('question', [
    'مين عملك',
    'مين اللي عملك',
    'مين اللي عملك يا جارفيس؟',
    'مين طورك',
    'مين صاحبك',
    'مين اللي بنالك',
    'مين اللي صممك',
    'مين مبرمجك',
    'من طورك',
    'مين اللي عمل jarvis',
    'مين اللي عمل الجارفيس',
    'طيب مين اللي عملك بصراحة',
])
def test_arabic_identity_questions(question):
    answer = identity.answer_for(question)
    assert answer is not None
    assert 'Omar Waled' in answer


@pytest.mark.parametrize('question', [
    'who made you',
    'Who built you?',
    'who created you',
    'who developed you',
    'who designed you',
    'who programmed you',
    "who's your creator",
    'who is your maker',
    'Who owns you',
    'who do you belong to',
])
def test_english_identity_questions(question):
    answer = identity.answer_for(question)
    assert answer is not None
    assert 'Omar Waled' in answer


def test_arabic_question_gets_an_arabic_answer():
    assert identity.answer_for('مين عملك').startswith('أنا JARVIS')


def test_english_question_gets_an_english_answer():
    assert identity.answer_for('who made you').startswith("I'm JARVIS")


@pytest.mark.parametrize('text', [
    'مين عمل الكيكة',
    'مين عمر',
    'إيه أخبارك',
    'افتح يوتيوب',
    'who made this chart',
    'how do I make a cake',
    '',
])
def test_unrelated_messages_are_not_identity_questions(text):
    assert identity.answer_for(text) is None
