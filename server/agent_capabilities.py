"""Built-in agent identities and group operations, shared with the installed SSH gate."""

AGENTS = {
    "claude": {"name": "Claude", "color": "#E08262", "capabilities": ("analysis", "worktree", "direct")},
    "hermes": {"name": "Hermes", "color": "#9B82F3", "capabilities": ("analysis", "worktree")},
    "gemini": {"name": "Antigravity", "color": "#E5A23C", "capabilities": ("analysis", "worktree")},
    "codex": {"name": "Codex", "color": "#71C9B2", "capabilities": ("analysis", "worktree", "direct")},
}
ORDER = list(AGENTS)

# Raise this whenever a file in pairing.GATE_FILES changes. The laptop updates hosts that report less.
GATE_VERSION = 12

# Keep the original read-only flag compatible with previously installed gates.
GATE_FLAGS = {"analysis": "can_analyze", "worktree": "can_worktree", "direct": "can_direct_edit"}


def supports(agent, operation):
    return isinstance(agent, str) and operation in AGENTS.get(agent, {}).get("capabilities", ())


SSH_APPROVAL_AGENTS = ("claude", "codex", "gemini", "hermes")
LAUNCH_APPROVALS = ("worktree", "direct", "legacy_handoff")

# A policy can answer only these normalized interactive operations. The
# adapter still narrows the options for each individual native request.
AUTO_OPERATIONS = {
    "claude": ("read", "write", "edit", "bash"),
    "codex": ("bash", "file_change"),
    "gemini": ("bash", "write", "edit"),
    "hermes": ("hermes",),
}


def approval_capabilities(agent, *, remote=False, parallel=False, enabled=True, hermes_gateway=False,
                          writer=None, handoff=False, ssh_interactive=False, ssh_group=False):
    """Describe the selected launch path, independently of executable availability."""
    protocol = {"claude": "Claude Code stdio", "gemini": "Antigravity ACP", "codex": "Codex App Server"}.get(agent)
    if agent == "hermes" and (hermes_gateway or ssh_interactive):
        protocol = "Hermes TUI gateway"
    decisions = ("allow_once", "deny", "allow_run") if protocol else ()
    if agent == "codex":
        decisions += ("allow_permissions",)
    # Group processes keep their restricted adapters. Authorize the writer
    # before launch without enabling native sandbox escalation in those adapters.
    if remote and parallel and ssh_group:
        operation = writer or "analysis"
        enabled = enabled and supports(agent, operation)
        return {"mode": "ssh_group", "group": operation, "protocol": "SSH", "interactive": False,
                "decisions": ("deny", "allow_run") if enabled and operation in ("worktree", "direct") else (),
                "local": False, "remote": True, "enabled": enabled}
    if not remote and parallel and writer in ("worktree", "direct") and supports(agent, writer):
        mode = writer
    elif parallel:
        mode = "parallel"
    elif remote and agent in SSH_APPROVAL_AGENTS and ssh_interactive:
        mode = "ssh_interactive"
    elif remote:
        mode = "ssh"
    elif protocol:
        mode = "interactive"
    elif agent == "hermes" and handoff:
        mode = "legacy_handoff"
    else:
        mode = "legacy_hermes" if agent == "hermes" else "custom_cli"
    interactive = mode in ("interactive", "ssh_interactive")
    launch = mode in LAUNCH_APPROVALS
    if launch:
        decisions = ("deny", "allow_run")
    enabled = enabled and (interactive or launch)
    return {"mode": mode, "protocol": protocol if interactive else None,
            "interactive": interactive, "decisions": decisions if enabled else (),
            "local": bool(protocol) or launch, "remote": mode == "ssh_interactive", "enabled": enabled}
