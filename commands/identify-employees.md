---
description: Detect whether the configured customer's tracker tags employee/internal pageviews via `extra_data` (e.g., `extra_data['Internal'] = true`) and save the filter to `bucket.json` so audience reports exclude that traffic. Idempotent. Auto-applies only on unambiguous matches; otherwise a silent no-op.
argument-hint: "[--clear] (optional; pass --clear to remove an existing filter without re-detecting)"
---

Invoke the `identify-employees` skill and follow it end to end. The full flow (config load, detection or clear, result reporting) lives in that skill; this command is only the slash-command entry point.

If `$ARGUMENTS` is `--clear`, follow the skill's clear path (remove any saved filter without re-detecting). Otherwise run detection.

Apply the skill's output discipline exactly: output the script's one-line result verbatim and stop.
