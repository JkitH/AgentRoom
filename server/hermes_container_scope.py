"""Executed by the selected Docker image's Python, without changing Hermes config."""
import os
import runpy
import sys


def readonly_tools():
    from toolsets import create_custom_toolset, resolve_toolset
    name = "agentroom-readonly"
    tools = ["read_file", "search_files"]
    create_custom_toolset(name, "Read and search project files", tools=tools)
    if set(resolve_toolset(name)) != set(tools):
        raise ValueError("這個 Hermes 版本無法限制唯讀分析工具。")
    os.environ["HERMES_TUI_TOOLSETS"] = name
    os.environ["HERMES_WRITE_SAFE_ROOT"] = os.devnull


def probe():
    try:
        readonly_tools()
        print("analysis")
    except (ImportError, TypeError, ValueError):
        pass
    try:
        from agent.file_safety import is_write_denied
        from toolsets import resolve_toolset
        root = "/tmp/agentroom-scope-probe"
        os.environ["HERMES_WRITE_SAFE_ROOT"] = root
        if (set(resolve_toolset("file")) == {"read_file", "search_files", "patch", "write_file"}
                and not is_write_denied(root + "/inside") and is_write_denied(root + "-outside/file")):
            print("worktree")
    except (ImportError, TypeError, ValueError):
        pass


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        readonly_tools()
        runpy.run_module("tui_gateway.entry", run_name="__main__")
