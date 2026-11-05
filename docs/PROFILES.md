# Profiles

A **profile** is the only thing that binds `tgdrive` to a particular bot. It is a
small YAML file at:

```
~/.hermes/tgdriver/profiles/<name>.yaml
```

Because a bot is a file and not a plugin, the code path is identical for every
bot: another bot is another profile, and nothing else. This is the property the
no-coupling test protects.

## Schema

```yaml
username: example_bot        # required; the bot's @username, "@" optional
display_name: Example bot    # optional; output only
operator_user_id: 123456789  # optional; your numeric Telegram id

policy:
  allow_mutating: false        # default false — safe
  min_send_interval_s: 1.0     # minimum seconds between sends
  max_sends_per_run: 50        # hard cap per run
  default_timeout_s: 30.0      # seconds to wait for a reply
```

| Field | Required | Meaning |
| --- | --- | --- |
| `username` | yes | The bot's `@username`. Leading `@` is stripped. |
| `display_name` | no | A label for humans; never sent anywhere. |
| `operator_user_id` | no | Your own user id, for display/confirmation. |
| `policy.allow_mutating` | no | If false (default), every `tap --mutating` step is refused. |
| `policy.min_send_interval_s` | no | Rate limit between sends. Never hammer a chat. |
| `policy.max_sends_per_run` | no | A hard cap so one test cannot flood a bot. |
| `policy.default_timeout_s` | no | Per-step default before a `no_reply`. |

### What a profile must NOT contain

`api_id`, `api_hash`, `token`, `password`, `phone`, `session` (and the other
secret-shaped keys) are **refused on load**. Credentials belong in the
environment; sessions belong under `session/`. Keeping them out of the profile
means a profile is safe to commit and diff.

## Validation is loud

A typo is an error, not a silently-ignored key: an unknown top-level key, an
unknown `policy` key, a non-integer `operator_user_id`, a missing `username` or a
negative interval all raise `ConfigError` and exit `4`. That is deliberate — a
test *instrument* that silently accepts a broken config is worse than no tool.

## Working with profiles

```bash
tgdrive profiles list                 # every profile in the state dir
tgdrive profiles show example --json  # a profile as structured data
tgdrive doctor --profile example      # is it actually usable?
```

`doctor` reports each check with a status (`ok` / `warn` / `fail` / `skip`) and
never invents one. A profile can be valid while `api_credentials` and `session`
are `fail` — that is the honest "not configured yet" state.

## Adding a second bot (the reusability proof)

1. `cp examples/profiles/example.yaml ~/.hermes/tgdriver/profiles/other.yaml`
2. Set `username:` to the other bot's handle.
3. `tgdrive login --profile other` (one-time).
4. `tgdrive doctor --profile other && tgdrive start --profile other`.

No code changed. That is the whole point.

## Where state lives, and why

Everything runtime lives under `~/.hermes/tgdriver/` (mode `0700`), not in the
repo and not under `~/.ssh`. This reflects a measured fact: a container recreate
lost `~/.ssh` while `~/.hermes` survived. Credentials and sessions belong where
they survive.

Override the location with `TGDRIVE_HOME` (or `--home` on `login`, `doctor`,
`profiles`, and the top level), which is also what the tests use to stay
hermetic.

```
~/.hermes/tgdriver/
  session/<p>.session     0600   the MTProto session (a secret)
  profiles/<p>.yaml       0600   the bot's identity + policy
  transcripts/<name>.jsonl       append-only ground truth
  logs/
```
