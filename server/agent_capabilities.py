"""Built-in agent identities and group operations, shared with the installed SSH gate."""

AGENTS = {
    "claude": {"name": "Claude", "color": "#E08262", "capabilities": ("analysis", "worktree", "direct")},
    "hermes": {"name": "Hermes", "color": "#9B82F3", "capabilities": ("analysis", "worktree")},
    "gemini": {"name": "Antigravity", "color": "#E5A23C", "capabilities": ("analysis", "worktree")},
    "codex": {"name": "Codex", "color": "#71C9B2", "capabilities": ("analysis", "worktree", "direct")},
}
ORDER = list(AGENTS)

# Keep the original read-only flag compatible with previously installed gates.
GATE_FLAGS = {"analysis": "can_analyze", "worktree": "can_worktree", "direct": "can_direct_edit"}


def supports(agent, operation):
    return isinstance(agent, str) and operation in AGENTS.get(agent, {}).get("capabilities", ())


def approval_capabilities(agent, *, remote=False, parallel=False, enabled=True, hermes_gateway=False):
    interactive = agent in ("claude", "gemini") or (agent == "hermes" and hermes_gateway)
    decisions = ("allow_once", "deny", "allow_run") if interactive else ()
    if agent == "codex":
        decisions = ("allow_once", "deny", "allow_run", "allow_permissions")
    return {"interactive": bool(decisions), "decisions": decisions, "local": bool(decisions),
            "remote": False, "enabled": enabled and bool(decisions) and not (remote or parallel)}
