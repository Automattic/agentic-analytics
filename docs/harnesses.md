# How multi-agent support works

The plugin runs on several AI coding agents ("harnesses") from **one shared content tree**. Nothing is forked per agent; each agent gets a thin adapter that points its own plugin loader at the same skills.

## The layout

**Canonical content (shared verbatim by every harness):**

- `skills/` – the source of truth. Each skill's `SKILL.md` holds the complete flow (setup, staircase report, journey report, cache refresh, employee-traffic detection, config reset). Skills are written harness-neutrally: they name actions and resolve the plugin root from whichever environment variable the harness sets (`CLAUDE_PLUGIN_ROOT`, `CURSOR_PLUGIN_ROOT`) with a documented fallback.
- `commands/` – thin slash-command wrappers. Each command only maps a slash invocation (and its arguments) onto the corresponding skill. No flow logic lives here; on harnesses without slash commands, the skills are triggered conversationally and nothing is lost.
- `scripts/` and `skills/*/scripts/` – Python (stdlib-only) that does the actual data work. Harness-independent by construction.

**Adapters (thin, per-harness):**

| File | Consumed by | What it does |
|---|---|---|
| `.claude-plugin/plugin.json` + `.claude-plugin/marketplace.json` | Claude Code; also GitHub Copilot CLI and Antigravity, which install Claude-format plugins directly | Declares the skills and commands; the marketplace file makes the repo installable as a plugin source |
| `.codex-plugin/plugin.json` | Codex App, Codex CLI | Points Codex's skill discovery at `./skills/` and carries the marketplace display metadata |
| `.cursor-plugin/plugin.json` | Cursor | Points Cursor at `./skills/` and `./commands/` |
| `.opencode/plugins/agentic-analytics.js` + `package.json` | OpenCode | A zero-dependency JS plugin whose `config` hook registers `skills/` with OpenCode's native skill discovery; `package.json` makes the repo installable as a git-backed OpenCode plugin |

Per-harness install steps live in the README's ["Other coding agents"](../README.md#other-coding-agents) section and `.opencode/INSTALL.md`.

## Versioning

`.claude-plugin/plugin.json` is the canonical version. Every other adapter manifest carries the same version and is stamped in lockstep as part of the release flow, so no adapter ever ships stale. Don't hand-edit versions in the adapters.

## Adding a new harness

The pattern generalizes; a new harness should need **no changes to `skills/` bodies**. Checklist:

1. **Check whether an existing adapter already works.** Several agents install Claude-format plugins as-is (that's how Copilot CLI and Antigravity are supported); if yours does, the "port" is a paragraph of install docs and nothing else.
2. **Otherwise add one adapter dir** (`.<harness>-plugin/` or the harness's convention) with the smallest manifest that registers `./skills/` – copy the closest existing adapter.
3. **Keep skills harness-neutral.** If the harness sets its own plugin-root environment variable, extend the `plugin_root=` fallback line in the skills rather than adding harness-specific wording.
4. **Wire the version.** Add any new version-carrying manifest to the release flow's lockstep list so it never ships stale.
5. **Document the install** in the README's "Other coding agents" section, honestly: if the harness needs a marketplace listing that doesn't exist yet, say "listing in progress" rather than printing an install command that won't work.
