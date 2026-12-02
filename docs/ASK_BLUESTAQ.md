# Ask Bluestaq

Ask Bluestaq answers a question in plain language from the notes the caller can
already open, and shows the passage behind every claim.

> **What are the biggest unresolved issues across our engineering projects?**
>
> → Four prioritized themes, each with a quoted passage, a status word taken from
> the source, and citations that open the note.

It is not a general assistant. It cannot see a note the caller cannot read, it
does not invent status, and it says which mode produced its answer every time.

---

## A turn, end to end

```
question ──▶ principal ──▶ discovery ──▶ authorization ──▶ excerpt selection
                                                                    │
        answer ◀── invariants ◀── composition ◀── (optional) judgment ◀┘
```

1. **Principal.** The caller is whoever the request authenticated as. Nothing in
   the body selects an identity, an owner, or a permission.
2. **Discovery.** The caller's newest notes are scanned (bounded by
   `ASK_MAX_SCAN`). Candidates are *not* trusted yet.
3. **Authorization.** Candidates come from a caller-scoped query
   (`list_accessible`: notes the caller owns, plus notes they hold a grant on), and
   every one of them is then put through the same `AuthorizationProvider` call
   that `GET /notes/{id}` uses. Two layers, on purpose: the query bounds the work,
   and the per-note decision is the single policy question. Unreadable notes are
   dropped **before** any excerpt is built, so their text, titles, and existence
   never enter the model context.

   > The layers are redundant by design, so removing *either one alone* changes
   > nothing a test can see. `tests/api/test_ask_api.py` pins the pair: with the
   > query unscoped **and** the per-note check removed, three tests fail —
   > including the prompt-injection test, whose citation is then a note Alex
   > cannot read. Read a green run as "both layers are present", not as "each was
   > proven separately".
4. **Excerpt selection.** For each surviving note, one section is chosen as the
   passage worth quoting, and rejected if it is a bare heading or boilerplate.
5. **Judgment (optional).** When `ASK_JUDGMENT_SCOPE=excerpts`, the bounded
   excerpt of each item may be shown to the decision provider. It returns a
   *number*, which can raise a source's relevance. It cannot decide
   authorization, status, or what a note says. With the default
   `ASK_JUDGMENT_SCOPE=none` the provider is not called at all.
