---
description: Remove the local config files written by /agentic-analytics:init. Leaves the events cache alone. After running this, /agentic-analytics:init walks the user through setup again from scratch (asks for the bucket, walks them through aws configure).
---

Invoke the `clear-configs` skill and follow it end to end. The full flow (announce, run the clear script) lives in that skill; this command is only the slash-command entry point.

Apply the skill's output discipline exactly: announce, run, stop – no narration of script output.
