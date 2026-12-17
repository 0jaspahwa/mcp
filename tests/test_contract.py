"""The request/response contract: sample calls, GET /tools, and malformed requests."""

import json

import pytest
from jsonschema import Draft202012Validator

from .conftest import err, ok, raw

SAMPLES = raw("sample_calls.json")
VOLATILE = {"task_id", "feedback_id"}  # "can be any unique string"


def strip_ids(obj):
    if isinstance(obj, dict):
        return {k: strip_ids(v) for k, v in obj.items() if k not in VOLATILE}
    if isinstance(obj, list):
        return [strip_ids(v) for v in obj]
    return obj


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["tool"] for s in SAMPLES])
def test_sample_calls_match_exactly(client, sample):
    got = client.post(f"/tools/{sample['tool']}", json=sample["request"]).json()
    assert strip_ids(got) == strip_ids(sample["response"])


# ---------- GET /tools ----------

def test_tools_endpoint_lists_all_eight_with_schemas(client):
    data = ok(client.get("/tools").json())
    names = [t["name"] for t in data["tools"]]
    assert names == ["list_students", "get_roadmap", "list_sessions", "get_progress",
                     "search_faqs", "reschedule_session", "escalate_to_coach", "log_feedback"]
    for t in data["tools"]:
        assert len(t["description"]) > 100, t["name"]
        Draft202012Validator.check_schema(t["input_schema"])
        assert t["input_schema"]["additionalProperties"] is False
        for prop in t["input_schema"]["properties"].values():
            assert prop.get("description"), t["name"]
    assert set(data["error_codes"]) == {"forbidden", "not_found", "invalid_request", "needs_clarification"}


def test_sample_args_are_valid_against_the_published_schemas(client):
    schemas = {t["name"]: t["input_schema"] for t in ok(client.get("/tools").json())["tools"]}
    for s in SAMPLES:
        Draft202012Validator(schemas[s["tool"]]).validate(s["request"]["args"])


def test_manual_test_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


# ---------- malformed requests ----------

def post_raw(client, tool, body, content_type="application/json"):
    return client.post(f"/tools/{tool}", content=body, headers={"content-type": content_type}).json()


@pytest.mark.parametrize("body", [b"", b"not json", b"[1,2]", b'"text"', b"null", b"{bad", "ÿ".encode("latin-1")])
def test_body_that_is_not_a_json_object(client, body):
    err(post_raw(client, "list_students", body), "invalid_request")


def test_unknown_tool(client):
    resp = client.post("/tools/delete_student", json={"caller_id": "C01", "role": "coach", "args": {}}).json()
    assert "list_students" in err(resp, "not_found")


@pytest.mark.parametrize("payload", [
    {"role": "parent", "args": {}},                               # no caller_id
    {"caller_id": "P001", "args": {}},                            # no role
    {"caller_id": 7, "role": "parent", "args": {}},               # caller_id not a string
    {"caller_id": "P001", "role": "parent", "args": [1]},         # args not an object
    {"caller_id": "P001", "role": "parent", "args": "ST001"},
])
def test_bad_envelopes(client, payload):
    err(client.post("/tools/list_students", json=payload).json(), "invalid_request")


def test_missing_args_means_no_args(client):
    assert ok(client.post("/tools/list_students", json={"caller_id": "P001", "role": "parent"}).json())


@pytest.mark.parametrize("tool,args", [
    ("list_sessions", {"student_id": "ST001", "include_internal_notes": True}),   # unknown arg
    ("list_sessions", {"student_id": "ST001", "status": "all"}),
    ("list_sessions", {"student_id": "ST001", "status": "UPCOMING"}),
    ("list_sessions", {"student_id": 1}),
    ("get_roadmap", {"student_id": ""}),
    ("get_roadmap", {"student_id": ["ST001"]}),
    ("get_progress", {"student_id": "ST001", "from": "yesterday"}),
    ("search_faqs", {}),
    ("search_faqs", {"query": "   "}),
    ("search_faqs", {"query": 42}),
    ("reschedule_session", {"session_id": "S001"}),
    ("reschedule_session", {"new_datetime": "2026-12-23T18:00:00+05:30"}),
    ("log_feedback", {"student_id": "ST001"}),
])
def test_bad_args_are_invalid_request(call, tool, args):
    err(call(tool, "P001", "parent", **args), "invalid_request")


def test_ids_are_case_and_space_insensitive(call):
    assert ok(call("get_roadmap", " st001 ", "TEEN", student_id="st001"))["student_id"] == "ST001"


def test_unknown_student_is_not_found(call):
    err(call("get_roadmap", "C01", "coach", student_id="ST999"), "not_found")
    err(call("get_roadmap", "C01", "coach", student_id="ST001 OR 1=1"), "not_found")


def test_student_id_optional_only_when_there_is_one_choice(call):
    assert ok(call("get_roadmap", "ST001", "teen"))["student_id"] == "ST001"
    assert ok(call("list_sessions", "P001", "parent", status="upcoming"))["sessions"][0]["student_id"] == "ST001"
    err(call("get_roadmap", "P004", "parent"), "needs_clarification")
    err(call("list_sessions", "C01", "coach"), "needs_clarification")


def test_status_null_means_all(call):
    a = ok(call("list_sessions", "P001", "parent", student_id="ST001", status=None))
    b = ok(call("list_sessions", "P001", "parent", student_id="ST001"))
    assert a == b


def test_every_response_is_the_envelope(client):
    for t in ("list_students", "nope"):
        body = client.post(f"/tools/{t}", json={"caller_id": "P001", "role": "parent"}).json()
        assert set(body) in ({"ok", "data"}, {"ok", "error"})
        json.dumps(body)
