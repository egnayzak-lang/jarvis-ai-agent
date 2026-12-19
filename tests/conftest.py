"""Shared fixtures: no real Gemini key, a throwaway home directory, a temp DB."""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent_tools  # noqa: E402
import server  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    home.mkdir()
    (home / 'Documents').mkdir()
    (home / 'notes.txt').write_text('hello from the test home', encoding='utf-8')
    (home / 'project').mkdir()
    (home / 'project' / 'app.py').write_text('print("hi")', encoding='utf-8')
    monkeypatch.setattr(agent_tools, 'HOME', home.resolve())
    return home


@pytest.fixture(autouse=True)
def reset_rate_limit():
    server._HITS.clear()
    yield
    server._HITS.clear()


@pytest.fixture(autouse=True)
def no_api_key(monkeypatch):
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    monkeypatch.setattr(server, 'stored_key', lambda: '')


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / 'history.db'
    monkeypatch.setattr(server, 'DB', path)
    return path


@pytest.fixture
def client(db):
    from starlette.testclient import TestClient
    with TestClient(server.app, base_url='http://127.0.0.1') as c:
        yield c
