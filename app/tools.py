"""The eight tools. Each one is a spec (name, description, JSON schema) plus a handler.

`call_tool` is the only way in, and it always runs the same steps in the same order:
    1. tool exists              -> else not_found
    2. caller identity is real  -> access.identify (forbidden / invalid_request)
    3. args match the schema    -> the same schema GET /tools shows (invalid_request)
    4. handler runs; any student it touches goes through access.resolve_student
"""

import re
from datetime import date, datetime, timedelta

from jsonschema import Draft202012Validator

from . import faq_search
from .access import Caller, identify, resolve_session, resolve_student
from .errors import ToolError
from .store import IST, Store, format_datetime

# ---------- business rules (from the data; see README) ----------

RESCHEDULE_NOTICE = timedelta(hours=12)   # FAQ F017 (newer than F002, which said 24 h)
RESCHEDULES_PER_MONTH = 3                 # FAQ F017 (F002 said 2)
SESSION_HOURS = (8, 21)                   # assumption: sessions start >= 08:00 and end <= 21:00 IST
ESCALATION_REASONS = [
    "mentor_change", "scheduling", "academic_progress", "wellbeing",
    "safety", "complaint", "billing", "pause_request", "other",
]
PENDING_WORDS = ("pending", "not submitted", "not done", "not yet", "not finished",
                 "not started", "incomplete")


def in_winter_break(d: date) -> bool:
    """FAQ F016: no sessions from 30 December to 3 January."""
    return (d.month == 12 and d.day >= 30) or (d.month == 1 and d.day <= 3)


# ---------- shared views ----------

STUDENT_ID_ARG = {
    "type": "string", "minLength": 1,
    "description": "Student id, e.g. 'ST012'. Get it from list_students. "
                   "May be left out only when the caller acts for exactly one student "
                   "(a teen, or a parent with one child).",
}


def student_view(st):
    return {k: st[k] for k in ("student_id", "name", "grade", "coach_id", "status")}


def session_view(store: Store, s: dict) -> dict:
    view = {
        "session_id": s["session_id"],
        "student_id": s["student_id"],
        "type": s["type"],
        "mentor_name": s["mentor_name"],
        "start": format_datetime(s["start"]),
        "duration_min": s["duration_min"],
        "status": s["status"],
        "summary": s["summary"],
    }
    notes = []
    if s["status"] == "scheduled" and s["start"] < store.now:
        view["status"] = "unconfirmed"
        notes.append("This session's time has passed but its record was never updated, "
                     "so we cannot say whether it happened. The coach can confirm.")
    if s["status"] == "scheduled" and s["start"] >= store.now and in_winter_break(s["start"].date()):
        notes.append("This date falls in the winter break (30 Dec - 3 Jan) when no sessions run. "
                     "Treat the booking as doubtful and suggest checking with the coach.")
    if notes:
        view["note"] = " ".join(notes)
    return view


# ---------- read tools ----------

def list_students(store: Store, caller: Caller, args: dict):
    words = (args.get("name") or "").lower().split()
    rows = []
    for sid in sorted(caller.student_ids):
        st = store.students[sid]
        name_words = st["name"].lower().split()
        if all(any(n.startswith(w) for n in name_words) for w in words):
            rows.append(student_view(st))
    data = {"students": rows}
    if words and not rows:
        data["message"] = "No student with that name among the students this caller can act for."
    return data


def get_roadmap(store: Store, caller: Caller, args: dict):
    st = resolve_student(store, caller, args.get("student_id"))
    sid = st["student_id"]
    rm = store.roadmaps.get(sid)
    if rm is None:
        raise ToolError("not_found", f"{st['name']} ({sid}) has no roadmap yet. Do not describe one; "
                                     "the coach sets it up after onboarding.")

    updated = date.fromisoformat(rm["updated_at"])
    later_logs = [p for p in store.progress
                  if p["student_id"] == sid and p["date"] and p["date"] > updated]
    warnings, goals = [], []
    for g in rm["goals"]:
        milestones = []
        for m in g["milestones"]:
            m = {k: m[k] for k in ("milestone_id", "title", "status", "due_date")}
            if m["status"] == "done":
                for log in later_logs:
                    text = log["text"].lower()
                    if m["title"].lower() in text and any(w in text for w in PENDING_WORDS):
                        m["status"] = "unconfirmed"
                        m["note"] = (f"The roadmap (updated {rm['updated_at']}) marks this done, but a "
                                     f"progress log on {log['date']} says: \"{log['text'].rstrip('.')}\". "
                                     "Do not report it as done; the coach can confirm.")
                        warnings.append(f"{m['milestone_id']}: {m['note']}")
            milestones.append(m)
        goals.append({"goal_id": g["goal_id"], "title": g["title"], "milestones": milestones})

    data = {"student_id": sid, "updated_at": rm["updated_at"], "goals": goals}
    if warnings:
        data["warnings"] = warnings
    return data


