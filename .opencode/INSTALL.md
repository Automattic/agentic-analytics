# Installing Agentic Analytics for OpenCode

## Prerequisites

- [OpenCode.ai](https://opencode.ai) installed
- Everything under "Before you start" in the plugin's main README (a Parse.ly Data Pipeline subscription and your access credentials)

## Installation

Add the plugin to the `plugin` array in your `opencode.json` (global or project-level):

```json
{
  "plugin": ["agentic-analytics@git+https://github.com/Automattic/agentic-analytics.git"]
}
```

Restart OpenCode. The plugin installs through OpenCode's plugin manager and registers all skills.

Verify by asking: "What can agentic analytics do?" – the getting-started skill should be discoverable.

To pin a specific version:

```json
{
  "plugin": ["agentic-analytics@git+https://github.com/Automattic/agentic-analytics.git#v0.9.3"]
}
```

## Usage

OpenCode loads the plugin's skills; there are no slash commands here. Ask in plain language:

- "Set up agentic analytics" – first-run onboarding (bucket name, AWS credentials, connectivity check)
- "Run the staircase report" – the audience-relationship report
- "Run the staircase report for your-site.com" – filtered to one site
- "Run the journey report" – how far into the site a visit gets and where it ends
- "Refresh the analytics cache" – wipe and re-pull the local data cache
- "Clear the agentic analytics configs" – reset setup

## Troubleshooting

### Plugin not loading

1. Check logs: `opencode run --print-logs "hello" 2>&1 | grep -i agentic`
2. Verify the plugin line in your `opencode.json`
3. Make sure you're running a recent version of OpenCode

### Skills not found

Ask OpenCode to list its skills. If the agentic-analytics skills are missing, the plugin isn't loading (see above).