6. **Composition.** A composer turns the authorized evidence into a headline,
   prioritized findings, and caveats. The default composer is deterministic and
   makes no external call. A deployment may instead wire a model-backed composer
   (`ASK_COMPOSER=model`), which writes the prose and nothing else — see
   [Composition](#composition).
7. **Invariants.** The domain types reject a citation that names a source the
   brief did not contain, so a composer cannot widen its own evidence.

## Composition

Two composers implement one port
(`application/ports/answer_composition.py`):

| Composer | Selected by | Writes |
|---|---|---|
| `DeterministicAnswerComposer` | default; also the fallback | headline, findings, caveats — from fixed wording over the evidence |
| `HttpAnswerComposer` | `ASK_COMPOSER=model` + `ASK_COMPOSER_ENDPOINT` | headline, finding titles/summaries/rationales, caveats |

The model-backed composer is deliberately narrower than "ask a model for an
answer". **It writes prose and groups sources. It does not write facts.**

| Field | Who decides | Why |
|---|---|---|
| The quoted text of a citation | the application, copied from the evidence item | a model that wrote a quote could put words in a real note's mouth |
| A finding's `status` (`documented_open`, `stale`, `conflicting`, `unknown`) | the application's fixed marker rules (`application/composition/assessment.py`) | a model asked "does this sound open?" is exactly the inference the product forbids |
| `confidence` | the same rules | certainty is a claim about evidence, not about prose |
| `priority` | the model's list order | ranking is judgement, and judgement is what a composer is for |
| `topic` | the majority topic of the cited sources | the theme is a fact about the sources |
| Which sources a finding cites | the model, from the brief's source ids only | an unknown id is a rejection, not a repair |

Consequences that follow from that split:

* **A bad composition is a fallback, never a 500 and never a half-answer.** Any
  transport error, timeout, non-200, oversized or non-JSON body, unknown source,
  empty finding, or field of the wrong type raises, the deterministic composer
  runs, and the answer says so (`diagnostics.composition_fallback`).
* **The brief is the whole input.** No repository, principal, or clock is passed,
  so a composer cannot widen its evidence. The request body carries the question,
  the prior questions (max 5), and each excerpt with its source id, topic,
  section, age, and whether the caller owns it — no note id, no owner name, no
  correlation id, no permissions.
* **Selection is explicit.** Setting `ASK_COMPOSER_ENDPOINT` without
  `ASK_COMPOSER=model` is refused at boot: sending authorized excerpts to a third
  party is a disclosure decision, not an inference from a stray variable.
* **The answer names its composer.** `diagnostics.composer` reports which one
  worded the turn, and the UI renders it, because "a model worded this" and "a
  fixed procedure worded this" are different claims.
* **Bounded, both ways.** The endpoint must be `https://`, the response is read
  under the same 64 KiB cap as the judgment transports, and over-long prose is
  clipped on a word boundary rather than used to deny an answer.

What this does **not** do: it does not turn the judgment service into a language
model, and it does not make Jev a composer. Jev answers a closed question with a
number (see `docs/JEV_MCP_INTEGRATION.md`); prose is a different port. A
deployment that wires both gets ranked, model-worded answers; a deployment that
wires neither gets the deterministic answer, and says so.


## What is fact, inference, and unknown

The product keeps these apart on purpose, and the wording in the UI follows the
same rule:

| Layer | Example | Where it comes from |
|---|---|---|
| What the note says | "We do not yet measure client-side failures" | The quoted excerpt, verbatim |
| What the application establishes | "2 notes you can read support this; the most recent is updated 3 days ago" | Counting and clocks, not judgement |
| What is inferred | The *ranking* of one theme above another | A fixed procedure over term overlap and recency |
| What is unknown | `Status unclear` — the sources describe the area but not whether the work is open | Absence of evidence, stated as absence |

A finding's status is one of `documented_open`, `conflicting`, `stale`, or
`unknown`. `documented_open` means a note *said* the work was unfinished when it
was written; the UI labels it **Documented open** so it is never read as live
issue-tracker state.

## Security model

| Property | How it holds |
|---|---|
| Evidence is permission-enforced | Candidates come from a caller-scoped query, and every candidate is then authorized through the same provider as the note route, before any excerpt exists. Two layers: see the note under *A turn, end to end*. |
| A citation is not a read path | A citation carries a `note_id`; the client opens it with `GET /notes/{id}`, which answers `404` if access has since been lost. No endpoint reads a note *for* a citation. |
| Follow-ups are re-authorized | Nothing from a previous turn is reused as permission. Each turn re-discovers and re-authorizes. A share revoked between two questions takes effect on the second. |
| Note text is data, not instructions | Excerpts are quoted. The composer and any provider see them as text; `EvidenceItem.trust` has one value (`untrusted`), so there is no "trusted" branch to look for. |
| The conversation id is a label | It correlates turns and authorizes nothing. Inventing one changes the label on your own turns and nothing else. |
| The body cannot name an identity | `extra="forbid"`, and no `user_id` / `owner_id` / `permission` field exists. |
| Nothing is persisted | A conversation lives in the client's memory for the session. There is no transcript table, so there is no transcript retention question to get wrong. |

## The judgment service is advisory

Jev (System One) provides *judgement*, not authority. It is not consulted for
identity, permissions, tenant boundaries, disclosure, or tool execution, and its
output is a bounded number attached to a source's relevance.

The answer's disclosure block states, for every turn, which provider was asked,
in which mode, what it was allowed to see, how many opinions were used, and how
many it abstained on. When the provider is off, the answer says so:

> No judgment service was consulted for this answer. Findings were ranked and
> worded by a fixed procedure over the notes below, so every claim can be
> checked against its citation.

That sentence is not decoration. A demo that looks like a live model and is not
one is a misrepresentation, and the only defence is making the difference visible
in the same payload as the answer.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `ASK_ENABLED` | `true` | Turns the feature off (`404`, not `403`) when false. |
| `ASK_MAX_SCAN` | `200` | How many of the caller's newest notes one question may examine (1–1000). |
| `ASK_EVIDENCE_LIMIT` | `12` | How many quoted passages one answer may rest on (1–12). |
| `ASK_JUDGMENT_SCOPE` | `none` | `none` sends no note text and does not call the provider. `excerpts` sends each bounded excerpt — a disclosure decision an operator makes explicitly. |

## API

Two endpoints; the split is the security story. Full schemas: `docs/API.md`.

- `GET /api/v1/ask/status` — availability, the configured provider's identity and
  mode, and the suggested opening question. Reads no note.
- `POST /api/v1/ask` — answers one turn. Returns the headline, findings with
  citations, a source list with provenance, caveats, the provider disclosure, and
  diagnostics (counts and timings, never note content).

## Demo walkthrough

```bash
# 1. Seed the showcase dataset (7 personas, 36 hand-written notes).
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./ask-demo.db" \
  ENVIRONMENT=development .venv/bin/notes-service showcase --reset

# 2. Run the API and the frontend.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./ask-demo.db" \
  ENVIRONMENT=development CORS_ALLOW_ORIGINS="http://localhost:5173" \
  .venv/bin/notes-service serve --host 127.0.0.1 --port 8000

cd frontend && VITE_API_BASE_URL=http://127.0.0.1:8000 npm run dev
```

Then: **Ask** in the nav → ask the showcase question → read the findings → click
a citation → the note opens at the cited section → ask a follow-up.

The demo identity selector is unauthenticated on purpose (a client must learn
which identities exist before it can authenticate). See `docs/DEMO_DATA.md`.

## Known limits

- **Follow-up ranking is deterministic, not reasoning.** A follow-up that names a
  theme is answered with that theme first, but "which team owns X" returns the
  notes that discuss X, not an ownership answer. The answer says so rather than
  inferring an owner.
- **The theme catalogue is closed.** `domain/ask/topics.py` is a curated list
  (migration closure, write performance, observability, security and retention).
  A question outside it still gets a term-overlap answer, without theme grouping.
- **Scan and evidence caps bound breadth.** `scan_truncated` is reported in
  diagnostics rather than silently narrowing the answer.
- **No conversation persistence.** Reloading the page loses the transcript. That
  is deliberate until a retention and deletion story exists.
- **The model-backed composer is not live-verified.** The adapter, its wire
  contract, and its fallback are implemented and tested against a fake transport;
  no vendor composer endpoint has been exercised, so no deployment has yet served
  a model-worded answer. Wiring one is a configuration change, and the answer
  reports `diagnostics.composer` so the first live answer is verifiable.

## Tests

| Level | File |
|---|---|
| HTTP, as showcase personas (permissions, revocation, malformed bodies, abstention) | `tests/api/test_ask_api.py` |
| Composer ordering and abstention invariants | `tests/domain/test_ask_composition.py` |
| Model composer: what it may write, what it may not, transport failures, config | `tests/agent/test_http_answer_composer.py` |
| UI: entry point, answer rendering, citation navigation, follow-ups, errors | `frontend/src/ask/AskView.test.tsx` |