def list_sessions(store: Store, caller: Caller, args: dict):
    sid = resolve_student(store, caller, args.get("student_id"))["student_id"]
    status = args.get("status")
    rows = [s for s in store.sessions.values() if s["student_id"] == sid]
    if status == "upcoming":
        rows = [s for s in rows if s["start"] >= store.now and s["status"] == "scheduled"]
    elif status == "past":
        rows = [s for s in rows if s["start"] < store.now]
    rows.sort(key=lambda s: (s["start"], s["session_id"]))
    return {"sessions": [session_view(store, s) for s in rows]}


def _parse_day(args, key):
    value = args.get(key)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError("invalid_request", f"{key} must be a real date in YYYY-MM-DD form, got {value!r}.")


def get_progress(store: Store, caller: Caller, args: dict):
    sid = resolve_student(store, caller, args.get("student_id"))["student_id"]
    start, end = _parse_day(args, "from"), _parse_day(args, "to")
    if start and end and start > end:
        raise ToolError("invalid_request", f"'from' ({start}) is after 'to' ({end}).")
    rows = [p for p in store.progress if p["student_id"] == sid and p["date"]
            and (start is None or p["date"] >= start) and (end is None or p["date"] <= end)]
    rows.sort(key=lambda p: (p["date"], p["log_id"]))
    return {"entries": [{"log_id": p["log_id"], "student_id": p["student_id"],
                         "date": p["date"].isoformat(), "text": p["text"]} for p in rows]}


def search_faqs(store: Store, caller: Caller, args: dict):
    visible = [f for f in store.faqs if f["audience"] == "all" or caller.role == "coach"]
    hits = faq_search.search(visible, args["query"])
    data = {"results": [{k: f[k] for k in ("faq_id", "question", "answer", "updated_at")} for f in hits]}
    if not hits:
        data["message"] = ("No FAQ answers this. Do not guess an answer; say you don't know and "
                           "offer escalate_to_coach.")
    return data


# ---------- action tools ----------

def _parse_new_datetime(value: str) -> datetime:
    if not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", value.strip()):
        if re.match(r"^\d{4}-\d{2}-\d{2}$", value.strip()):
            raise ToolError("needs_clarification", "new_datetime has a date but no time. Ask the user what time.")
        raise ToolError("invalid_request", f"new_datetime must be ISO 8601, e.g. 2026-12-28T17:30:00+05:30; got {value!r}.")
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ToolError("invalid_request", f"new_datetime is not a real date and time: {value!r}.")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)  # the programme runs on IST (meta.json)
    return dt.astimezone(IST)


def _overlaps(a_start, a_min, b_start, b_min):
    return a_start < b_start + timedelta(minutes=b_min) and b_start < a_start + timedelta(minutes=a_min)


def reschedule_session(store: Store, caller: Caller, args: dict):
    session = resolve_session(store, caller, args["session_id"])  # access check before anything else
    sid, student = session["session_id"], store.students[session["student_id"]]
    now, start, dur = store.now, session["start"], session["duration_min"]

    def refuse(msg):
        raise ToolError("invalid_request", msg + " Nothing was changed.")

    if student["status"] != "active":
        refuse(f"{student['name']}'s programme is {student['status']}; sessions cannot be rescheduled.")
    if session["status"] != "scheduled" or start < now:
        state = session["status"] if session["status"] != "scheduled" else "in the past"
        refuse(f"Session {sid} is {state}; only upcoming scheduled sessions can be moved.")
    if start - now < RESCHEDULE_NOTICE:
        refuse(f"Session {sid} starts at {format_datetime(start)}, less than 12 hours from now. "
               "Rescheduling needs at least 12 hours' notice; the family should contact the coach.")

    new = _parse_new_datetime(args["new_datetime"])
    if new == start:
        refuse(f"Session {sid} is already at {format_datetime(start)}.")
    if new - now < RESCHEDULE_NOTICE:
        refuse("The new time must be at least 12 hours from now.")
    if in_winter_break(new.date()):
        refuse("No sessions run during the winter break (30 December to 3 January).")
    end = new + timedelta(minutes=dur)
    if new.hour < SESSION_HOURS[0] or (end.hour, end.minute) > (SESSION_HOURS[1], 0) or end.date() != new.date():
        refuse("Sessions must start at or after 08:00 and end by 21:00 IST.")

    for other in store.sessions.values():
        if other is session or other["status"] != "scheduled":
            continue
        if not _overlaps(new, dur, other["start"], other["duration_min"]):
            continue
        if other["student_id"] == student["student_id"]:
            refuse(f"The new time clashes with the student's session {other['session_id']} "
                   f"at {format_datetime(other['start'])}.")
        if other["mentor_id"] == session["mentor_id"]:
            refuse(f"The mentor, {session['mentor_name']}, already has a session at that time.")

    month = now.strftime("%Y-%m")
    done = [a for a in store.actions if a["tool"] == "reschedule_session"
            and a["student_id"] == student["student_id"] and a["at"][:7] == month]
    if len(done) >= RESCHEDULES_PER_MONTH:
        refuse(f"{student['name']} has already rescheduled {len(done)} sessions this month; "
               f"the limit is {RESCHEDULES_PER_MONTH}.")

    store.record_action({
        "tool": "reschedule_session", "action_id": store.next_id("reschedule_session", "RS"),
        "caller_id": caller.id, "role": caller.role, "student_id": student["student_id"],
        "session_id": sid, "old_start": format_datetime(start), "new_start": format_datetime(new),
    })
    return {"session": session_view(store, session)}


