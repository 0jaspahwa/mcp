"""Loads the raw JSON files, cleans them once, and holds the live state.

Cleaning happens here and only here, so the tools never see messy data:
- IDs are trimmed and upper-cased ("st003" -> "ST003").
- Names are trimmed; an all-lower-case name is title-cased (" aarav khanna" -> "Aarav Khanna").
- Session times are converted to IST (+05:30); "Z" times become local times.
- Duplicate session records are dropped (S057 appears twice).
- Progress-log dates in DD/MM/YYYY are converted to dates.
- Internal session notes, phones, emails and `logged_by` are not loaded at all,
  so no tool can return them by mistake.
- An FAQ that has a newer entry with the same question is dropped (F002 -> F017, F003 -> F018).

State changes are never written back to data/. Every successful action is appended to
actions_log.jsonl, and on start-up the log is replayed on top of the clean data, so a
restart keeps earlier reschedules. /reset reloads the files and empties the log.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving


def norm_id(value):
    return value.strip().upper() if isinstance(value, str) else value


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    return name.title() if name == name.lower() else name


def parse_datetime(text: str) -> datetime:
    """ISO 8601 with an offset or 'Z'. Returns an IST datetime."""
    dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"no timezone in {text!r}")
    return dt.astimezone(IST)


def format_datetime(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat()


def parse_log_date(text: str):
    """Progress logs use YYYY-MM-DD and sometimes DD/MM/YYYY. Returns None if neither."""
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def _faq_key(question: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", question.lower()).strip()


class Store:
    def __init__(self, data_dir: Path, log_path: Path):
        self.data_dir = Path(data_dir)
        self.log_path = Path(log_path)
        self.load()

    # ---------- loading ----------

    def _read(self, name):
        with open(self.data_dir / name, encoding="utf-8") as f:
            return json.load(f)

    def load(self):
        """Clean load from data/, then replay the action log on top."""
        meta = self._read("meta.json")
        self.now = parse_datetime(meta["now"])

        self.students = {}
        for s in self._read("students.json"):
            sid = norm_id(s["student_id"])
            self.students[sid] = {
                "student_id": sid,
                "name": clean_name(s["name"]),
                "grade": s["grade"],
                "coach_id": norm_id(s["coach_id"]),
                "parent_ids": [norm_id(p) for p in s.get("parent_ids", [])],
                "status": s["status"],
            }

        self.parents = {norm_id(p["parent_id"]): {"student_ids": [norm_id(x) for x in p["student_ids"]]}
                        for p in self._read("parents.json")}
        self.coaches = {norm_id(c["coach_id"]): {"student_ids": [norm_id(x) for x in c["student_ids"]]}
                        for c in self._read("coaches.json")}

        self.sessions = {}
        for s in self._read("sessions.json"):
            sid = norm_id(s["session_id"])
            if sid in self.sessions:  # duplicate row: keep the first
                continue
            summary = (s.get("summary_for_family") or "").strip() or None
            self.sessions[sid] = {
                "session_id": sid,
                "student_id": norm_id(s["student_id"]),
                "mentor_id": norm_id(s["mentor_id"]),  # used for clash checks, never returned
                "mentor_name": s["mentor_name"],
                "type": s["type"],
                "start": parse_datetime(s["start"]),
                "duration_min": s["duration_min"],
                "status": s["status"],
                "summary": summary,
            }

        self.progress = []
        for p in self._read("progress_logs.json"):
            self.progress.append({
                "log_id": norm_id(p["log_id"]),
                "student_id": norm_id(p["student_id"]),
                "date": parse_log_date(p["date"]),  # None if unreadable
                "text": p["text"].strip(),
            })

        self.roadmaps = {norm_id(r["student_id"]): r for r in self._read("roadmaps.json")}

        newest = {}
        for f in self._read("faqs.json"):
            key = _faq_key(f["question"])
            if key not in newest or f["updated_at"] > newest[key]["updated_at"]:
                newest[key] = f
        self.faqs = sorted(newest.values(), key=lambda f: f["faq_id"])

        self.actions = []
        self._replay_log()

    def _replay_log(self):
        if not self.log_path.exists():
            return
        with open(self.log_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    self._apply(json.loads(line))

    def _apply(self, action):
        self.actions.append(action)
        if action["tool"] == "reschedule_session":
            self.sessions[action["session_id"]]["start"] = parse_datetime(action["new_start"])

    def reset(self):
        self.log_path.unlink(missing_ok=True)
        self.load()

    # ---------- writing ----------

    def record_action(self, action: dict):
        """Append to the log first, then apply in memory."""
        action = {"at": format_datetime(self.now), **action}
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(action) + "\n")
        self._apply(action)
        return action

    def count_actions(self, tool: str, **match) -> int:
        return sum(1 for a in self.actions
                   if a["tool"] == tool and all(a.get(k) == v for k, v in match.items()))

    def next_id(self, tool: str, prefix: str) -> str:
        return f"{prefix}-{self.count_actions(tool) + 1:04d}"
