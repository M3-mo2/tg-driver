# Architecture — the seams, and why each exists

`tgdrive` is built around a small number of **seams**: the places where two
concerns meet and are allowed to know each other. Everything else is arranged so
those seams are the *only* such places. This is what keeps a tool that acts on a
live, stateful system trustworthy and maintainable.

The word "seam" is used in the testing sense: a deliberately chosen boundary that
can be replaced in a test. Each seam below answers "why is this a boundary, and
what would go wrong without it".

```
      CLI (click-free argparse)        the human/scriptable surface
            │
            ▼
       Driver  ────────────────►  Transcript (append-only JSONL)
            │                          ▲
            │  verbs: send/start/tap/  │ every mutation + reply
            │         wait_for/…       │
            ▼                          │
     ┌──────────────┐  SEAM #1: transport
     │ MTProtoClient│  (protocol)  ──► TelethonClient   (real, live)
     │   Protocol   │              ──► FakeMTProtoClient (tests, no network)
     └──────────────┘
            │
            ▼
     core model (Message/Button/Profile/Policy) — knows nothing of transport
```

## Seam #1 — the transport (`mtproto/base.py`)

**What:** a `typing.Protocol`, `MTProtoClient`, with six async methods
(`get_me`, `resolve`, `send_message`, `get_messages`, `press_callback`,
`session_secret`).

**Who depends on it:** only `Driver`. Only `mtproto/telethon_client.py` imports
Telethon; only `mtproto/fake.py` implements a scripted bot.

**Why it exists:** it is the single place a network (or a fake) enters the tool.
Without it, "test with no network" would mean monkeypatching Telethon internals,
which rots on every Telethon release. With it, the whole driver, DSL and CLI are
exercised against `FakeMTProtoClient` in milliseconds, and the one live test is a
thin adapter over the same verbs.

**What would go wrong without it:** every test would need a socket; a Telethon
upgrade would break the test suite; and "the driver works" would be unprovable
without credentials (which is exactly the situation we must handle honestly).

## Seam #2 — the client factory (`runtime.live_client_factory`)

**What:** a callable `(Profile, session_path) -> MTProtoClient` handed to the
`Driver`. Production passes the Telethon builder; tests pass a fake builder.

**Why it exists:** it separates *deciding which transport* (config + credentials,
in the CLI) from *using a transport* (the driver). The driver never reads an env
var and never opens a file to find credentials.

## Seam #3 — the transcript

**What:** an append-only JSONL writer that is also the reader, with one
`Redactor` shared by every writer.

**Why it exists:** the transcript is **ground truth**. The CLI's pretty output is
derived from it, `replay` re-reads it, and redaction is applied on the way *in*
(so a secret cannot reach disk). Centralising it means honesty properties (a
`no_reply` is recorded as such) live in one place, not in each command.

## Seam #4 — the profile (`core/profile.py`)

**What:** the only object that names a bot. `username`, optional
`operator_user_id`, and a `Policy`.

**Why it exists:** it is the mechanism that makes the tool *generic by
construction*. A bot is data. There is no `BotAdapter`, no plugin registry, no
per-bot code branch. The profile also refuses secret-shaped keys, so credentials
cannot silently leak into a committable file.

## Seam #5 — the CLI (`cli.py`)

**What:** argument parsing and rendering, nothing else.

**Why it exists (as a seam):** all behaviour is in the library, so the CLI and any
future embedding share one implementation. The CLI is also where exit codes are
produced — the contract a shell test branches on.

## The coupling gate (`tests/test_no_coupling.py`)

The reusability claim is enforced, not asserted. The gate parses every source
file's AST and fails if a module imports anything outside its own package (bar
stdlib and the two declared dependencies), if `importlib`/`__import__` is used,
if any known target-bot name appears as text, or if a target-bot path appears.
`scripts/bite_coupling.py` proves the gate bites: it plants `import cloudbot`,
shows the gate going red, restores the tree, and shows it green again.

## Module map

| Module | Responsibility | Must not |
| --- | --- | --- |
| `core/errors.py` | error types → exit codes | know transport |
| `core/paths.py` | state layout under `~/.hermes` | know the bot |
| `core/models.py` | `Message`/`Button`/`Reply` | know transport |
| `core/redact.py` | the one redaction choke point | — |
| `core/profile.py` | the bot's identity + policy | hold secrets |
| `core/transcript.py` | append-only ground truth | hold unredacted text |
| `mtproto/base.py` | the transport protocol | import an implementation |
| `mtproto/telethon_client.py` | the only Telethon importer | leak Telethon types |
| `mtproto/fake.py` | scripted in-memory bot | touch the network |
| `driver.py` | the verbs + safety | import Telethon |
| `script.py` | DSL parse + run | know the transport |
| `doctor.py` | readiness checks | invent a result |
| `login.py` | one-time interactive login | store a phone/code |
| `cli.py` | parse + render | hold behaviour |
