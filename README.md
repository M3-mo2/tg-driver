# tgdrive

A generic, reusable **Telegram bot driver**: it acts as a *real user* — sends
messages, presses inline buttons and reads every reply — so you can test a bot
live and end-to-end. It is **not coupled to any bot**: it knows only a bot's
`@username`, which lives in a profile file. Adding a bot = adding a profile.

## Why MTProto (and not a second bot)

A bot cannot drive another bot, and driving the target with its *own* token
steals the live bot's updates. So `tgdrive` logs in as a **user account** over
MTProto (Telethon) — exactly what a person does — and therefore needs nothing
from the bot's code, config or database.

## 5-minute start

```bash
# 1. install (from the project directory)
python -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 2. register a personal Telegram app once at https://my.telegram.org/apps
export TGDRIVE_API_ID=1234567
export TGDRIVE_API_HASH=0123456789abcdef0123456789abcdef

# 3. create a profile (copy the example, edit the @username)
mkdir -p ~/.hermes/tgdriver/profiles
cp examples/profiles/example.yaml ~/.hermes/tgdriver/profiles/example.yaml
$EDITOR ~/.hermes/tgdriver/profiles/example.yaml

# 4. one-time login (a code is sent to your phone)
tgdrive login --profile example

# 5. check readiness, then drive it
tgdrive doctor --profile example
tgdrive start  --profile example
tgdrive read   --profile example --last 3
tgdrive buttons --profile example
tgdrive tap    --profile example 0
```

## Without credentials: try it on the built-in fake

The whole tool runs with **no network and no credentials** against an in-memory
fake transport — useful to learn the CLI and to run the test suite:

```bash
tgdrive start --profile example --fake
tgdrive script run examples/demo.tgscript --profile example --fake
python -m pytest -q          # 108+ tests, no network
```

## The commands

```
tgdrive login    --profile <p>            # one-time; interactive code; writes the session
tgdrive whoami   --profile <p>            # verifies the session still works
tgdrive profiles list | show <p>
tgdrive send     --profile <p> "text"
tgdrive start    --profile <p>
tgdrive read     --profile <p> --last 3 [--json]
tgdrive buttons  --profile <p> [--json]
tgdrive tap      --profile <p> <index>    # or: --label "⬅️ Back"
tgdrive wait     --profile <p> --match "…" --timeout 30
tgdrive script   --profile <p> run <file.tgscript> [--json]
tgdrive replay   --profile <p> <transcript.jsonl>
tgdrive doctor   --profile <p>            # session, endpoint reachability, profile validity
```

`--json` on every read command. Stable exit codes: `0` ok, `2` assertion/no-reply,
`3` refused by Telegram, `4` config/session problem.

## The script DSL

An end-to-end test is **data**, not code:

```
send /start
expect --contains "Welcome"
expect --buttons 2
tap --label "📦 Workspaces"
expect --contains "demo"
tap --index 0 --mutating          # a step that may create real state
capture --as after_workspace
```

Run it: `tgdrive script run my.tgscript --profile example`. See
[docs/SCRIPTING.md](docs/SCRIPTING.md).

## Safety

Driving a live bot sends **real** messages and can create **real** state. Read
[docs/SECURITY.md](docs/SECURITY.md). In short: a profile is `allow_mutating:
false` by default; mutating steps are marked explicitly in the script and refused
unless the profile opts in; secrets are never printed or committed.

## Docs

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — the seams, and why each exists.
* [docs/PROFILES.md](docs/PROFILES.md) — the profile schema.
* [docs/SCRIPTING.md](docs/SCRIPTING.md) — the `.tgscript` language.
* [docs/SECURITY.md](docs/SECURITY.md) — the safety model.

## Layout

```
pyproject.toml          console entry point `tgdrive`
src/tgdrive/            the package (src layout)
tests/                  unit + contract + the no-coupling gate; no network
examples/               a worked .tgscript and its transcript
docs/                   ARCHITECTURE, PROFILES, SCRIPTING, SECURITY

~/.hermes/tgdriver/     runtime state (mode 0700), never in the repo
  session/<p>.session   the MTProto session (0600)
  profiles/<p>.yaml     @username + policy for that bot
  transcripts/*.jsonl   every action and reply, append-only
  logs/
```
