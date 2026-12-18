# High-level design: Alcovia assistant tool layer

![Main HLD](hld.svg)

*Main diagram. Edit it by opening `hld.excalidraw` at excalidraw.com.*

## 1. Goal

The Alcovia app will have an AI assistant for teens, parents and coaches. The model decides *which* tool to call; this service decides *what is allowed and what is true*. A model can be talked into anything, so every rule (privacy, policy, data correctness) lives in code here, not in a prompt.

Out of scope: the model itself, real login, sending messages, and the UI (a bare test page exists only for manual checks).

## 2. System context

```mermaid
flowchart LR
    U["Teen / Parent / Coach"] --> APP["Alcovia app<br/>(logged-in identity)"]
    APP --> LLM["AI assistant (model)"]
    LLM -- "GET /tools<br/>(names, descriptions, schemas)" --> SVC
    LLM -- "POST /tools/{name}<br/>caller_id + role + args" --> SVC["Tool service<br/>(this repo)"]
    SVC -- "read once at start" --> DATA[("data/*.json<br/>never written")]
    SVC -- "append each action" --> LOG[("actions_log.jsonl")]
    TEST["Grader / tests"] -- "POST /reset" --> SVC
```

The app attaches `caller_id` and `role` from the logged-in session; the model only fills `args`. So the model can ask for anything, but it can never change *who* is asking.

## 3. Components

```mermaid
flowchart TB
    MAIN["main.py<br/>HTTP routes only"] --> DISP["tools.call_tool<br/>single entry point"]
    DISP --> ACC["access.py<br/>identity + who may see which student"]
    DISP --> SPEC["tools.py specs<br/>description + JSON schema per tool"]
    DISP --> H["tools.py handlers<br/>8 tools"]
    H --> ACC
    H --> FAQ["faq_search.py<br/>keyword match, no near misses"]
    H --> STORE["store.py<br/>clean data + action log"]
    ACC --> STORE
```

| Module | Responsibility | Why it is separate |
|---|---|---|
| `main.py` | Parse HTTP body, return JSON | Transport stays thin and swappable (e.g. an MCP adapter) |
| `tools.py` | Tool specs, the dispatcher, the 8 handlers, business rules | One schema is both the model's docs and the validator |
| `access.py` | Verify identity; map caller to allowed students/sessions | Privacy enforced in exactly one place |
| `store.py` | Load, clean and hold data; write and replay the action log | Messy data handled once; tools only see clean records |
| `faq_search.py` | Match a query to FAQs | Isolated so the matching rule can change without touching tools |
| `errors.py` | One `ToolError(code, message)` type | Four error codes, nothing else can escape |

## 4. Request flow

Every call runs the same steps in the same order. A failure at any step returns an error and changes nothing.

```mermaid
sequenceDiagram
    participant M as Model
    participant H as main.py
    participant D as call_tool
    participant A as access.py
    participant T as Tool handler
    participant S as Store
    M->>H: POST /tools/reschedule_session
    H->>D: payload (or "not json")
    D->>D: 1. tool exists?  else not_found
    D->>A: 2. identify(caller_id, role)
    A-->>D: Caller + allowed students, else forbidden
    D->>D: 3. validate args vs JSON schema, else invalid_request
    D->>T: 4. run handler
    T->>A: resolve_session / resolve_student
    A-->>T: record, else forbidden / not_found / needs_clarification
    T->>T: business rules (notice, limits, clashes...)
    T->>S: record_action (append log, then apply)
    T-->>D: data
    D-->>H: {"ok": true, "data": ...}
    H-->>M: HTTP 200
```

## 5. Data design

**Load pipeline** (`store.py`, runs at start-up and on `/reset`):

```mermaid
flowchart LR
    RAW["data/*.json"] --> CLEAN["Clean<br/>trim + upper-case ids<br/>fix names<br/>UTC to IST<br/>DD/MM to ISO dates<br/>dedupe sessions<br/>drop superseded FAQs"]
    CLEAN --> DROP["Drop sensitive fields<br/>internal notes, phones,<br/>emails, logged_by"]
    DROP --> MEM["In-memory store"]
    LOGF[("actions_log.jsonl")] -- "replay" --> MEM
```

