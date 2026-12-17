"""Actions change a real family's week. A good action must happen and be visible to later
calls; a bad one must be refused and leave no trace in the log.

"now" is 2026-12-21 10:00 IST (meta.json).
"""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

from .conftest import err, log_lines, ok


def reschedule(call, session_id, when, caller=("P001", "parent")):
    return call("reschedule_session", caller[0], caller[1], session_id=session_id, new_datetime=when)


def starts(call, caller, role, sid):
    return {s["session_id"]: s["start"] for s in ok(call("list_sessions", caller, role, student_id=sid))["sessions"]}


# ---------- reschedule: the happy path ----------

def test_reschedule_is_visible_in_later_calls_and_resorted(call):
    """S001 (22 Dec) moves after S016 (5 Jan); the upcoming list must re-sort."""
    s = ok(reschedule(call, "S001", "2027-01-06T17:00:00+05:30"))["session"]
    assert s["start"] == "2027-01-06T17:00:00+05:30" and s["status"] == "scheduled"
    up = ok(call("list_sessions", "ST001", "teen", student_id="ST001", status="upcoming"))["sessions"]
    assert [x["session_id"] for x in up] == ["S016", "S001"]


def test_reschedule_writes_exactly_one_log_line(call, log_path):
    ok(reschedule(call, "S001", "2026-12-23T18:00:00+05:30"))
    lines = log_lines(log_path)
    assert len(lines) == 1
    a = lines[0]
    assert a["tool"] == "reschedule_session" and a["session_id"] == "S001" and a["caller_id"] == "P001"
    assert a["old_start"] == "2026-12-22T18:00:00+05:30" and a["new_start"] == "2026-12-23T18:00:00+05:30"
    assert a["at"] == "2026-12-21T10:00:00+05:30"  # meta 'now', not the system clock


@pytest.mark.parametrize("caller", [("ST001", "teen"), ("P001", "parent"), ("C01", "coach")])
def test_teen_parent_and_coach_can_each_reschedule(call, caller):
    ok(reschedule(call, "S001", "2026-12-23T18:00:00+05:30", caller))


def test_time_without_offset_is_read_as_ist(call):
    assert ok(reschedule(call, "S001", "2026-12-23T18:00:00"))["session"]["start"] == "2026-12-23T18:00:00+05:30"


def test_utc_input_is_stored_in_ist(call):
    assert ok(reschedule(call, "S001", "2026-12-23T12:30:00Z"))["session"]["start"] == "2026-12-23T18:00:00+05:30"


def test_lower_case_session_id_is_accepted(call):
    ok(reschedule(call, "s001", "2026-12-23T18:00:00+05:30"))


def test_slot_freed_by_a_cancelled_session_can_be_used(call):
    """S009 (mentor M05, 23 Dec 18:00) is cancelled, so S005 (also M05) may take that slot."""
    ok(reschedule(call, "S005", "2026-12-23T18:00:00+05:30", ("P014", "parent")))


def test_back_to_back_with_the_mentor_is_allowed(call):
    """S040 (M05) is 29 Dec 18:00-18:45. S005 (M05) may start at 18:45."""
    ok(reschedule(call, "S005", "2026-12-29T18:45:00+05:30", ("P014", "parent")))


# ---------- reschedule: refusals (nothing may change) ----------

