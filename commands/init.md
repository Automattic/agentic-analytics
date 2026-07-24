---
description: Walk a new user through first-time setup of the agentic-analytics plugin. This command asks for the bucket name, walks the user through `aws configure` for their AWS credentials, verifies bucket access, and persists the runtime config. Idempotent, safe to rerun – picks up the bucket from `bucket.json` on subsequent runs.
---

Invoke the `getting-started` skill and follow it end to end. The full first-run flow (greeting, bucket name, prerequisites, AWS credentials, connectivity check, config persistence, what-to-try-next) lives in that skill; this command is only the slash-command entry point.

Apply the skill's output discipline exactly: verbatim blockquotes, silent steps stay silent, no task lists, no narration.
