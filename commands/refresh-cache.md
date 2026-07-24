---
description: Blow away the local data cache for the configured customer and rebuild it from S3. Use after a bad pull, a partial fetch, schema drift, or any time a report is returning stale or weird-looking numbers and you want to start clean. Leaves config (bucket.json, AWS profile) alone.
---

Invoke the `refresh-cache` skill and follow it end to end. The full flow (config load, confirm-or-offer-alternative, announce, cache deletion, 60-day re-pull, result reporting) lives in that skill; this command is only the slash-command entry point.

Apply the skill's output discipline exactly: confirm before deleting, then announce, run, stop – no narration of script output.
