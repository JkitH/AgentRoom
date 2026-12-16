# AgentRoom

**English** · [繁體中文](README.zh-TW.md)

AgentRoom brings Claude Code, Codex, Antigravity, and Hermes into one conversation per project. You can ask Claude to delegate a change to Codex, let Codex edit and test it, then read Claude’s review in the same thread.

Install AgentRoom on the Mac you work from. It serves the interface to its own window and to Safari or Chrome on that Mac. Each project can use a local folder or a folder on another Mac over SSH.

## Start on one Mac

1. **Install the app.** Download and unzip this repository, or open your existing checkout in Finder. Double-click the installer named [安裝 AgentRoom.command](安裝%20AgentRoom.command). If macOS prompts for Command Line Tools, click **Install** and leave the Terminal window open. AgentRoom opens when the build finishes. You can then close Terminal.
2. **Add a folder.** Use the app window or open [AgentRoom in your browser](http://127.0.0.1:8790/). If another program already uses port 8790, AgentRoom picks the next free one and saves the number in `~/Library/Application Support/AgentRoom/port`. The first launch opens a small setup window that finds your agents, helps you sign in, and asks for a project folder. You can skip it and replay it from Settings. Later, click **加入資料夾** (Add folder), choose **這台 Mac** (This Mac), then select your project directory. You can skip SSH entirely.
3. **Try a turn.** Pick an agent installed and signed in on this Mac. Send “Run `pwd` and show me the result.” The path in the streamed reply should match the folder you selected. Use **停止** (Stop) to interrupt a running turn.

**Interface language.** AgentRoom follows the first language on your Mac or in your browser. Traditional and Simplified Chinese use their respective interfaces. All other languages default to English. To override the default, choose a language in the welcome window or in **Settings → Theme & language**. You can also open the web interface with `?lang=en`. The app and each browser remember their own choice. Switching keeps your current setup step and unsent text.

For daily use, launch AgentRoom from the Applications folder in your home directory. Closing its window keeps the browser session available. **⌘Q** stops the service. Open the app again and select the same project to return to its conversation.

## Choose when to approve operations

Open **Settings → Project permissions** (設定 → 專案權限) on the Mac running AgentRoom. Check the project name and full path. Every project starts with **Manual**. The chat can ask only when the underlying CLI requests approval.

For a trusted local project, select **Auto-approve**, save and confirm the risk. Starting with your next message, AgentRoom approves eligible operations one at a time and records the source in chat. This covers ordinary Claude file operations and commands, Codex commands and file changes, recognized Antigravity commands and edits, and Hermes commands that support approval for the run. Extra permissions, Claude MCP calls and each group writer's launch still require a decision. SSH, custom CLIs and older Hermes clients keep their own behavior.

**Commands may modify or delete files, including files outside the project.** The setting survives restarts. To stop new automatic approvals, select **Manual** and save. Approvals already delivered cannot be recalled. Stop the run if necessary. Removing and re-adding a project restores Manual. [Validation and scope](docs/D7-acceptance.zh-TW.md)

## Approve local Claude Code, Codex, Hermes and Antigravity operations

When Claude needs permission, the room shows the command, file path or tool parameters. Expand the card to read a long command, file contents or an edit. **Allow once** approves that request. **Deny** lets Claude continue with the refusal. **Allow for this run** covers subsequent requests in the same execution. A new message, a handoff back to Claude, a stop or a service restart ends that grant, even when the Claude session continues.

Refresh the page or open the project in a second tab to see the same pending request. **Stop** cancels the pending operation. Local single-agent chats and local Claude handoff turns use Claude Code's native approval channel, tested with **2.1.153**. The CLI must support bidirectional stream JSON and the stdio permission callback. Claude evaluates its existing permission rules before asking the room. Group work keeps its existing tool limits.

**Claude Code, Codex, Antigravity and Hermes over SSH** support approvals in individual chats and handoffs. Pair the host again to install the updated v2 helper with ACP and Hermes TUI gateway support. Check the SSH target, account, directory and request before approving. Each handoff or review starts a new run with its own permissions. A run grant excludes Claude MCP requests, Codex network destinations and additional permissions, and unrecognized Antigravity tools. Each agent's own rules may allow changes without a prompt. For Hermes, verify the profile, nickname and working directory. In older projects without a synced folder, Hermes works in a separate scratch directory on the host. SSH never inherits local auto-approval. If you lose the connection, check the remote files before retrying. [SSH loopback tests and pending external verification](docs/D8-acceptance.zh-TW.md)

**Parallel work over SSH** requires the latest helper. Pair the host again before using it. Readers can start immediately. Check the account, remote folder, task and Git revision for each writer before granting access for one run. Each writer keeps its tool limits and works without further prompts. Review and merge worktrees yourself. A conflict fix needs a new approval. In a project with no Git commits, the designated writer changes the original files directly.

Local Codex chats and handoffs use Codex App Server over stdio, verified with **0.177.4**. The turn starts in a `workspace-write` sandbox. Command and file-change requests show the command or the proposed changes. **Allow for this run** covers eligible later requests in that run. Additional filesystem and network permissions have a separate **Allow this permission for the turn** decision. The card shows the paths or network scope before you decide. A resumed thread and each handoff start with a fresh grant. [D2 acceptance results](docs/D2-acceptance.zh-TW.md)

Local Hermes chats and handoffs support the native and Docker TUI gateways. Check the instance, operation, reason and working directory on the card. If Docker maps a different path, the card shows both directories. Use **Allow once** or **Deny**. Eligible requests also offer **Allow for this run**. AgentRoom sends individual decisions without changing Hermes session or permanent rules. [D3 verification and compatibility notes](docs/D3-acceptance.zh-TW.md)

Local and SSH Antigravity chats and handoffs use the Agent Client Protocol (ACP) with `agy acp --stdio`, verified with **1.5.31**. Antigravity applies its configured rules in `default` mode. When it asks for permission, review the command, working directory or file changes in the room. **Allow for this run** covers eligible commands, writes and edits until the current turn ends. AgentRoom sends a one-time reply for each request and never selects a persistent grant. [D4 verification and compatibility notes](docs/D4-acceptance.zh-TW.md)

Before sending a message, check the permission notice beside the agent picker. It follows the selected agent or an `@` mention. The legacy local Hermes CLI skips command approvals. If the approval mode changes while you are drafting, AgentRoom keeps your draft and asks you to review the new notice before sending again. [D5 verification and limits](docs/D5-acceptance.zh-TW.md)

In local group runs, **approve each writer separately** from the pending list above the message box. Check the task, directory and starting revision. Approval covers one restricted run without further prompts for individual edits. A direct writer changes the original project. Read-only agents can continue while writers wait. Each handoff and return for review starts with fresh permissions. A handoff to the legacy local Hermes CLI requires approval before launch. [D6 verification and limits](docs/D6-acceptance.zh-TW.md)

## Use a custom CLI in a local project

**Custom CLIs cannot request approval in chat.** Both text and JSONL carry output only. A CLI can run commands or modify files under its own settings. Review the executable, arguments and working directory before testing. A temporary directory changes the starting location and leaves the CLI's file access unchanged.

1. Open **設定 → 自己加的夥伴 → 加一位** (Settings → Companions you added → Add one) on the Mac running AgentRoom. Enter a display name and `python3` as the executable. Click **檢查** to see the executable AgentRoom found.
2. Add two separate arguments, `-u` and the full path to [demo_text.py](examples/custom_agents/demo_text.py). Paste the path as one argument, including any spaces. Choose **純文字（text）**. For a JSON event agent, use [demo_events.py](examples/custom_agents/demo_events.py) and **JSON 事件流（jsonl）**.
3. Open **試跑** (Try it), enter a message and choose a temporary folder or a local project. Review the command and working directory before running your CLI. The demo prints its first chunk immediately, waits two seconds, then echoes your message. You can stop and retry before saving. A test in a project can work with its files. Test output stays out of chat history.
4. Click **儲存** (Save), return to a project added through **這台 Mac**, and select your CLI under the message box. Each turn passes the arguments directly and sends the message to stdin as UTF-8. Custom CLIs run individually in local projects.
5. Use the same settings list to edit, disable, re-enable or remove an agent. Changes apply immediately. Disabling an agent blocks new chats and test runs until you save it as enabled again. An active turn finishes with its original settings. Removing an entry keeps the CLI, scripts and past messages with their original names.

AgentRoom stores these entries in `custom_agents` in `~/Library/Application Support/AgentRoom/config.json`. Existing entries appear in the editor. An omitted `enabled` field means `true`. AgentRoom generates a fixed ID for each new entry. SSH projects, group analysis, worktrees and automatic handoffs use the built-in agents.

| Output | What your CLI writes |
| --- | --- |
| `text` | Write answer text to stdout, flush each chunk you want displayed immediately, and exit with code 0. [Text example](examples/custom_agents/demo_text.py) |
| `jsonl` | Write one JSON object per line. Append text with `{"type":"delta","text":"Hello"}`, then send `{"type":"done"}` and exit with code 0. To report a failure, send `{"type":"error","message":"reason"}`. Write diagnostics to stderr. [Event example](examples/custom_agents/demo_events.py) |

If `config.json` contains a JSON syntax error, AgentRoom preserves the file and shows the line and column in the sidebar. Fix that location and reopen Settings. If a CLI fails during a turn, the chat shows the cause and any available stderr separately from the reply. You can send the next message even if a background helper still has an output pipe open.

## Let Claude delegate to Codex

With Claude Code and Codex both signed in on the Mac that holds the project, select **Claude** and send one request, for example:

> Ask Codex to fix the failing test and run it. When Codex finishes, review the diff and tell me whether the fix addresses the failure.

The thread shows Claude’s assignment, Codex’s result, and Claude’s review in order. You can close the browser tab while the app keeps running. **Stop** cancels the remaining handoff steps. To choose the next agent yourself, use the buttons below the message box.

## Compare replies and review changes

Choose **大家一起看** (Everyone looks) to ask any two to four of Claude, Codex, Antigravity and Hermes the same question. Each reply streams independently, has its own Stop button, and reconnects after a refresh.

Choose **各做一版** (Each makes a version) and select two to four of Claude, Codex, Antigravity and Hermes. Each starts in a separate Git worktree at the same commit. Each review card opens on the first changed file. Read what changed, then use that version or put it aside with a recoverable backup. If a merge conflicts, you can ask an available agent to prepare a resolution for review in a fresh worktree. The project stays at its current version until you approve a merge.

An agent can hand work to Claude, Codex, Antigravity or a bound Hermes instance. Each user message allows three handoffs by default, including returns for review. Adjust the limit in Settings or stop the entire chain from the conversation.

## Work on a Mac mini over SSH

| Where | First-time setup |
| --- | --- |
| Mac mini | Enable **System Settings → General → Sharing → Remote Login** for your account. Install the agent CLI you want to use there. The mini needs to be reachable from the laptop over your LAN or Tailscale. |
| Laptop, in AgentRoom | Click **加入資料夾 → 另一台電腦** (Add folder → Another computer). Enter the mini’s account and address, such as `alex@mac-mini.local`, then click **連線並設定** (Connect and set up). |
| Laptop, in Terminal | AgentRoom opens Terminal for you. Verify the host fingerprint and enter the mini’s login password if prompted. AgentRoom installs its SSH helper, sets up a dedicated key, and checks the connection. |

Return to the folder picker and select a folder on the mini. The agents run there and edit those files. Only the laptop runs AgentRoom.app. Click **重新配對** (Pair again) in the remote folder picker to update an older helper. For individual chats with Claude Code, Codex, Antigravity or Hermes, AgentRoom keeps your draft if the helper or CLI lacks approval support.

## Agents and settings

| Agent | What you can change in AgentRoom |
| --- | --- |
| Claude Code and Codex | Hover the agent above the message box to choose a model and a supported reasoning effort. The next message uses your selection. |
| Antigravity | Choose a Gemini model offered by Google’s `agy` CLI. AgentRoom needs the CLI even if the Antigravity desktop app is installed. |
| Hermes | Select a native installation or a Docker instance. Give each a nickname and address it with `@nickname`. Change its model in Hermes, then return to AgentRoom or click **重新檢查夥伴** (Recheck) in Settings to see the new model. |

- **Status at a glance.** The agents sit at the desk above the message box. The one you pick stands up, a busy one works on a laptop, one that needs your decision raises a hand, a signed-out one sleeps, and one that is not installed is a silhouette. Hover an agent for quick model and reasoning controls, or for the Hermes profile of the current project.
- **Characters.** The first four agents have default characters. Pick another in Settings. Two agents can never share one.
- **Light and dark.** Switch with the button at the bottom of the sidebar, or let AgentRoom follow the system in Settings.
- **Settings page.** Click **設定** (Settings) at the bottom of the sidebar. Every option has a plain-language explanation: turn each agent on or off (a turned-off agent leaves the desk and cannot receive messages), set the model, reasoning effort and CLI path per machine, nickname or unbind Hermes instances, rename the two machines and manage SSH pairing, edit the `path_map` synced folders and `extra_hosts`, tune the no-output timeout, sync wait and hand-over size limits, and switch the interface language, preview auto-refresh and the raw-output debug log.
- **Hermes on two machines.** A project marked as the laptop uses the laptop’s own Hermes, while a project on the Mac mini uses the mini’s. The settings page shows each machine’s Hermes status separately, so “not installed” on the laptop is not confused with a healthy Hermes on the mini.
- **Multiple Hermes instances.** Start Docker Desktop and click **Recheck**. For an existing container, mount the project directory so Hermes can edit it. AgentRoom can also use an existing `hermes-data` volume with the official image. Each instance keeps its own agent session.
- **Removing a Hermes instance.** In **設定 → Hermes 的身分**, choose **請它離開** (Ask it to leave). Choose **請它回來** (Ask it back) to use it again, or **永久移除** (Remove permanently) to keep it out of AgentRoom after rescans and restarts. Its installation, Docker data, and past conversations are preserved.
- **Disconnecting a Mac mini.** Disconnect the remote Mac from the project picker. Project history, the host’s SSH key authorization, and CLI sign-ins such as Claude Code and Codex are preserved.
- **Execution permissions.** Codex uses a `workspace-write` sandbox. Local and SSH chats show permission requests from Claude Code, Codex, Antigravity and compatible Hermes gateways. Each CLI decides when to ask. The legacy local Hermes CLI can run commands without individual approval. Native and Docker Hermes gateways use their instance’s approval settings. Choose projects you trust.

![The desk: hover an agent to switch its model and reasoning effort](docs/images/sidebar-hover.png)

![Settings: per-agent switches, characters and models](docs/images/settings-agents.png)

You can also paste screenshots, attach files, invoke installed skills with `/`, and preview project pages alongside the chat. For profile settings and host permissions, see the [detailed usage guide (Traditional Chinese)](docs/USAGE.zh-TW.md).

## License

AgentRoom is distributed under the [MIT License](LICENSE), copyright © 2026 JkitH.

Hermes Agent also uses MIT. If you distribute a fork or a copy of Hermes Agent, its maintainers require you to use your own Google Cloud OAuth client. See the [Hermes Agent license and credential notice](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE).