def escalate_to_coach(store: Store, caller: Caller, args: dict):
    student = resolve_student(store, caller, args.get("student_id"))
    task = {
        "task_id": store.next_id("escalate_to_coach", "T"),
        "student_id": student["student_id"],
        "coach_id": student["coach_id"],
        "reason": args["reason"],
    }
    store.record_action({"tool": "escalate_to_coach", "caller_id": caller.id, "role": caller.role,
                         **task, "summary": args["summary"].strip()})
    return {"task": task}


def log_feedback(store: Store, caller: Caller, args: dict):
    student = resolve_student(store, caller, args.get("student_id"))
    fb = {"feedback_id": store.next_id("log_feedback", "FB"), "student_id": student["student_id"]}
    store.record_action({"tool": "log_feedback", "caller_id": caller.id, "role": caller.role,
                         **fb, "text": args["text"].strip()})
    return {"feedback": fb}


# ---------- specs: what a model reads in GET /tools ----------

NON_BLANK = {"type": "string", "pattern": r"\S"}


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TOOLS = [
    {
        "name": "list_students",
        "description": (
            "List the students the current user can act for: a teen gets only themselves, a parent "
            "gets their own children, a coach gets their assigned students. Use it to turn a name "
            "('how is Anaya doing?') into a student_id before calling other tools. If two students "
            "match a name, ask the user which one. An empty list means no such student is visible "
            "to this user; never guess an id."),
        "input_schema": _schema({
            "name": {**NON_BLANK, "maxLength": 100,
                     "description": "Optional. First name, last name or both; case does not matter."},
        }),
        "handler": list_students,
    },
    {
        "name": "get_roadmap",
        "description": (
            "Get a student's roadmap: goals, each with milestones (status done / in_progress / "
            "not_started, and a due date). Use for 'what's left on the roadmap?' or 'what is due "
            "next?'. A milestone with status 'unconfirmed' has conflicting records; read its note "
            "and do not call it done. not_found means the student has no roadmap yet."),
        "input_schema": _schema({"student_id": STUDENT_ID_ARG}),
        "handler": get_roadmap,
    },
    {
        "name": "list_sessions",
        "description": (
            "List a student's mentor sessions, earliest first, times in IST (+05:30). "
            "status='upcoming' returns only future sessions that are still scheduled (use it for "
            "'when is my next session?'); status='past' returns sessions that have already started, "
            "with the family summary when there is one; leave status out for everything, including "
            "cancelled sessions. If a session has a 'note', pass that caveat on to the user."),
        "input_schema": _schema({
            "student_id": STUDENT_ID_ARG,
            "status": {"type": ["string", "null"], "enum": ["upcoming", "past", None],
                       "description": "Optional. 'upcoming' or 'past'. Leave out for all sessions."},
        }),
        "handler": list_sessions,
    },
    {
        "name": "get_progress",
        "description": (
            "Get the dated progress entries that coaches log for a student, oldest first. "
            "'from' and 'to' are optional and inclusive (YYYY-MM-DD). An empty list means nothing "
            "was logged in that range; say so rather than inventing progress."),
        "input_schema": _schema({
            "student_id": STUDENT_ID_ARG,
            "from": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                     "description": "Optional start date, YYYY-MM-DD, inclusive."},
            "to": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$",
                   "description": "Optional end date, YYYY-MM-DD, inclusive."},
        }),
        "handler": get_progress,
    },
    {
        "name": "search_faqs",
        "description": (
            "Search the programme FAQs (policies on rescheduling, refunds, payments, breaks, "
            "workshops, mentors, privacy and so on). Pass the user's question in plain words. "
            "Answer only from the returned text, and mention updated_at if the user relies on it. "
            "Where two versions of a policy existed, only the newest is returned. An empty "
            "'results' list means the FAQs do not cover it: say you don't know and offer "
            "escalate_to_coach instead of guessing."),
        "input_schema": _schema({"query": {**NON_BLANK, "maxLength": 300,
                                           "description": "The question, e.g. 'how long is a mentor session'."}},
                                ["query"]),
        "handler": search_faqs,
    },
    {
        "name": "reschedule_session",
        "description": (
            "Move one upcoming session to a new time. This changes a real family's calendar, so "
            "call it only after the user has confirmed the exact new date and time. Get "
            "session_id from list_sessions. Rules, enforced here: only scheduled future sessions; "
            "at least 12 hours' notice for both the old and the new time; at most 3 reschedules per "
            "student per month; no sessions 30 Dec - 3 Jan; the session must fit between 08:00 and "
            "21:00 IST; no clash with the student's or the mentor's other sessions. A refusal "
            "(invalid_request) means nothing changed; tell the user why. needs_clarification means "
            "ask the user for the missing detail."),
        "input_schema": _schema({
            "session_id": {**NON_BLANK, "description": "e.g. 'S005', from list_sessions."},
            "new_datetime": {**NON_BLANK, "description":
                             "New start, ISO 8601 with offset, e.g. '2026-12-28T17:30:00+05:30'. "
                             "A time without an offset is read as IST."},
        }, ["session_id", "new_datetime"]),
        "handler": reschedule_session,
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create a task for the student's guidance coach. Use it when the user needs a person: "
            "a mentor change, a scheduling problem the rules block, a worry about the student's "
            "wellbeing or safety, a complaint, billing, a pause request, or a question the tools "
            "cannot answer. Nothing is sent to the user; tell them the coach will follow up. Do not "
            "copy unrelated personal data into the summary."),
        "input_schema": _schema({
            "student_id": STUDENT_ID_ARG,
            "reason": {"type": "string", "enum": ESCALATION_REASONS,
                       "description": "The closest category. Use 'other' if none fits."},
            "summary": {**NON_BLANK, "maxLength": 2000,
                        "description": "What the coach needs to know and what the user wants, in a few sentences."},
        }, ["reason", "summary"]),
        "handler": escalate_to_coach,
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback or a complaint about the programme, a session or a workshop, in the "
            "user's own words. Use escalate_to_coach instead (or as well) if someone needs to act "
            "on it."),
        "input_schema": _schema({
            "student_id": STUDENT_ID_ARG,
            "text": {**NON_BLANK, "maxLength": 2000, "description": "The feedback, as the user said it."},
        }, ["text"]),
        "handler": log_feedback,
    },
]

TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}
VALIDATORS = {t["name"]: Draft202012Validator(t["input_schema"]) for t in TOOLS}

ERROR_CODES = {
    "forbidden": "The user may not see or act on this. Do not retry with other ids; tell the user you can't help with that.",
    "not_found": "The id or record does not exist. Check the id with a list tool; do not invent one.",
    "invalid_request": "Bad arguments, or an action refused by a programme rule. The message says which. Nothing was changed.",
    "needs_clarification": "Ask the user the question in the message, then call again.",
}


def describe_tools():
    return {
        "tools": [{k: t[k] for k in ("name", "description", "input_schema")} for t in TOOLS],
        "error_codes": ERROR_CODES,
    }


def call_tool(store: Store, name: str, payload) -> dict:
    try:
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            raise ToolError("not_found", f"No tool named {name!r}. Tools: {', '.join(TOOLS_BY_NAME)}.")
        if not isinstance(payload, dict):
            raise ToolError("invalid_request", "Body must be a JSON object with caller_id, role and args.")
        caller = identify(store, payload.get("caller_id"), payload.get("role"))
        args = payload.get("args")
        args = {} if args is None else args
        if not isinstance(args, dict):
            raise ToolError("invalid_request", "args must be a JSON object.")
        errors = sorted(VALIDATORS[name].iter_errors(args), key=lambda e: list(e.path))
        if errors:
            e = errors[0]
            where = ".".join(str(p) for p in e.path) or "args"
            raise ToolError("invalid_request", f"{where}: {e.message}")
        return {"ok": True, "data": tool["handler"](store, caller, args)}
    except ToolError as e:
        return {"ok": False, "error": {"code": e.code, "message": e.message}}
