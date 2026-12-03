# Multi-note Jev context — P0 demo walkthrough

This is the exact script for the December 4 demo. It proves that a Jev judgment
can use several notes around an anchor without weakening note authorization or
external-disclosure policy.

## What the demo shows

- A note belongs to a **project**, **teams**, and **labels**, and has **typed,
  directed relationships** to other notes.
- Opening the anchor shows that organization and makes related notes navigable
  through the normal authorized note route.
- A Jev review assembles a bounded context from those associations, plus the
  anchor, and names every source it included and why.
- A note the caller cannot read, and a note the caller can read but may not
  disclose, are both absent from the judgment.

## Setup

Use the showcase dataset, never the generated demo set, for this walkthrough.

```bash
# Local backend
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
  ENVIRONMENT=development \
  .venv/bin/notes-service showcase --reset

DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
  ENVIRONMENT=development CORS_ALLOW_ORIGINS="http://localhost:5173" \
  DECISIONING_ENABLED=true MULTI_NOTE_CONTEXT_ENABLED=true \
  ASK_JUDGMENT_SCOPE=excerpts \
  .venv/bin/notes-service serve --host 127.0.0.1 --port 8000
```

`--reset` deletes application rows and refuses to run outside
`ENVIRONMENT=development`. For Docker, use
`docker compose exec api notes-service showcase --reset`.

If you do not reset, the seed is idempotent: `notes-service showcase` adds only
missing rows.

## Walkthrough

1. **Select the demo identity `alex`** (Alex Morgan) in the identity switcher.
   Alex owns the anchor and is a member of the showcase organization.
2. **Open “Platform Architecture Overview”** in the Architecture folder.
   The note detail shows:
   - project **Atlas Platform**;
   - teams **Platform Engineering** and **Architecture & Infrastructure**;
   - labels **architecture** and **decision**;
   - related notes **Q4 Engineering Strategy** (updates, historical),
     **System Reliability Goals** (references), **Data Retention Policy**
     (references), and others the server has authorized.
3. **Click a related note** to confirm it opens through the normal note route.
   The context panel never fetches a note the caller cannot read.
4. **Ask Jev:** choose “How risky is sharing this note?” and click
   **Get a second opinion**.
5. The panel reports the provider mode (`stub (stub)` in the default demo), the
   disclosure scope (`bounded excerpts` or `metadata only`), and the sources
   actually included. Each source shows:
   - its title and modified date;
   - why it was included (`related updates`, `project atlas-platform`,
     `team platform-engineering`, `label architecture`, …);
   - whether an excerpt was sent, cut, or only metadata was sent;
   - a **historical** badge when another note supersedes or updates it.
6. Click an included source to open it. The judgment is advisory: it grants
   nothing and writes nothing.

## What must be absent

- **CI/CD Improvements** is private to Sarah and linked to the anchor's project
  and team. It must not appear in the note context or in the judgment, and its
  title, id, and owner must not appear in response metadata or logs.
- **Security Review — Authentication** is readable by Alex (Emily shared it
  READ) but not owned by Alex. The owner-only disclosure policy withholds it
  from Jev, so it may appear in the note context (Alex can read it) but not in
  the judgment sources.

Verify with:

```bash
curl -s -H "X-Demo-User-ID: 11111111-1111-1111-1111-111111111111" \
  http://127.0.0.1:8000/api/v1/notes/$(python -c "from notes_service.infrastructure.db.showcase_content import showcase_note_id; print(showcase_note_id('platform-architecture-overview'))")/context
```

The response must not contain `CI/CD Improvements`.

## Feature switch and scope

| Setting | Default | Effect |
| --- | --- | --- |
| `MULTI_NOTE_CONTEXT_ENABLED` | `false` | `false` keeps the single-note review contract (`multi_note: false`, no sources). `true` uses the bounded assembler. |
| `ASK_JUDGMENT_SCOPE` | `none` | `none` sends metadata only; `excerpts` sends bounded text via the central `bounded_text` helper. |

Enabling multi-note context does **not** change the disclosure scope. Keep both
explicit in the demo environment so the UI's provider/scope line is truthful.

## Provider mode

The default demo uses the deterministic stub provider, reported as
`provider_name: "stub"` and `provider_mode: "stub"`. It is not a live model. If
an HTTP/MCP/SystemOne provider is configured, the response and UI report that
adapter kind; do not claim a live judgment unless it actually ran.
