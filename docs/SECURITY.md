# Security

`tgdrive` acts as **you**, a real user, against a live bot. That means it can send
real messages and create real state (workspaces, files, runs, tunnels). The
safety model below is enforced in code, not by convention.

## 1. The operator's own account only

The session is a user login for **your** account. The tool never asks for anyone
else's credentials. It logs in once, persists the session string under
`~/.hermes/tgdriver/session/` (mode `0600`), and reuses it.

## 2. Nothing mutating happens unless you say so — twice

Creating state takes two independent signals, so a mistake needs to be repeated:

1. **The script marks the step.** Only `tap … --mutating` is a candidate. Intent
   is never guessed from a button's label (a label is data the bot controls).
2. **The profile opts in.** `policy.allow_mutating` defaults to `false`, and a
   `--mutating` step against a safe profile is refused with exit `2`.

When both hold, an **interactive confirmation gate** asks before the step runs.
Non-interactive use must pass `--yes` explicitly.

```bash
# refused: the profile did not opt in
tgdrive tap --profile example 3 --mutating
# allowed: profile opted in AND you confirmed
tgdrive tap --profile example 3 --mutating --yes
```

## 3. Never hammer, never flood

* `policy.min_send_interval_s` — a floor between sends.
* `policy.max_sends_per_run` — a hard cap per run; reaching it raises
  `PolicyRefused`.

These exist so a buggy test cannot spam a real person's chat.

## 4. Secrets are never printed, logged, or committed

* `api_id` / `api_hash` come from the environment (`TGDRIVE_API_ID`,
  `TGDRIVE_API_HASH`) — never from a profile, never from the repo.
* The session string is registered with the `Redactor` as a literal secret the
  moment the client connects, and the transcript is redacted **on the way in** —
  a secret cannot reach disk.
* The `Redactor` also scrubs secret-shaped text by pattern (bearer tokens, bot
  tokens, phones, 32-hex `api_hash`-shaped values, `key=value` pairs).
* A profile that contains a secret-shaped key is refused at load.
* `.gitignore` excludes `*.session`, `profiles/`, `transcripts/`, `logs/`, `.env`.

Nothing secret is ever echoed back in output or in a report.

## 5. Refuse to drive the wrong bot

Before an action, the driver resolves the profile's `@username` to a peer. If the
resolved peer does not match, the transport raises and the action fails — a
profile pointing at the wrong bot stops immediately rather than messaging a
stranger.

## 6. What `tgdrive` does *not* do

* It does not import, read, patch or inspect any target bot's code, config or
  database. (Enforced by `tests/test_no_coupling.py`.)
* It does not use the target bot's token. It cannot steal the bot's updates.
* It does not require the bot to point at a different API endpoint.
* It does not start a long-poller on the bot's behalf.

## The one-time cost, stated honestly

MTProto requires an `api_id`/`api_hash` (a free personal app at
`https://my.telegram.org/apps`) and a **one-time interactive login** (a code
arrives to your phone). After that, only the session string is reused and no
further codes are needed. There is no way around this — it is Telegram's design,
not a choice of this tool. Without the credentials, `doctor` reports the
`api_credentials` and `session` checks as `fail` and the CLI refuses live
commands; the tool never fakes a session or invents a transcript.

## Reporting a problem

If a step behaved unexpectedly, the transcript is ground truth. It records every
action and reply (redacted). Inspect it with:

```bash
tgdrive replay <transcript.jsonl> --json
```
