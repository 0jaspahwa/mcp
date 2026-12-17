"""Messy data, found by reading the files. Each test names the record it is about."""

from .conftest import err, ok, raw


# ---------- students ----------

def test_name_with_stray_space_and_lower_case_is_cleaned(call):
    """ST011 is stored as ' aarav khanna'."""
    s = ok(call("list_students", "P011", "parent"))["students"][0]
    assert s["name"] == "Aarav Khanna"


def test_ambiguous_first_name_returns_every_match(call):
    """Two students called Aarav (ST003, ST011), both coached by C02. The model must ask, not pick."""
    ids = [s["student_id"] for s in ok(call("list_students", "C02", "coach", name="aarav"))["students"]]
    assert ids == ["ST003", "ST011"]


def test_name_filter_is_case_and_space_insensitive(call):
    ids = [s["student_id"] for s in ok(call("list_students", "C02", "coach", name="  KHANNA  aarav "))["students"]]
    assert ids == ["ST011"]


def test_name_with_no_match_says_so(call):
    data = ok(call("list_students", "C01", "coach", name="Nobody"))
    assert data["students"] == [] and data["message"]


def test_paused_student_is_listed_as_paused(call):
    assert ok(call("list_students", "P013", "parent"))["students"][0]["status"] == "paused"


# ---------- sessions ----------

COACH_OF = {s["student_id"]: s["coach_id"] for s in raw("students.json")}


def sessions(call, sid, status=None):
    """list_sessions as the student's own coach."""
    args = {"student_id": sid} if status is None else {"student_id": sid, "status": status}
    return ok(call("list_sessions", COACH_OF[sid], "coach", **args))["sessions"]


def test_duplicate_session_row_appears_once(call):
    """S057 is in sessions.json twice."""
    ids = [s["session_id"] for s in sessions(call, "ST012")]
    assert ids.count("S057") == 1


def test_utc_times_are_converted_to_ist(call):
    """S007 is stored as 2026-12-21T06:00:00Z = 11:30 IST, 90 minutes after 'now'."""
    up = sessions(call, "ST007", "upcoming")
    assert up[0]["session_id"] == "S007"
    assert up[0]["start"] == "2026-12-21T11:30:00+05:30"


def test_utc_time_on_completed_session_converted(call):
    s008 = next(s for s in sessions(call, "ST010") if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30"


def test_sessions_sorted_by_real_time_not_by_string(call):
    starts = [s["start"] for s in sessions(call, "ST007")]
    assert starts == sorted(starts)


def test_cancelled_future_session_is_not_upcoming(call):
    """S009 (ST004) is in the future but cancelled. 'Upcoming' must not offer it as the next session."""
    up = [s["session_id"] for s in sessions(call, "ST004", "upcoming")]
    assert "S009" not in up and up == ["S028"]
    every = {s["session_id"]: s["status"] for s in sessions(call, "ST004")}
    assert every["S009"] == "cancelled"


def test_past_session_never_marked_done_is_unconfirmed(call):
    """S006 was on 15 Dec but still says 'scheduled'. Presenting it as scheduled would be wrong."""
    past = {s["session_id"]: s for s in sessions(call, "ST002", "past")}
    assert past["S006"]["status"] == "unconfirmed" and past["S006"]["note"]
    assert "S006" not in [s["session_id"] for s in sessions(call, "ST002", "upcoming")]


def test_session_in_winter_break_carries_a_warning(call):
    """S068 (ST015) is on 3 Jan, inside the 30 Dec - 3 Jan break (FAQ F016)."""
    s = sessions(call, "ST015", "upcoming")[0]
    assert s["session_id"] == "S068" and "winter break" in s["note"]


def test_empty_and_null_summaries_are_both_null(call):
    """S011 has null notes, upcoming sessions have ''. Both mean 'no summary'."""
    every = {s["session_id"]: s for s in sessions(call, "ST009")}
    assert every["S011"]["summary"] is None
    assert every["S048"]["summary"] is None


def test_upcoming_and_past_split_every_session_except_cancelled_future(call):
    for sid in ("ST001", "ST002", "ST004", "ST007"):
        every = {s["session_id"] for s in sessions(call, sid)}
        split = {s["session_id"] for s in sessions(call, sid, "upcoming")} | \
                {s["session_id"] for s in sessions(call, sid, "past")}
        assert split <= every
        assert every - split <= {"S009"}


# ---------- progress logs ----------

def test_lower_case_student_id_in_log_is_matched(call):
    """L010 is stored with student_id 'st003'."""
    ids = [e["log_id"] for e in ok(call("get_progress", "P003", "parent", student_id="ST003"))["entries"]]
    assert "L010" in ids


def test_dd_mm_yyyy_dates_are_read_correctly_and_sorted(call):
    """L006 is '17/12/2026'; L023 '07/12/2026' must be 7 December, not 12 July."""
    e = ok(call("get_progress", "P002", "parent", student_id="ST002"))["entries"]
    assert [x["log_id"] for x in e] == ["L008", "L007", "L005", "L006", "L057"]
    assert next(x for x in e if x["log_id"] == "L006")["date"] == "2026-12-17"
    e6 = ok(call("get_progress", "P004", "parent", student_id="ST006", **{"from": "2026-12-01", "to": "2026-12-31"}))
    assert [(x["log_id"], x["date"]) for x in e6["entries"]] == [("L023", "2026-12-07")]


def test_date_range_is_inclusive_on_both_ends(call):
    e = ok(call("get_progress", "P012", "parent", student_id="ST012", **{"from": "2026-12-05", "to": "2026-12-10"}))
    assert [x["log_id"] for x in e["entries"]] == ["L046", "L047"]


def test_logged_by_is_not_returned(call):
    e = ok(call("get_progress", "P001", "parent", student_id="ST001"))["entries"][0]
    assert set(e) == {"log_id", "student_id", "date", "text"}


def test_from_after_to_is_rejected(call):
    err(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "2026-12-10", "to": "2026-12-01"}),
        "invalid_request")


