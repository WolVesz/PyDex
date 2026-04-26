# Security Policy

## Supported Versions

PyDex is currently distributed from source. Security fixes target the current
main branch unless a maintainer announces a release branch.

## Reporting a Vulnerability

Please report security issues privately through GitHub security advisories when
that is available for the repository. If advisories are unavailable, open a
minimal issue that says a private security report is needed and avoid posting
exploit details publicly.

## Handling Sensitive Data

PyDex writes local runtime state under `.pydex/` and may create compatibility
state under `.codex-memory/` only when requested. Do not commit generated runtime
state, raw proof transcripts, secrets, virtual environments, or local operator
artifacts.
