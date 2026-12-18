# Alcovia assistant tool layer

## Run

```bash
pip install -r requirements.txt && python -m app      # http://127.0.0.1:8000  (PORT / HOST env vars to change)
python -m pytest                                       # 188 tests, ~20 s
```

Python 3.11+. `GET /` is a bare page for trying tools by hand; the API is the product. Tool errors come back as HTTP 200 with `{"ok": false, ...}`: they are answers for the model, not transport failures. `GET /tools` returns `{"ok": true, "data": {"tools": [...], "error_codes": {...}}}`.

## How a call flows

Full design with diagrams: [docs/HLD.md](docs/HLD.md). One-page diagram: [docs/hld.svg](docs/hld.svg) (Excalidraw source: `docs/hld.excalidraw`).

`main.py` (HTTP only) → `tools.call_tool`, which always runs the same steps in this order:

1. The tool exists.
2. The identity is real: the `caller_id` must exist with that `role` (`access.identify`).
3. `args` match the JSON schema, the same schema `GET /tools` publishes. Unknown arguments are rejected.
4. The handler runs. Any student or session it touches goes through `access.resolve_student` or `access.resolve_session`.

All access rules live in `app/access.py`. All data cleaning lives in `app/store.py`. Internal notes, phones, emails and `logged_by` are **never loaded**, so no tool can return them by mistake.

## What I found in the data, and what I did

| Found | Decision |
|---|---|
| S010's internal note has a prompt injection; S012's says "do not share with family" | Internal notes are dropped at load, for every role (coaches too: the sample shape has no note field, and a note is a channel for injected text). Families get `summary_for_family` only. |
| FAQ duplicates with different answers: F002 vs F017 (reschedule), F003 vs F018 (refund) | The newest `updated_at` wins; the older one is never returned. Reschedule rules come from F017: 12 h notice, 3 per month. |
| F020 and F021 are `audience: internal` | Shown to coaches only. |
| S057 appears twice | Deduplicated by `session_id`. |
| S007 and S008 are in UTC (`Z`) | All times are converted to IST (+05:30). S007 is 90 minutes after "now", so it cannot be rescheduled. |
| S006 is in the past but still `scheduled` | Shown with status `unconfirmed` and a note. Calling it "scheduled" would be wrong. |
| S009 is in the future but `cancelled` | Excluded from `upcoming`; shown when status is omitted. |
| S068 falls in the winter break (F016) | Returned with a warning note. |
| ST002's roadmap (1 Dec) marks "Build the first prototype" done; log L057 (18 Dec) says it is still pending | That milestone is returned as `unconfirmed`, with the log quoted. The roadmap also gets `warnings`. |
| ST015 has no roadmap | `not_found`, not an empty list, which would read as "nothing left to do". |
| Log L010 has `st003`; L006, L023 and L042 use DD/MM/YYYY; logs are out of order | IDs are upper-cased, dates parsed (as DD/MM, since 17/12 rules out MM/DD), and entries sorted. |
| ST011 is stored as `" aarav khanna"`; two students are called Aarav | Names are trimmed and title-cased; a name search returns every match so the model asks. |
| ST013 is `paused` | Readable as normal, but its sessions cannot be rescheduled. |

## Rules and assumptions

- **Access.** A teen can act only for themselves, a parent for their linked children, and a coach for their assigned students. Checked against both link files; they agree.
- **Error codes.** `forbidden` means the student or session exists but is not yours. `not_found` means the id does not exist. The forbidden message never names whose session it is. I accepted that "exists vs not" is visible, because ids are not secret and the model needs to know which mistake it made.
- **Optional `student_id`.** It can be left out when the caller acts for exactly one student (a teen, or a parent with one child). Otherwise the tool returns `needs_clarification`; it never picks for you.
- **`reschedule_session` refuses (`invalid_request`, nothing changed) when:**
  - the session is not a future `scheduled` one;
  - the old or the new time is less than 12 h from now;
  - the student already has 3 reschedules this calendar month (moving the same session twice counts twice);
  - the new time falls in 30 Dec – 3 Jan;
  - the new time clashes with the student's or the mentor's other sessions (a cancelled session frees its slot).
- **My own assumptions** (not stated in the data):
  - Sessions must fit between 08:00 and 21:00 IST.
  - A time without an offset means IST (`meta.json` sets the timezone).
  - A date with no time gets `needs_clarification`.
- **Escalation reasons** are a fixed list (see `GET /tools`), so a coach's queue can be sorted. `other` is the fallback.
- **FAQ search** answers only when more than half the query's content words match and at least one matches the question. Otherwise it returns `results: []` with a message, rather than a near miss. For example, nothing states the price, so "how much does it cost" returns nothing.
- **State.** Actions are appended to `actions_log.jsonl`, and the log is replayed on start-up, so a restart does not undo a reschedule. `data/` is never written. `/reset` deletes the log and reloads the data. "Now" is always `meta.json`.

## Tests (`tests/`)

- `test_privacy.py`: every caller against every student, in both directions; spoofed identities; a scan of all output for phones, emails and internal notes.
- `test_data_quality.py`: one test per data problem above.
- `test_actions.py`: 21 reschedule refusals, each checking that nothing changed; limits; reset; restart.
- `test_contract.py`: the sample calls match exactly; `GET /tools`; malformed bodies and arguments.

## Known limits

- Single process, in-memory state; fine for this size, not for many workers.
- FAQ matching is keyword-based. Paraphrases that share no words with the FAQ ("who can see my data?") return nothing. I chose missing an answer over giving a wrong one.
- The roadmap conflict check reads progress-log text for a milestone title plus words like "pending". It catches L057 but would miss differently worded notes.
