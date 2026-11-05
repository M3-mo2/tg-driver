# Scripting — the `.tgscript` language

A `.tgscript` file is a line-oriented list of steps. It exists so an end-to-end
test can be **reviewed as a diff** and run without writing Python. Unknown steps
and bad arity are **failures**, never silent skips.

## Grammar

One step per line. `#` starts a comment; blank lines are ignored. Text arguments
may be quoted (shell-style) or left verbatim after the step keyword.

```
send    <text>
tap     --index N | --label "…" [--mutating]
expect  --contains "…"
      | --not-contains "…"
      | --buttons N
      | --buttons-at-least N
      | --has-button "label"
capture --as <name>
wait    [--match "…"] [--regex "…"] [--timeout N]
sleep   <seconds>
```

### Steps

| Step | Meaning |
| --- | --- |
| `send` | Send text to the bot, then collect its reply. |
| `tap` | Press a button by flat `--index` or exact `--label`. `--mutating` marks a step that may create state. |
| `expect` | Assert one thing about the **latest screen**. |
| `capture` | Snapshot the current screen into the transcript under a name. |
| `wait` | Wait for a message matching `--match` (substring) or `--regex`. |
| `sleep` | Pause for N seconds. |

### `expect` assertions

| Flag | Passes when |
| --- | --- |
| `--contains "…"` | the screen text contains the substring |
| `--not-contains "…"` | it does not |
| `--buttons N` | exactly N buttons are present |
| `--buttons-at-least N` | at least N are present |
| `--has-button "label"` | a button with that exact label is present |

Exactly one assertion per `expect`. Two is a parse error.

## Exit semantics

* A step that fails (bad assertion, `no_reply`, a Telegram refusal, a policy
  refusal) stops the script — unless the runner is constructed with
  `stop_on_failure=False` — and the CLI exits `2`.
* `send` and `tap` that produce no reply within the timeout are `no_reply`
  failures. They are never treated as success.
* A malformed script is a `ScriptError` (exit `2`); it is not run at all.

## Mutating steps

A step that could create real state (create / publish / delete) must say so:

```
tap --index 3 --mutating
```

Intent is **never guessed** from a button's label. A `--mutating` step is refused
unless the profile sets `policy.allow_mutating: true`, and then either the
interactive confirmation gate or `--yes` must approve it. See
[SECURITY.md](SECURITY.md).

## Running

```bash
tgdrive script run flow.tgscript --profile example
tgdrive script run flow.tgscript --profile example --json
tgdrive script run flow.tgscript --profile example --yes   # auto-approve mutating
```

`--json` prints `{"ok": true|false, "results": […]}` where each result carries
`line`, `step`, `ok`, `detail`, `no_reply`.

## A worked example

[`examples/demo.tgscript`](../examples/demo.tgscript) drives a demo bot through a
short flow. Its transcript,
[`examples/demo.transcript.jsonl`](../examples/demo.transcript.jsonl), is
committed beside it.

Producing it is one command, and it uses the **real** `Driver` and `ScriptRunner`
against the shipping in-memory fake transport — so it is deterministic, offline,
and cannot be mistaken for a live run:

```bash
python examples/run_example.py
```

The transcript is append-only JSONL. Record kinds: `meta`, `event`, `message`,
`capture`, `result`. `tgdrive replay <file>` re-reads one; secrets are already
redacted because redaction happens on the way in.

## Writing a script against a new bot

1. `tgdrive start --profile <p>` — see the opening screen.
2. `tgdrive buttons --profile <p>` — see the labels and indices.
3. Write `send`/`tap`/`expect` lines using those exact labels.
4. Run it. A failing `expect` prints the screen's real button labels to help you
   fix the script — the fix is always a data edit, never code.
