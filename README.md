# AgentRoom

**English** · [繁體中文](README.zh-TW.md)

AgentRoom brings Claude Code, Codex, Antigravity, and Hermes into one conversation per project. You can ask Claude to delegate a change to Codex, let Codex edit and test it, then read Claude’s review in the same thread.

Install AgentRoom on the Mac you work from. It serves the interface to its own window and to Safari or Chrome on that Mac. Each project can use a local folder or a folder on another Mac over SSH.

## Start on one Mac

1. **Install the app.** Download and unzip this repository, or open your existing checkout in Finder. Double-click the installer named [安裝 AgentRoom.command](安裝%20AgentRoom.command). If macOS prompts for Command Line Tools, click **Install** and leave the Terminal window open. AgentRoom opens when the build finishes. You can then close Terminal.
2. **Add a folder.** Use the app window or open [AgentRoom in your browser](http://127.0.0.1:8790/). Click **加入專案資料夾** (Add project folder), choose **這台 Mac** (This Mac), then select your project directory. You can skip SSH entirely.
3. **Try a turn.** Pick an agent installed and signed in on this Mac. Send “Run `pwd` and show me the result.” The path in the streamed reply should match the folder you selected. Use **停止** (Stop) to interrupt a running turn.

For daily use, launch AgentRoom from the Applications folder in your home directory. Closing its window keeps the browser session available. **⌘Q** stops the service. Open the app again and select the same project to return to its conversation.

## Use a custom CLI in a local project

You can try both streaming formats with the `python3` already on your Mac. Open `~/Library/Application Support/AgentRoom/config.json` and append the two entries below to the top-level `custom_agents` array. If the array is missing, add it alongside your existing settings. Run `pwd` in the folder containing this README and replace both occurrences of `/path/to/AgentRoom` with that path.

```json
{
  "custom_agents": [
    {
      "id": "demo-text",
      "name": "Python Text",
      "command": "python3",
      "args": ["-u", "/path/to/AgentRoom/examples/custom_agents/demo_text.py"],
      "output": "text"
    },
    {
      "id": "demo-events",
      "name": "Python Events",
      "command": "python3",
      "args": ["-u", "/path/to/AgentRoom/examples/custom_agents/demo_events.py"],
      "output": "jsonl"
    }
  ]
}
```

1. **Restart and select a CLI.** Quit AgentRoom with **⌘Q**, reopen it, and open a project added through **這台 Mac** (This Mac). Select **Python Text** below the message box.
2. **Try both formats.** Send `Hello "$HOME"`. The text demo shows the project directory and its first chunk immediately. Two seconds later it displays the second chunk and echoes your message, including the literal `$HOME`. Select **Python Events** and send another message to see the same result streamed as JSON events.
3. **Stop and send again.** Press **停止** (Stop) after the first chunk. AgentRoom sends `SIGTERM` so the CLI can clean up. After three seconds it force-stops any remaining processes in that group. Once the room marks the turn as stopped, you can send another message. Refresh the page to see each saved reply under the CLI that produced it.

To register your own CLI, add another entry with a unique `id` and restart. The sidebar identifies invalid entries, including duplicate IDs and reserved IDs such as `gemini`. Each message starts the selected command in the project directory, passes each `args` item directly, writes the prompt to stdin as UTF-8, then closes stdin. Keep a path containing spaces in one argument. Each local project turn can use one custom CLI. SSH projects, group analysis, worktrees, and automatic handoffs use the built-in agents.

| Output | What your CLI writes |
| --- | --- |
| `text` | Write answer text to stdout, flush each chunk you want displayed immediately, and exit with code 0. [Text example](examples/custom_agents/demo_text.py) |
| `jsonl` | Write one JSON object per line. Append text with `{"type":"delta","text":"Hello"}`, then send `{"type":"done"}` and exit with code 0. To report a failure, send `{"type":"error","message":"reason"}`. Write diagnostics to stderr. [Event example](examples/custom_agents/demo_events.py) |

If `config.json` contains a JSON syntax error, AgentRoom preserves the file and shows the line and column in the sidebar. Fix that location and restart AgentRoom. If a CLI fails during a turn, the chat shows the cause and any available stderr separately from the reply. You can send the next message even if a background helper still has an output pipe open.

## Let Claude delegate to Codex

With Claude Code and Codex both signed in on the Mac that holds the project, select **Claude** and send one request, for example:

> Ask Codex to fix the failing test and run it. When Codex finishes, review the diff and tell me whether the fix addresses the failure.

The thread shows Claude’s assignment, Codex’s result, and Claude’s review in order. You can close the browser tab while the app keeps running. **Stop** cancels the remaining handoff steps. To choose the next agent yourself, use the buttons below the message box.

## Compare replies and review changes

Choose **多人唯讀分析** to ask any two to four of Claude, Codex, Antigravity and Hermes the same question. Each reply streams independently, has its own Stop button, and reconnects after a refresh.

Choose **獨立改檔** and select two to four of Claude, Codex, Antigravity and Hermes. Each starts in a separate Git worktree at the same commit. Open a file in a review card to see its diff, then merge that version or discard it with a recoverable backup. If a merge conflicts, you can ask an available agent to prepare a resolution for review in a fresh worktree. The project stays at its current version until you approve a merge.

An agent can hand work to Claude, Codex, Antigravity or a bound Hermes instance. Each user message allows three handoffs by default, including returns for review. Adjust the limit in Settings or stop the entire chain from the conversation.

## Work on a Mac mini over SSH

| Where | First-time setup |
| --- | --- |
| Mac mini | Enable **System Settings → General → Sharing → Remote Login** for your account. Install the agent CLI you want to use there. The mini needs to be reachable from the laptop over your LAN or Tailscale. |
| Laptop, in AgentRoom | Click **加入專案資料夾 → 遠端主機（SSH）**. Enter the mini’s account and address, such as `alex@mac-mini.local`, then click **連線並設定** (Connect and set up). |
| Laptop, in Terminal | AgentRoom opens Terminal for you. Verify the host fingerprint and enter the mini’s login password if prompted. AgentRoom installs its SSH helper, sets up a dedicated key, and checks the connection. |

Return to the folder picker and select a folder on the mini. The agents run there and edit those files. Only the laptop runs AgentRoom.app. If the mini was paired with an older version, click **重新配對** (Pair again) in the remote folder picker to update the helper for automatic handoffs.

## Agents and settings

| Agent | What you can change in AgentRoom |
| --- | --- |
| Claude Code and Codex | Hover the agent in the sidebar to choose a model and a supported reasoning effort. The next message uses your selection. |
| Antigravity | Choose a Gemini model offered by Google’s `agy` CLI. AgentRoom needs the CLI even if the Antigravity desktop app is installed. |
| Hermes | Select a native installation or a Docker instance. Give each a nickname and address it with `@nickname`. Change its model in Hermes, then return to AgentRoom or click **重新檢查** (Recheck) to see the new model. |

- **Status at a glance.** Each sidebar row shows only a status light: green when the agent is ready, yellow while it is being checked, red when it is not installed, signed out, or unreachable, and a short word saying why. Hover a row for quick model and reasoning controls, or for the Hermes profile of the current project.
- **Settings page.** Click the gear at the bottom of the sidebar for a full page with a plain-language explanation for every option: turn each agent on or off (a turned-off agent disappears from the sidebar and cannot receive messages), set the model, reasoning effort and CLI path per machine, nickname or unbind Hermes instances, rename the two machines and manage SSH pairing, edit the `path_map` synced folders and `extra_hosts`, tune the no-output timeout, sync wait and hand-over size limits, and switch the interface language, preview auto-refresh and the raw-output debug log.
- **Hermes on two machines.** A project marked as the laptop uses the laptop’s own Hermes, while a project on the Mac mini uses the mini’s. The settings page shows each machine’s Hermes status separately, so “not installed” on the laptop is not confused with a healthy Hermes on the mini.
- **Multiple Hermes instances.** Start Docker Desktop and click **Recheck**. For an existing container, mount the project directory so Hermes can edit it. AgentRoom can also use an existing `hermes-data` volume with the official image. Each instance keeps its own agent session.
- **Removing a Hermes instance.** Unbind it in the sidebar, then expand the unbound list. Choose **重新綁定** (Rebind) to use it again, or **永久刪除** (Delete permanently) to keep it out of AgentRoom after rescans and restarts. Its installation, Docker data, and past conversations are preserved.
- **Disconnecting a Mac mini.** Disconnect the remote Mac from the project picker. Project history, the host’s SSH key authorization, and CLI sign-ins such as Claude Code and Codex are preserved.
- **Execution permissions.** Codex uses a `workspace-write` sandbox. Claude Code, Antigravity, and the legacy Hermes CLI can run commands without individual approval. Native and Docker Hermes gateways use their instance’s approval settings. Choose projects you trust.

![Hover a sidebar row to switch the model and reasoning effort](docs/images/sidebar-hover.png)

![The settings page: per-agent switches, per-machine models, and Hermes status for each machine](docs/images/settings-agents.png)

You can also paste screenshots, attach files, invoke installed skills with `/`, and preview project pages alongside the chat. For profile settings and host permissions, see the [detailed usage guide (Traditional Chinese)](docs/USAGE.zh-TW.md).

## License

AgentRoom is distributed under the [MIT License](LICENSE), copyright © 2026 JkitH.

Hermes Agent also uses MIT. If you distribute a fork or a copy of Hermes Agent, its maintainers require you to use your own Google Cloud OAuth client. See the [Hermes Agent license and credential notice](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE).