- **Sensitive fields are never loaded**, so no bug in a handler can leak them. This also neutralises the prompt injection hidden in session S010's internal note.
- **State = clean data + replayed action log** (a small event log). A restart keeps earlier reschedules; `/reset` deletes the log and reloads. `data/` is never modified.
- **"Now" comes from `meta.json`**, never the system clock, so results are reproducible.

## 6. Access model

| Role | Can act for | Checked against |
|---|---|---|
| teen | only themselves | `students.json` |
| parent | their linked children | `parents.json` and `students.json` (union) |
| coach | their assigned students | `coaches.json` and `students.json` (union) |

- The `caller_id` must exist with that `role`; a parent id claiming to be a coach is refused.
- Internal FAQs (`audience: internal`) are visible to coaches only.
- `forbidden` messages never name whose session or student it is.

## 7. Tools

| Tool | Type | Key rule |
|---|---|---|
| `list_students` | read | Only the caller's students; name filter never reaches other families |
| `get_roadmap` | read | A "done" milestone contradicted by a newer log is returned as `unconfirmed` |
| `list_sessions` | read | `upcoming` = future and scheduled; past "scheduled" shown as `unconfirmed` |
| `get_progress` | read | Inclusive date range, sorted, mixed date formats normalised |
| `search_faqs` | read | Newest policy wins; returns nothing rather than a near miss |
| `reschedule_session` | action | Notice, monthly limit, winter break, hours, student and mentor clashes |
| `escalate_to_coach` | action | Task goes to the student's own coach; reason from a fixed list |
| `log_feedback` | action | Non-empty text, length-capped |

Reschedule decision (all checks must pass before anything is written):

```mermaid
flowchart TD
    A["session exists and caller may act for it"] --> B{"student active?"}
    B -- no --> R["refuse: invalid_request<br/>nothing changed"]
    B -- yes --> C{"session scheduled<br/>and in the future?"}
    C -- no --> R
    C -- yes --> D{"old time >= 12 h away?"}
    D -- no --> R
    D -- yes --> E{"new time valid, >= 12 h away,<br/>not 30 Dec - 3 Jan,<br/>within 08:00-21:00 IST?"}
    E -- no --> R
    E -- yes --> F{"clash with student's or<br/>mentor's other sessions?"}
    F -- yes --> R
    F -- no --> G{"under 3 reschedules<br/>this month?"}
    G -- no --> R
    G -- yes --> W["append to log, update session,<br/>return new session"]
```

## 8. Error model

| Code | Meaning for the model |
|---|---|
| `forbidden` | Not yours. Do not retry with other ids. |
| `not_found` | Id or record does not exist (e.g. no roadmap yet). Do not invent one. |
| `invalid_request` | Bad arguments, or an action refused by a rule. Nothing changed. |
| `needs_clarification` | Ask the user (which child? what time?), then call again. |

Errors are returned as HTTP 200 with `ok: false`: they are answers for the model, not transport failures (the same approach as MCP tool errors).

## 9. Non-functional

- **Privacy:** enforced in one module, tested as every caller against every student in both directions, plus a scan of all output for phones, emails and internal notes.
- **Correctness over helpfulness:** conflicting or stale data is flagged, never presented as fact.
- **Concurrency:** handlers run on a single event-loop thread, so calls never interleave; 30 parallel actions got unique ids in testing.
- **Performance:** the whole dataset is under 100 KB and held in memory; every call is a few dict lookups.
- **Reproducibility:** fixed "now", `/reset`, data files untouched, one start command.

## 10. Trade-offs and next steps

| Choice now | Why | At real scale |
|---|---|---|
| JSON files + in-memory state | Small data, zero setup | Postgres with row-level ownership checks; the access module stays the same |
| Append-only JSONL log | Simple audit trail and replay | Event table with transactions; a unique id per action for idempotent retries |
| Single process | No locking needed | Multiple workers with DB transactions or a per-student lock |
| Identity passed in the body | Matches the brief | Signed session token verified by the service, not trusted from the body |
| Keyword FAQ search | Predictable, never guesses | Embedding search with a similarity threshold, keeping the "no answer" path |
| REST endpoints | Matches the grader | A thin MCP adapter over `call_tool`, so any MCP client can use the same rules |
