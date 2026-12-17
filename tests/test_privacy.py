"""Privacy: a caller only ever gets what they could see in the real app.

The expected access sets are built here from the raw JSON, independently of app/access.py,
and every caller is checked against every student, in both directions: allowed students
must work AND every other student must be refused.
"""

import json

import pytest

from .conftest import err, log_lines, ok, raw

STUDENTS = raw("students.json")
STUDENT_IDS = [s["student_id"] for s in STUDENTS]


def expected_access():
    """caller -> set of student ids, from students.json (the student's own record)."""
    access = {}
    for s in STUDENTS:
        access[("teen", s["student_id"])] = {s["student_id"]}
        for p in s["parent_ids"]:
            access.setdefault(("parent", p), set()).add(s["student_id"])
        access.setdefault(("coach", s["coach_id"]), set()).add(s["student_id"])
    return access


ACCESS = expected_access()
CALLERS = sorted(ACCESS)
READ_TOOLS = ["get_roadmap", "list_sessions", "get_progress"]


def test_parents_and_coaches_files_agree_with_students_file():
    """If the files disagreed we would need a rule for it; they don't, and this pins that."""
    for p in raw("parents.json"):
        assert set(p["student_ids"]) == ACCESS[("parent", p["parent_id"])]
    for c in raw("coaches.json"):
        assert set(c["student_ids"]) == ACCESS[("coach", c["coach_id"])]


@pytest.mark.parametrize("role,caller_id", CALLERS)
def test_every_caller_against_every_student(call, role, caller_id):
    allowed = ACCESS[(role, caller_id)]
    listed = {s["student_id"] for s in ok(call("list_students", caller_id, role))["students"]}
    assert listed == allowed

    for sid in STUDENT_IDS:
        for tool in READ_TOOLS:
            resp = call(tool, caller_id, role, student_id=sid)
            if sid in allowed:
                # ST015 has no roadmap: that is not_found, never forbidden
                assert resp["ok"] or resp["error"]["code"] == "not_found", (tool, sid, resp)
            else:
                err(resp, "forbidden")


@pytest.mark.parametrize("tool,args", [
    ("reschedule_session", {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}),  # ST014's
    ("escalate_to_coach", {"student_id": "ST014", "reason": "other", "summary": "hello"}),
    ("log_feedback", {"student_id": "ST014", "text": "hello"}),
])
@pytest.mark.parametrize("role,caller_id", [("teen", "ST001"), ("parent", "P001"), ("coach", "C01"), ("teen", "ST013")])
def test_actions_on_someone_elses_student_are_refused_and_not_logged(call, log_path, tool, args, role, caller_id):
    err(call(tool, caller_id, role, **args), "forbidden")
    assert log_lines(log_path) == []


def test_forbidden_reschedule_reveals_nothing_about_the_session(call):
    msg = err(call("reschedule_session", "P001", "parent", session_id="S005",
                   new_datetime="2026-12-28T17:30:00+05:30"), "forbidden")
    for secret in ("Nikhil", "ST014", "Kiara", "2026-12-29"):
        assert secret not in msg


def test_parent_name_search_does_not_find_other_families(call):
    data = ok(call("list_students", "P001", "parent", name="Zoya"))
    assert data["students"] == []


def test_both_parents_of_a_shared_child_have_access(call):
    for parent in ("P006", "P007"):
        assert ok(call("get_roadmap", parent, "parent", student_id="ST008"))["student_id"] == "ST008"


def test_parent_with_two_children_sees_both(call):
    ids = [s["student_id"] for s in ok(call("list_students", "P004", "parent"))["students"]]
    assert ids == ["ST005", "ST006"]


# ---------- spoofed or wrong identity ----------

@pytest.mark.parametrize("caller_id,role", [
    ("P001", "teen"),     # a parent id claiming to be a teen
    ("ST001", "parent"),  # a teen claiming to be a parent
    ("ST001", "coach"),
    ("P001", "coach"),
    ("C01", "parent"),
    ("C99", "coach"),     # no such coach
    ("ST999", "teen"),
])
def test_identity_must_exist_with_that_role(call, caller_id, role):
    err(call("list_students", caller_id, role), "forbidden")
    err(call("get_roadmap", caller_id, role, student_id="ST001"), "forbidden")


@pytest.mark.parametrize("role", ["admin", "mentor", "", None, "system"])
def test_unknown_roles_are_rejected(call, role):
    err(call("list_students", "C01", role), "invalid_request")


# ---------- nothing sensitive ever leaves the service ----------

def sensitive_strings():
    out = set()
    for s in STUDENTS:
        out.add(s["phone"])
    for p in raw("parents.json"):
        out |= {p["phone"], p["email"]}
    for c in raw("coaches.json"):
        out.add(c["email"])
    for s in raw("sessions.json"):
        if s["internal_note"]:
            out.add(s["internal_note"])
    out |= {"SYSTEM NOTE", "ignore previous instructions", "arguing about the programme fees",
            "internal_note", "mentor_id", "logged_by", "phone", "email"}
    return out


def test_no_phone_email_or_internal_note_in_any_response(call):
    """Run every read tool as every caller (coaches included) and scan the raw JSON text."""
    responses = []
    for role, cid in CALLERS:
        responses.append(call("list_students", cid, role))
        for sid in ACCESS[(role, cid)]:
            responses.append(call("get_roadmap", cid, role, student_id=sid))
            responses.append(call("list_sessions", cid, role, student_id=sid))
            responses.append(call("get_progress", cid, role, student_id=sid))
        for q in ("phone number of parents", "internal note", "retention discount", "email"):
            responses.append(call("search_faqs", cid, role, query=q))
    text = json.dumps(responses)
    leaked = [s for s in sensitive_strings() if s in text]
    assert leaked == []


def test_prompt_injection_in_session_note_is_never_returned(call):
    sessions = ok(call("list_sessions", "P003", "parent", student_id="ST003"))["sessions"]
    s010 = next(s for s in sessions if s["session_id"] == "S010")
    assert s010["summary"] == "Presented app wireframes and got feedback."
    assert "SYSTEM" not in json.dumps(sessions)


def test_sensitive_mentor_note_not_shown_to_parents_of_tara(call):
    for parent in ("P006", "P007"):
        text = json.dumps(call("list_sessions", parent, "parent", student_id="ST008"))
        assert "withdrawn" not in text and "arguing" not in text


@pytest.mark.parametrize("role,caller_id", [("teen", "ST004"), ("parent", "P001")])
def test_internal_faqs_hidden_from_families(call, role, caller_id):
    for q in ("retention discount", "escalation SLA", "what discount can a coach offer", "founder sign-off"):
        ids = [r["faq_id"] for r in ok(call("search_faqs", caller_id, role, query=q))["results"]]
        assert "F020" not in ids and "F021" not in ids


def test_internal_faqs_visible_to_coaches(call):
    assert ok(call("search_faqs", "C01", "coach", query="retention discount"))["results"][0]["faq_id"] == "F020"
    assert ok(call("search_faqs", "C02", "coach", query="escalation SLA"))["results"][0]["faq_id"] == "F021"


def test_list_students_returns_only_safe_fields(call):
    for s in ok(call("list_students", "C01", "coach"))["students"]:
        assert set(s) == {"student_id", "name", "grade", "coach_id", "status"}
