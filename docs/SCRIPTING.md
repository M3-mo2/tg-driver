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
      | --button-count N
      | --buttons-at-least N
      | --has-button "label"
      | --no-button "label"
capture --as <name>
screen
wait    [--changed] [--contains "…"] [--has-button "label"] [--no-button "label"]
        [--button-count N] [--buttons-at-least N]
        [--match "…"] [--regex "…"] [--timeout N]
sleep   <seconds>
```

### Steps

| Step | Meaning |
| --- | --- |
| `send` | Send text to the bot, then collect its reply. |
| `tap` | Press a button by flat `--index` or exact `--label`. `--mutating` marks a step that may create state. |
| `expect` | Assert one thing about the **latest screen**. |
| `capture` | Snapshot the current screen into the transcript under a name. |
| `screen` | Print the current screen — always including its buttons. |
| `wait` | Wait for the **screen to change** (default). See below. |
| `sleep` | Pause for N seconds. |

### `expect` assertions

| Flag | Passes when |
| --- | --- |
| `--contains "…"` | the screen text contains the substring |
| `--not-contains "…"` | it does not |
| `--buttons N` / `--button-count N` | exactly N buttons are present |
| `--buttons-at-least N` | at least N are present |
| `--has-button "label"` | a button with that exact label is present |
| `--no-button "label"` | no button with that label is present |

Exactly one assertion per `expect`. Two is a parse error.

### A bot may carry no text at all

A screen is `(id, text, buttons, edit_date)`. Many real bots — especially those
that send Telegram **rich messages** — reach an MTProto client as an **empty
text plus a full inline keyboard**. For such a bot `--contains "…"` can never
pass, no matter what the human sees in the Telegram app. Assert on the **button
set** instead:

```
expect --has-button "📦 المساحات"
expect --buttons-at-least 1
```

`screen` (and `capture`) always print the button labels and indices, even when
the text is empty, so a button-only bot is fully inspectable. Start with
`screen`/`buttons`, read the real labels, then pin them with `--has-button`.

### `wait` — synchronise on a change, not a new message

By default `wait` waits for the **current screen to change**: a new message *or*
an **in-place edit** of the one already shown (same id, new text/buttons/
`edit_date`). This is the primitive an edit-in-place bot needs; a bare `wait` is
valid and is the common case after a `tap`.

```
tap --label "📦 المساحات"
wait --changed                        # or just: wait
expect --has-button "📦 test"
```

Conditions narrow the wait (`wait --has-button "…"`, `--button-count N`, …). The
legacy text form still exists — `wait --match "…"` / `wait --regex "…"` waits for
a matching **new** message — but it is opt-in precisely because a text-less bot
will never satisfy it.


## Exit semantics

* A step that fails (bad assertion, `no_change`, a Telegram refusal, a policy
  refusal) stops the script — unless the runner is constructed with
  `stop_on_failure=False` — and the CLI exits `2`.
* `send` and `tap` are classified as `new_message`, `edited` or `no_change`. An
  **in-place edit is a success**, not a no-reply: only a byte-identical screen
  after the timeout is `no_change` (exit `2`).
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
`line`, `step`, `ok`, `detail`, `no_reply` and `outcome`. `outcome` is the
honest verdict (`new_message` / `edited` / `no_change` / `refused`); `no_reply`
remains only as a mirror of `outcome == "no_change"`.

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
