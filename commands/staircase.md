---
description: Run the audience-relationship (staircase) report against the configured Parse.ly bucket. Optional site ID argument filters to a single site within the bucket; without one, the report runs across every site in the bucket. Outputs the report markdown only, with a file:// link to the HTML version at the bottom.
argument-hint: "[<site-id>] (optional; leave blank to run against all sites in your bucket)"
---

Invoke the `staircase-report` skill and follow it end to end. The full flow (config load, cache pull, window selection, script invocation, output contract) lives in that skill; this command is only the slash-command entry point.

`$ARGUMENTS` is the skill's optional **site ID filter**: empty means "run across all sites in the configured bucket"; non-empty means "filter to that one site (e.g. `your-site.com`)."

Apply the skill's output contract exactly: report markdown verbatim, then the `file://` HTML link, no preamble, no postscript, no narration.
