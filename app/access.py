"""Who may act for which student. Every tool goes through these functions; no tool
decides access on its own.

- teen:   only themselves
- parent: the students linked to them (checked from both parents.json and students.json)
- coach:  the students assigned to them (checked from both coaches.json and students.json)

The caller's identity comes from the logged-in app, but we still check that the
caller_id really exists with that role. A model cannot widen access by passing a
different student_id: the student must be in the caller's own set.
"""

from dataclasses import dataclass

from .errors import ToolError
from .store import Store, norm_id

ROLES = ("teen", "parent", "coach")


@dataclass(frozen=True)
class Caller:
    id: str
    role: str
    student_ids: frozenset


def identify(store: Store, caller_id, role) -> Caller:
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id is required.")
    if not isinstance(role, str) or role.strip().lower() not in ROLES:
        raise ToolError("invalid_request", "role must be one of: teen, parent, coach.")
    cid, role = norm_id(caller_id), role.strip().lower()

    if role == "teen" and cid in store.students:
        allowed = {cid}
    elif role == "parent" and cid in store.parents:
        allowed = set(store.parents[cid]["student_ids"])
        allowed |= {s for s, st in store.students.items() if cid in st["parent_ids"]}
    elif role == "coach" and cid in store.coaches:
        allowed = set(store.coaches[cid]["student_ids"])
        allowed |= {s for s, st in store.students.items() if st["coach_id"] == cid}
    else:
        raise ToolError("forbidden", f"No {role} account with id {cid}.")
    return Caller(cid, role, frozenset(allowed & store.students.keys()))


def resolve_session(store: Store, caller: Caller, session_id) -> dict:
    """Return the session if the caller may act for its student. The refusal names only
    the session id the caller already had, never whose session it is."""
    sid = norm_id(session_id)
    session = store.sessions.get(sid)
    if session is None:
        raise ToolError("not_found", f"No session with id {sid}.")
    if session["student_id"] not in caller.student_ids:
        raise ToolError("forbidden", f"This caller cannot access session {sid}.")
    return session


def resolve_student(store: Store, caller: Caller, student_id) -> dict:
    """Return the student record if the caller may act for it.

    If student_id is left out and the caller acts for exactly one student (a teen, or a
    parent with one child), that student is used. Otherwise we ask, rather than guess.
    """
    if student_id is None:
        if len(caller.student_ids) == 1:
            return store.students[next(iter(caller.student_ids))]
        names = ", ".join(f"{store.students[s]['name']} ({s})" for s in sorted(caller.student_ids))
        raise ToolError("needs_clarification",
                        f"Which student? Pass student_id. This caller can act for: {names}.")

    sid = norm_id(student_id)
    if sid not in store.students:
        raise ToolError("not_found", f"No student with id {sid}.")
    if sid not in caller.student_ids:
        raise ToolError("forbidden", f"This caller cannot access student {sid}.")
    return store.students[sid]
