import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

DATA = Path(__file__).resolve().parent.parent / "data"


def raw(name):
    """The untouched JSON file. Tests derive expectations from this, not from the app's code."""
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@pytest.fixture
def log_path(tmp_path):
    return tmp_path / "actions_log.jsonl"


@pytest.fixture
def client(log_path):
    return TestClient(create_app(log_path=log_path))


@pytest.fixture
def call(client):
    """call(tool, caller_id, role, **args) -> response JSON."""
    def _call(tool, caller_id, role, **args):
        return client.post(f"/tools/{tool}", json={"caller_id": caller_id, "role": role, "args": args}).json()
    return _call


def ok(resp):
    assert resp["ok"] is True, resp
    return resp["data"]


def err(resp, code):
    assert resp["ok"] is False, resp
    assert resp["error"]["code"] == code, resp
    assert resp["error"]["message"]
    return resp["error"]["message"]


def log_lines(log_path):
    if not log_path.exists():
        return []
    return [json.loads(l) for l in log_path.read_text(encoding="utf-8").splitlines() if l.strip()]
