---
description: Top up the local data cache for the configured customer with new data from S3. Incremental – only pulls days not already on disk – and never deletes anything. Use to bring the cache up to date without the full wipe-and-rebuild refresh-cache does.
---

Invoke the `update-cache` skill and follow it end to end. The full flow (announce, config load, incremental 60-day pull, result reporting) lives in that skill; this command is only the slash-command entry point.

Apply the skill's output discipline exactly: announce, run, stop – no narration of script output.
