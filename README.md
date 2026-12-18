# Assistant tool layer

An HTTP service with 8 tools for an AI assistant used by teens, parents and coaches. The model picks the tool; this service decides what is allowed and what is true.

## Run

```bash
pip install -r requirements.txt && python -m app   # http://127.0.0.1:8000
python -m pytest                                    # 189 tests
```

Python 3.11+. `GET /tools` lists the tools. `POST /tools/{name}` calls one. `POST /reset` clears all actions. `GET /` is a bare test page.

Design and diagram: [docs/HLD.md](docs/HLD.md), [docs/hld.svg](docs/hld.svg).

## How a call works

Every call runs the same 4 steps: the tool exists → the caller is real (`caller_id` must exist with that `role`) → `args` match the tool's JSON schema → the handler runs. Any student or session it touches goes through `app/access.py`. Errors come back as HTTP 200 with `ok: false`.

## Data problems and what I did

| Found | Decision |
|---|---|
| Internal notes hold a prompt injection (S010) and private text (S012) | Never loaded, for any role. Phones and emails too. |
| Duplicate FAQs with different answers (F002/F017, F003/F018) | The newest `updated_at` wins. |
| Internal FAQs (F020, F021) | Coaches only. |
| Duplicate session S057; UTC times on S007, S008 | Deduplicated; all times in IST. |
| S006 is in the past but still `scheduled` | Shown as `unconfirmed`. |
| ST002's roadmap says "done", a newer log says "pending" | Milestone shown as `unconfirmed`, with a warning. |
| ST015 has no roadmap | `not_found`, not an empty list. |
| Mixed date formats, lower-case ids, messy names | Cleaned on load. |

## Rules and assumptions

- A teen acts for themselves, a parent for their children, a coach for their students. The `forbidden` message never names whose data it is.
- `student_id` can be left out only if the caller has exactly one student; otherwise `needs_clarification`.
- Reschedule needs 12 h notice for the old and new time, max 3 per month, no 30 Dec – 3 Jan, no clash with the student or mentor. I also assumed 08:00–21:00 IST and that a time with no offset means IST.
- FAQ search returns nothing rather than a near miss.
- Actions go to `actions_log.jsonl` and are replayed on restart. `data/` is never changed. "Now" comes from `meta.json`.

## Tests

`tests/` covers privacy (every caller against every student), each data problem above, every reschedule refusal (checking nothing changed), and the sample calls.

## Known limits

Single process with in-memory state. FAQ search is keyword-based, so paraphrases with no shared words find nothing.
