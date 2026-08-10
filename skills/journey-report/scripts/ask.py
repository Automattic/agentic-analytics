#!/usr/bin/env python3
"""Put the question to Claude Code and hand back what it said.

The question box is the command line, moved into the page. It does not answer
anything, knows nothing about the data, and does not tell the agent how to
work. It takes the sentence the user typed, passes it verbatim to ``claude``
with the plugin loaded, and gives the reply back for the page to render.

    claude -p "<the question, verbatim>" --output-format json \\
           --permission-mode dontAsk --allowedTools <read-only set> \\
           [--resume <session>]

That is the whole module, and the restraint is the design. Two earlier versions
tried to help: one matched keywords against a fixed catalogue of queries, the
other briefed the agent with a schema and a house style. Both were the same
mistake in different clothes -- a second, worse copy of reasoning that already
lives in the plugin, and both broke the moment a question fell outside what
they had anticipated. The plugin knows where the lake is, what a visit is and
how to answer. Anything added here can only get in its way.

``--resume`` threads the session, so "and the month before?" means something.

The permission flags are the one thing that is not obvious. Nobody is sitting
at a prompt to approve a tool call, so ``dontAsk`` is right -- but on its own it
denies everything, and the agent replies that it could not read anything and
has no numbers. The tools it needs to answer have to be named. They are all
read-only: the box is for asking questions, not for changing files.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any, Dict, Optional

# A question can send the agent off to run the report itself, which is minutes,
# not seconds. Cutting it off early would look like a bug in the box.
DEFAULT_TIMEOUT = 600

# What answering a question actually takes. Bash carries the weight: the plugin
# queries DuckDB through it. Write and Edit are deliberately absent -- a
# question should not be able to change anything on the way to an answer.
ALLOWED_TOOLS = ["Bash", "Read", "Glob", "Grep", "Skill", "Task", "TodoWrite"]

# dontAsk never prompts, which is what a headless run needs. Overridable
# because a machine with stricter settings may need bypassPermissions, and
# finding that out should not mean editing this file.
PERMISSION_MODE = os.environ.get("JOURNEY_ASK_PERMISSION_MODE", "dontAsk")


class AgentUnavailable(RuntimeError):
    """Claude Code is not on PATH, so there is nothing to ask."""


def claude_binary() -> Optional[str]:
    return os.environ.get("CLAUDE_BIN") or shutil.which("claude")


def default_cwd() -> str:
    """Run where the plugin's data lives, as a terminal session would."""
    return (os.environ.get("AGENTIC_ANALYTICS_DATA_DIR")
            or os.path.expanduser("~/.local/share/agentic-analytics"))


def denied_tools(payload: Dict[str, Any]) -> list:
    """Tool names the run was refused, from whatever shape the CLI reports."""
    names = []
    for d in payload.get("permission_denials") or []:
        if isinstance(d, dict):
            names.append(d.get("tool_name") or d.get("tool") or "a tool")
        else:
            names.append(str(d))
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n); out.append(n)
    return out


def permission_help(denied: list) -> str:
    return ("Claude Code was not allowed to use {}, so it could not reach the "
            "data. Restart the report, or set "
            "JOURNEY_ASK_PERMISSION_MODE=bypassPermissions before starting it "
            "if this machine's permission settings are stricter than the "
            "default.".format(" or ".join(denied) or "its tools"))


def ask_agent(question: str,
              session_id: Optional[str] = None,
              cwd: Optional[str] = None,
              timeout: int = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    """Ask, and return {answer, session_id} or {error}."""
    binary = claude_binary()
    if not binary:
        raise AgentUnavailable(
            "The `claude` command is not on PATH, so the report has nothing to "
            "ask. The question box is Claude Code, which is what the plugin "
            "runs inside.")

    cmd = [binary, "-p", question.strip(),
           "--output-format", "json",
           # Nobody is sitting at a prompt to approve a tool call, so never
           # prompt -- and say what may run, or nothing may.
           "--permission-mode", PERMISSION_MODE,
           "--allowedTools"] + list(ALLOWED_TOOLS)
    if session_id:
        cmd += ["--resume", session_id]

    workdir = cwd or default_cwd()
    if not os.path.isdir(workdir):
        workdir = os.path.expanduser("~")

    try:
        # stdin must be closed: headless Claude waits on it otherwise and every
        # question stalls for seconds before it gives up.
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, cwd=workdir,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"error": "The agent took longer than {}s and was stopped."
                         .format(timeout)}

    if proc.returncode != 0 and not proc.stdout.strip():
        return {"error": "claude exited {}: {}".format(
            proc.returncode, (proc.stderr or "").strip()[:400] or "no output")}

    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        # Better to show what came back than to claim the agent said nothing.
        return {"error": "Could not read the agent's reply: {}".format(
            proc.stdout.strip()[:400] or "empty")}

    text = (payload.get("result") or "").strip()
    denied = denied_tools(payload)
    if payload.get("is_error"):
        return {"error": text or "The agent reported an error.",
                "session_id": payload.get("session_id")}
    if denied and not text:
        # The failure this exists to name. Without it the page shows the
        # agent's own words -- "I have no numbers for your site" -- which
        # reads like missing data rather than a blocked tool call.
        return {"error": permission_help(denied),
                "session_id": payload.get("session_id")}
    out = {"answer": text,
           "session_id": payload.get("session_id"),
           "cost_usd": payload.get("total_cost_usd"),
           "duration_ms": payload.get("duration_ms")}
    if denied:
        # It answered anyway, so this is a caveat, not a failure.
        out["denied"] = permission_help(denied)
    return out


if __name__ == "__main__":  # a one-off from the terminal, to check the wiring
    import sys
    out = ask_agent(" ".join(sys.argv[1:]) or "what does the journey report say?")
    print(out.get("answer") or out.get("error"))
