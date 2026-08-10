---
description: Run the Journey Report — how far into the site a visit gets, and where it ends. Shows engagement depth against a prior window, a three-level route tree with exit as a real branch at every level, a loss map of the pages that end visits, and a scoreboard of the site's sections. Sections are derived from the URL path, so no site-specific setup is needed. Optional site ID argument filters to one site; without one, the engine resolves it from config or from the lake. Outputs the report markdown only, with a file:// link to the HTML version at the bottom.
argument-hint: "[<site-id>] (optional; resolved from config or from the lake when omitted)"
---

Invoke the `journey-report` skill and follow it end to end. The full flow (config load, cache top-up, engine invocation, consistency gate, output contract) lives in that skill; this command is only the slash-command entry point.

`$ARGUMENTS` is the optional **site ID**. Empty, the engine resolves it: the `journey.site` key in `bucket.json` if present, otherwise the lake's only apikey. Non-empty, it runs against that apikey instead.

There is no separate config file to create. Journey settings are an optional `journey` key in the `bucket.json` the init flow already writes, and the report runs on defaults without it.

By default the skill **serves** the report so the question box on the page can reach the data; say the URL and stop. If the user asks for a file to keep or share, it writes one instead, and then the output contract applies exactly: report markdown verbatim, then the `file://` HTML link, no preamble, no postscript, no narration.

If the engine exits non-zero because a consistency check failed, show the error verbatim and stop. Do not re-run with `--no-strict`.
