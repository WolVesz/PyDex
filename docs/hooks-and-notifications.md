# Hooks And Notifications

`work-070-hooks-and-notifications` adds two standalone PyDex surfaces:

- `python -m pydex.hooks`
- `python -m pydex.notifications`

This packet stays intentionally narrow.

## Hook posture

- project-local only
- explicit install and remove
- observational only
- not required for workflow correctness

`pydex.hooks install` materializes a project-owned `hooks.json` under `.codex/pydex/hooks/` and records durable install state under `.pydex/hooks/install-state.json`.
Installation and status prefer the checkout-local packaged operator under `.pydex/operator`, but
they may fall back to the repo-local `.venv` only when that interpreter can actually run
`python -m pydex`. They still fail closed if no checkout-local auxiliary interpreter exists or the
generated hook command no longer matches that checkout.

The generated hook runs:

```text
<repo-root>/.pydex/operator/.../python -m pydex.hooks post-tool-use --project-root <repo-root>
```

Or, when the packaged operator is absent but the repo-local `.venv` is present and importable:

```text
<repo-root>/.venv/.../python -m pydex.hooks post-tool-use --project-root <repo-root>
```

PyDex currently installs only a `PostToolUse` hook matcher for write and shell-oriented tool activity. The hook delegates into the notification scan, stays local-only by default, and never blocks the underlying workflow.

## Notification posture

`pydex.notifications` is a best-effort layer.

- canonical event rows go to `.pydex/state/notification-ledger.jsonl`
- richer delivery history goes to `.pydex/notifications/history.jsonl`
- latest artifacts go to `.pydex/notifications/latest-event.json` and `.pydex/notifications/latest-scan.json`

The canonical ledger stays compatible with the runtime-state bridge by writing only:

- `timestamp`
- `event`
- `status`
- `summary`

Richer payloads remain outside canonical state.

## Supported scan signals

- blocked work from `.pydex/current/current-blockers.json`
- user decision checkpoints from `.pydex/current/current-intent.json`
- unresolved merge conflicts from `.pydex/state/integration-ledger.jsonl`
- current clean QA passes from `.pydex/review/pass-history.jsonl`

`session_end` is supported as an explicit emitted event rather than an auto-detected scan signal in this packet.

## Delivery

Notification delivery is local-first.

- no webhook configured: local-only durable logging
- webhook configured: best-effort HTTP POST
- webhook failure: warning plus local durable logging, never a workflow blocker

Installed `post-tool-use` hooks keep delivery local-only unless a webhook URL is passed explicitly to that standalone command. That keeps hook latency bounded on the normal operator path.

Malformed notification payload JSON is downgraded to a warning and ignored rather than aborting the command.
