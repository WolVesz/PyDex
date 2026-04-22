# PyDex Project Assets

These files are project-local Codex adapter assets
owned by PyDex for `pydex`.

Canonical runtime behavior lives in the PyDex Python
package and canonical state lives in
`C:\Users\Sean\Documents\Playground\.pydex`.
This adapter root exists so later PyDex packets can
safely materialize project-local prompts, skills,
hook wrappers, and MCP configuration without mutating
unrelated personal Codex files by default.

Paths:

- Canonical runtime state: `C:\Users\Sean\Documents\Playground\.pydex`
- Compatibility bridge: `C:\Users\Sean\Documents\Playground\.codex-memory`
- Ownership manifest: `C:\Users\Sean\Documents\Playground\.pydex\assets\ownership-manifest.json`
- Project-local adapter root: `C:\Users\Sean\Documents\Playground\.codex\pydex`