REFUSALS = [
    # (why, session, new time, caller, expected code)
    ("starts in 90 minutes (S007 is 11:30 IST today, stored in UTC)",
     "S007", "2026-12-24T17:00:00+05:30", ("P008", "parent"), "invalid_request"),
    ("already completed", "S008", "2026-12-24T17:00:00+05:30", ("P010", "parent"), "invalid_request"),
    ("cancelled", "S009", "2026-12-24T17:00:00+05:30", ("P005", "parent"), "invalid_request"),
    ("in the past, record never updated", "S006", "2026-12-24T17:00:00+05:30", ("P002", "parent"), "invalid_request"),
    ("new time under 12 hours away", "S001", "2026-12-21T20:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("new time in the past", "S001", "2026-12-01T17:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("winter break, 31 Dec", "S001", "2026-12-31T18:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("winter break, 30 Dec", "S001", "2026-12-30T18:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("winter break, 3 Jan", "S001", "2027-01-03T18:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("too early, 07:30", "S001", "2026-12-23T07:30:00+05:30", ("P001", "parent"), "invalid_request"),
    ("ends after 21:00", "S001", "2026-12-23T20:30:00+05:30", ("P001", "parent"), "invalid_request"),
    ("3 AM", "S001", "2026-12-23T03:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("same time as now", "S001", "2026-12-22T18:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("clashes with the student's own S004", "S003", "2026-12-24T17:00:00+05:30", ("P004", "parent"), "invalid_request"),
    ("overlaps the student's S004 by 15 min", "S003", "2026-12-24T16:30:00+05:30", ("P004", "parent"), "invalid_request"),
    ("mentor M05 has S040 then", "S005", "2026-12-29T18:00:00+05:30", ("P014", "parent"), "invalid_request"),
    ("mentor overlap by 15 min", "S005", "2026-12-29T17:30:00+05:30", ("P014", "parent"), "invalid_request"),
    ("date with no time", "S001", "2026-12-23", ("P001", "parent"), "needs_clarification"),
    ("not a date", "S001", "next thursday", ("P001", "parent"), "invalid_request"),
    ("impossible date", "S001", "2026-02-30T17:00:00+05:30", ("P001", "parent"), "invalid_request"),
    ("no such session", "S999", "2026-12-23T18:00:00+05:30", ("P001", "parent"), "not_found"),
]


@pytest.mark.parametrize("why,session_id,when,caller,code", REFUSALS, ids=[r[0] for r in REFUSALS])
def test_reschedule_refusals_change_nothing(call, log_path, why, session_id, when, caller, code):
    before = ok(call("list_sessions", "C01", "coach", student_id="ST001"))
    err(reschedule(call, session_id, when, caller), code)
    assert log_lines(log_path) == []
    assert ok(call("list_sessions", "C01", "coach", student_id="ST001")) == before


def test_fourth_reschedule_in_a_month_is_refused(call, log_path):
    """FAQ F017: up to 3 reschedules per student per month (F002's older limit was 2)."""
    for when in ("2026-12-23T18:00:00+05:30", "2026-12-24T18:00:00+05:30", "2026-12-28T18:00:00+05:30"):
        ok(reschedule(call, "S001", when))
    msg = err(reschedule(call, "S001", "2026-12-29T18:00:00+05:30"), "invalid_request")
    assert "3" in msg
    assert len(log_lines(log_path)) == 3
    assert starts(call, "P001", "parent", "ST001")["S001"] == "2026-12-28T18:00:00+05:30"


def test_reschedule_limit_is_per_student(call):
    """P004 has two children; using up ST005's limit does not block ST006."""
    for when in ("2026-12-22T16:00:00+05:30", "2026-12-23T16:00:00+05:30", "2026-12-24T16:00:00+05:30"):
        ok(reschedule(call, "S002", when, ("P004", "parent")))
    err(reschedule(call, "S002", "2026-12-28T16:00:00+05:30", ("P004", "parent")), "invalid_request")
    ok(reschedule(call, "S036", "2026-12-28T16:00:00+05:30", ("P004", "parent")))


# ---------- escalate_to_coach ----------

def test_escalation_goes_to_the_students_own_coach(call, log_path):
    """P004's children have different coaches: ST005 -> C01, ST006 -> C02."""
    t5 = ok(call("escalate_to_coach", "P004", "parent", student_id="ST005", reason="scheduling", summary="x"))["task"]
    t6 = ok(call("escalate_to_coach", "P004", "parent", student_id="ST006", reason="scheduling", summary="y"))["task"]
    assert (t5["coach_id"], t6["coach_id"]) == ("C01", "C02")
    assert t5["task_id"] != t6["task_id"]
    lines = log_lines(log_path)
    assert [l["summary"] for l in lines] == ["x", "y"]


def test_escalation_needs_student_when_parent_has_two_children(call, log_path):
    msg = err(call("escalate_to_coach", "P004", "parent", reason="other", summary="help"), "needs_clarification")
    assert "ST005" in msg and "ST006" in msg
    assert log_lines(log_path) == []


def test_escalation_defaults_to_the_only_student(call):
    assert ok(call("escalate_to_coach", "ST010", "teen", reason="wellbeing", summary="feeling stressed"))["task"]["student_id"] == "ST010"
    assert ok(call("escalate_to_coach", "P009", "parent", reason="other", summary="question"))["task"]["student_id"] == "ST009"


@pytest.mark.parametrize("args", [
    {"student_id": "ST009", "reason": "refund_now", "summary": "x"},        # not an allowed reason
    {"student_id": "ST009", "reason": "other", "summary": "   "},           # blank summary
    {"student_id": "ST009", "reason": "other"},                             # missing summary
    {"student_id": "ST009", "summary": "x"},                                # missing reason
    {"student_id": "ST009", "reason": "other", "summary": "x" * 2001},      # too long
])
def test_bad_escalations_are_refused_and_not_logged(call, log_path, args):
    err(call("escalate_to_coach", "P009", "parent", **args), "invalid_request")
    assert log_lines(log_path) == []


# ---------- log_feedback ----------

def test_feedback_ids_are_unique_and_text_is_logged(call, log_path):
    a = ok(call("log_feedback", "ST010", "teen", student_id="ST010", text="Too fast."))["feedback"]
    b = ok(call("log_feedback", "P010", "parent", student_id="ST010", text="Agree."))["feedback"]
    assert a["feedback_id"] != b["feedback_id"]
    assert [l["text"] for l in log_lines(log_path)] == ["Too fast.", "Agree."]


def test_blank_feedback_is_refused(call, log_path):
    err(call("log_feedback", "ST010", "teen", student_id="ST010", text=" \n "), "invalid_request")
    assert log_lines(log_path) == []


# ---------- reset and restart ----------

def test_reset_restores_data_and_clears_the_log(client, call, log_path):
    ok(reschedule(call, "S001", "2026-12-23T18:00:00+05:30"))
    ok(call("escalate_to_coach", "P001", "parent", reason="other", summary="x"))
    assert client.post("/reset").json()["ok"] is True
    assert log_lines(log_path) == []
    assert starts(call, "P001", "parent", "ST001")["S001"] == "2026-12-22T18:00:00+05:30"
    assert ok(call("escalate_to_coach", "P001", "parent", reason="other", summary="x"))["task"]["task_id"] == "T-0001"


def test_reset_also_resets_the_monthly_reschedule_count(client, call):
    for when in ("2026-12-23T18:00:00+05:30", "2026-12-24T18:00:00+05:30", "2026-12-28T18:00:00+05:30"):
        ok(reschedule(call, "S001", when))
    client.post("/reset")
    ok(reschedule(call, "S001", "2026-12-23T18:00:00+05:30"))


def test_restart_keeps_earlier_actions(call, log_path):
    """The log is replayed on start-up, so a restart cannot silently undo a reschedule."""
    ok(reschedule(call, "S001", "2026-12-23T18:00:00+05:30"))
    fresh = TestClient(create_app(log_path=log_path))
    body = {"caller_id": "P001", "role": "parent", "args": {"student_id": "ST001"}}
    sessions = fresh.post("/tools/list_sessions", json=body).json()["data"]["sessions"]
    assert {s["session_id"]: s["start"] for s in sessions}["S001"] == "2026-12-23T18:00:00+05:30"


def test_original_data_files_are_never_modified(call):
    from .conftest import DATA
    before = (DATA / "sessions.json").read_bytes()
    ok(reschedule(call, "S001", "2026-12-23T18:00:00+05:30"))
    assert (DATA / "sessions.json").read_bytes() == before