def test_impossible_dates_are_rejected(call):
    err(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "2026-02-30"}), "invalid_request")
    err(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "17/12/2026"}), "invalid_request")


def test_student_with_no_logs_gets_an_empty_list(call):
    """ST015 joined on 14 Dec and has no progress entries yet."""
    assert ok(call("get_progress", "P015", "parent", student_id="ST015"))["entries"] == []


# ---------- roadmaps ----------

def test_student_without_roadmap_is_not_found_not_empty(call):
    """ST015 has no roadmap. An empty goal list would read as 'nothing left to do'."""
    err(call("get_roadmap", "P015", "parent", student_id="ST015"), "not_found")


def test_stale_done_milestone_contradicted_by_newer_log_is_unconfirmed(call):
    """Roadmap (1 Dec) says ST002 'Build the first prototype' is done; log L057 (18 Dec) says pending."""
    data = ok(call("get_roadmap", "P002", "parent", student_id="ST002"))
    m = next(m for g in data["goals"] for m in g["milestones"] if m["milestone_id"] == "ST002-G1-M2")
    assert m["status"] == "unconfirmed" and "2026-12-18" in m["note"]
    assert data["warnings"]


def test_roadmap_without_conflicts_has_no_warnings(call):
    data = ok(call("get_roadmap", "ST003", "teen", student_id="ST003"))
    assert "warnings" not in data
    statuses = {m["status"] for g in data["goals"] for m in g["milestones"]}
    assert statuses <= {"done", "in_progress", "not_started"}


# ---------- FAQs ----------

def faq_ids(call, query, caller=("ST004", "teen")):
    return [r["faq_id"] for r in ok(call("search_faqs", caller[0], caller[1], query=query))["results"]]


def test_conflicting_reschedule_policy_returns_only_the_newer_one(call):
    """F002 (2025: 24 h, 2/month) vs F017 (2026: 12 h, 3/month)."""
    ids = faq_ids(call, "how do I reschedule a session")
    assert ids[0] == "F017" and "F002" not in ids


def test_conflicting_refund_policy_returns_only_the_newer_one(call):
    ids = faq_ids(call, "what is the refund policy")
    assert ids[0] == "F018" and "F003" not in ids


def test_superseded_faqs_never_appear_for_any_query(call):
    for q in ("reschedule", "refund", "notice hours", "30 days of joining", "24 hours notice"):
        ids = faq_ids(call, q, ("C01", "coach"))
        assert "F002" not in ids and "F003" not in ids


def test_faq_matches_common_phrasings(call):
    cases = {
        "how long is a mentor session": "F004",
        "can we move thursday's session": "F017",
        "is there a winter break": "F016",
        "can I change my mentor": "F010",
        "when are workshops held": "F009",
        "is my data safe": "F019",
        "sibling discount": "F015",
        "what is the alcovia programme": "F001",
    }
    for q, want in cases.items():
        assert faq_ids(call, q)[:1] == [want], q


def test_faq_does_not_guess_when_nothing_answers(call):
    """No FAQ states the programme price. A near miss (F014 payment methods, F015 discount) would be a wrong answer."""
    for q in ("how much does the programme cost", "what is the coach's phone number", "is there a summer camp"):
        data = ok(call("search_faqs", "P001", "parent", query=q))
        assert data["results"] == [] and data["message"], q


def test_faq_result_shape(call):
    r = ok(call("search_faqs", "ST004", "teen", query="how long is a mentor session"))["results"][0]
    assert set(r) == {"faq_id", "question", "answer", "updated_at"}
