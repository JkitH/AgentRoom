# CoMons

**[Download for Mac](https://github.com/JkitH/AgentRoom/releases/latest)** · macOS 13+ · Apple Silicon & Intel · The release page includes the DMG and its SHA-256 checksum.

**English** · [繁體中文](README.zh-TW.md) · [Quick start](#start-on-one-mac) · [SSH setup](#work-on-a-mac-mini-over-ssh) · [Roadmap](ROADMAP.md)

CoMons is a Mac app for working with **Claude Code, Codex, Antigravity and Hermes** in one chat per project. Ask one agent to review another’s work, compare answers side by side, or let several agents try the same change in separate Git worktrees.

Projects can live on this Mac or on another Mac over SSH. You can start with one local folder and one agent.

![Claude selected in the Weekend Market project with a draft asking Codex to fix a checkout test and Claude to review the diff](docs/images/agentroom-en.png)

## Start on one Mac

The DMG includes Python and Git. You can use **Separate copies** on this Mac without installing Git, Python or Xcode Command Line Tools. This build uses an ad hoc signature and has not been notarized by Apple.

1. Download the `.dmg` under **Assets** on the [latest release page](https://github.com/JkitH/AgentRoom/releases/latest). Open it, drag the app to **Applications**, then eject the disk image. Older releases use the name AgentRoom.
2. Install the agent CLIs on the Mac that holds the project. Start with one for a chat or two for **Separate copies**. Open CoMons from Applications.
3. CoMons checks your agents automatically. When one is ready, choose a local or remote folder to open the chat. Expand the agent list for installation and sign-in options. If you skip setup, use **Add folder → This Mac** in the sidebar. Use **Settings → Replay setup** to try a guided first message.
4. Select an agent above the message box and ask “Run `pwd` and show me the result.” Check that the reply names the folder you selected.

**App and browser.** Launch the installed app to start the service. You can also open [CoMons in Safari or Chrome](http://127.0.0.1:8790/) on the same Mac. If port 8790 is busy, check `~/Library/Application Support/AgentRoom/port` for the port in use. Closing the window leaves the service running. **⌘Q** stops it and any active work.

**Language.** CoMons follows the primary language of your Mac or browser. It supports Traditional Chinese, Simplified Chinese and English, with English as the fallback. The welcome window shows the two other languages in the top right. Choose **EN**, **繁** or **简** there or go to **Settings → Theme & language**. You can also [open the web app in English](http://127.0.0.1:8790/?lang=en). The app and each browser remember your choice separately. Switching keeps your draft and setup progress.

**Updating the app.** Finish active work and quit with **⌘Q**. Replace the existing app with the copy from the new DMG. CoMons was called AgentRoom before, so move any AgentRoom app to the Trash. The source installer uses `~/Applications` by default. You can also update the source and rerun the installer. Your projects, settings and conversations live separately in `~/Library/Application Support/AgentRoom/`.

<details>
<summary>Install from source or build a DMG</summary>

[Download the source ZIP](https://github.com/JkitH/AgentRoom/archive/refs/heads/main.zip) and unzip it, or open your checkout. Double-click [安裝 CoMons.command](安裝%20CoMons.command). Allow macOS to install Command Line Tools if prompted. Leave Terminal open until CoMons launches.

To build a universal DMG on a development Mac, run `./mac/build.sh --dmg` at the repository root. It verifies both [CPython builds](https://github.com/astral-sh/python-build-standalone) and the [Git source](https://www.kernel.org/pub/software/scm/git/), builds Git and writes the DMG and its SHA-256 checksum to `dist/`. Run `./tests/check_mac_bundle.sh` to test a temporary copy. Neither command replaces your installed app.

</details>

## Choose how to work

Start with one agent or open **Collaborate** for three ways to work together. In **Discuss** and **Separate copies**, choose participants above the characters. **Choose participants** in the mode menu focuses the same row. Click a character to return to one agent. During an `@` assignment, clicking a character adds a step. Choose **Back to one agent** to keep the message as plain text. **Restore steps** brings back the unchanged assignment. Replacing the message starts a new assignment. Each project has one active request at a time. Multiple agents can work on that request together.

| Mode | What happens |
| --- | --- |
| **One agent** | Pick an agent or start with `@nickname`. Mention multiple agents to preview a one-off assignment and confirm before sending. Switch agents on the next message to continue in the same chat. |
| **Discuss** | Ask two to four built-in agents the same question in read-only mode. Each reply shows its latest lines while it streams, then folds to its main point. Click to read it all. Stop one reply or refresh the page without losing the others. |
| **Divide work** | Choose 2 to 8 built-in agents that support read-only work. Assign jobs yourself or authorize one or more PMs to negotiate a plan. Open **Meeting log** in the same chat to review it. |
| **Separate copies** | Give two to four built-in agents the same task. Each starts from what is in your folder now and edits its own copy. Compare them and pick one. |

Open **+** to attach files or manage skills. You can also drag in files, paste screenshots, or type `/` to use installed skills. For eligible tasks, **+ → On quota limit** appears after you type or attach a file. If you select a backup, click its name below the message box to change it.

**Preview** stays available in the top bar. **New chat** appears after the first message. Open **Settings → Theme & language** to choose a light or dark theme or follow the system. Press ⌘⇧L or Ctrl+Shift+L to switch themes manually. For remote connections, open **Settings → Connections & system**.

Starter prompts hide as soon as you type. Switching folders keeps each project’s unsent text, attachments, participants and literal @names in this window until you reload or close it. Confirm file access again on return.

### Give several agents a job in one message

Write `@` and a name before each job. Type `@` to choose from the menu.

> Checkout keeps failing on phones. @hermes collect the reports @antigravity design a simpler flow @claude update the code

When each name has its own job, **In order** shows who goes first. Select **Edit steps** to change the assignee, task and file access directly. Press Enter or Send to review first. If you cancel the assignment or return to the previous mode, **Restore steps** brings back the unchanged draft. Each step starts as **Read only**. Changing the assignee or task resets that step to **Read only**. You can grant access again in the same editor. **Cancel changes** restores the original steps and permissions. **Apply changes** returns to review without sending. Choose **Can edit** only for steps that may change the original files. Select **Assign steps** to send or **Back to draft** to edit. Text before the first name goes to everyone. Your next message keeps your chosen mode.

Agents work in order. Each step starts only after the previous one succeeds and passes along its result. If a built-in agent’s step fails, the rest of the plan waits. Choose **Resume** or hand the step to someone else. Your approval settings still apply. If a name doesn’t match an agent, pick one or keep it as text before sending. To send the same question to everyone, put all the names first, such as `@claude @antigravity review this plan`.

### Change a task in progress

While a built-in agent works, type to add instructions. Open **⋯** beside the step counter to switch agents, add a step, queue a message, choose a backup or view the plan. Stop and resume controls stay on the task bar.

- **Switch agent** works even with an empty message box. Switch just this step or include the same agent’s later steps. To change a future step without interrupting the current one, click the step counter and choose **Reassign**.
- Send instructions to the current agent for **This step only** or **This and later steps**. For a separate job, choose **New step**, pick an agent and permissions, then choose **Insert next** or **Add to end**.
- **On quota limit** defaults to **Resume when it resets**. The same agent can resume a step automatically once, when the CLI confirms that the quota ran out and gives a future reset time. If permissions change while it waits, review them before continuing. Click **Wait for me** to stop that. If the reset time is unknown, the task waits for you. To hand over instead, before sending, open **+ → On quota limit**. During a task use **⋯ → On quota limit**. Choose a backup under **Switch automatically** for this task only. Only an explicit quota error from a local CLI triggers a switch. The backup takes over that agent’s unfinished steps with their original permissions. If it can’t take over, the task waits for you.
- If the app closes or crashes mid-task, your steps and progress are still there when you reopen it. Nothing starts until you click **Resume**.
- When an agent waits for your decision, your Mac notifies you, then reminds you after 15 minutes and again after 4 hours.
- If the same command or edit keeps failing in the same way, the chat says so and your Mac notifies you. Nothing stops by itself. Click **Switch agent**, or stop it.
- When a reply changes files, a line below it says whether tests ran after the last change. It reads the test tool’s own result, not what the agent claims. If nothing is certain, nothing is shown. These two work with Claude, and with Codex on this Mac.
- **Past chats** in the top bar keeps every chat you closed with **New chat**. Search what was said, read it, or click **Continue this chat** to pick it up again.
- **+ → Things to remember** holds short notes for this folder, one per line. Every built-in agent gets them, also in a new chat. They stay on this Mac and are never written into your folder.
- In a one-on-one chat with Claude or Codex, the empty message box shows a guess at your next message in grey. Press Tab to use it. It is never sent by itself. It uses a little extra quota. Turn it off under **Settings → Chat & permissions**.
- Your Mac doesn’t go to sleep by itself while an agent works. It sleeps as usual when only a question is waiting, or when you close the lid.

### Assign work and review meetings

If you switch away from a confirmed team, returning with the same draft restores its jobs. Confirm file access again before sending. After editing the goal, review the previous jobs or choose **Clear tasks**. Editing a member’s job resets their file access to read only.

Select **Divide work**, pick members and choose who assigns the work. Select **I will** or choose one or more PMs. Under **Advanced settings**, clear **Works on tasks** for a PM who only manages. For manual assignments or a single PM, open **Discussion limits** to adjust the budget and number of rounds. Multiple PMs show those settings automatically. **Can edit** allows changes to the original files. Review each permission request the CLI sends. Your next message in the same chat keeps the same people, PM roles and **Can edit** choices. To use a team once, set **Remember roles for** to **This task** under **Advanced settings**. After a reload, a folder switch or a new chat, choose **Can edit** again. While the team works, **Stop** is above the message box.

- Without a PM, only agents with assignments work. Leave every job blank to send the goal to all workers. Members can ask questions and suggest changes. Only PMs can propose assignments.
- PMs preserve your assignments. They may volunteer or assign authorized workers. Multiple PMs propose and vote in parallel. Conflicting assignments become alternative plans. By default you review the first plan and resolve deadlocks. Jobs run in sequence.
- “Wait for” shows prerequisites. Plans with missing or circular dependencies are excluded. If a PM sends an invalid reply, only that PM retries once. If a job fails, isn’t approved or is cut off by closing CoMons, the team waits. Choose **Try again**, skip it or reassign it. Nothing is repeated unless you ask.
- When an agent flags an edit conflict or a later local writer changes previously edited lines, the queue waits for your decision. Check the meeting log, then keep the current version or reassign. For edits already on disk the log shows the available pre-handoff copy. Files are never automatically rolled back.
- This check tracks regular project files reported by local editors, up to 1 MiB each and 128 files or 8 MiB per turn. Remote edits, symlinks and commands without reported paths may escape detection. Multiple edits to one file are checked as a single range and can trigger an extra review.
- Open the meeting card to comment, pause, decide, or call another meeting during work. Revoking a PM stops the task and clears saved roles. Completed work stays in place.
- After completion, click the card or **Meeting log** in the chat. Filter by meeting or click a count to jump to the matching event. Starting a new chat archives the log with its conversation.

Legacy API clients must explicitly set `allow_handoff: true` on each single-agent `/send` request that permits automatic handoffs. The handoff limit in Settings applies to these requests. Set it to zero to disable them.

### Review competing changes

The DMG uses its own Git for local reviews. For source installations or SSH projects, the project Mac needs Git 2.38 or later. Every version starts from the current content of the folder, including uncommitted changes. Each agent asks before it starts. Choosing **Yes, start editing** covers that run, with no further prompts for individual edits.

- Each card shows up to three changes from the agent’s reply, the file count and the verification status. If the reply has no clear results for this version, the card groups changed files instead. Expand **Read full reply** to see the original message. **Preview** shows saved HTML, Markdown, images or text from that version. HTML previews include up to eight linked stylesheets and images from the saved project, including unchanged files. Scripts and network requests stay disabled. You can still inspect changed sections. Expand **View code changes** or **View activity** for details.
- A test status requires a recognized test command with an exit code for this version. Counts come from test runner summaries. For multiple commands, open **View activity** to see individual results. After further edits, earlier results stay in **View activity** until you retest. **Not verified** means no result is available. A successful exit does not establish test coverage.
- Choose **Use this version** to put a change in your folder or **Keep backup only** to set it aside. The card includes a recovery command.
- When you select **Use this version**, CoMons checks for uncommitted changes, including new files created while you waited. If it finds any, it applies the edits without staging or committing anything. If both changed the same lines, the folder stays as it was.
- If a merge conflicts, ask an agent to prepare a fix in a fresh worktree. Approve the new run and review the result before merging.
- If the folder has no commits, choose **Save and start**, or let only Claude or Codex edit while the others read. **A single editor changes your original files immediately.**

## Permissions

Each folder starts with **Always ask**. The current setting is shown beside the send button. In a single-agent chat, a card appears when the CLI asks for permission. Its own rules may already allow an operation. Review the command or proposed changes, then choose **Allow once** or **Deny**. Where offered, **Allow this run** expires when that run ends. Handoffs and reviews start with fresh permissions.

Click **Always ask** beside the send button or on a companion’s card, or open **Settings → Chat & permissions → Ask you first?** Choose **Auto** or **Always allow** and check the computer and path before confirming. The setting applies to companions that support permission cards in that folder on that computer. Folders on a paired computer also start with **Always ask**. If only Hermes runs over SSH for a local folder, change its remote row independently of the local companions.

The change applies from the next message. The chat records each approval. **Auto** still asks about extra permissions and Claude MCP tools. **Always allow** approves individual requests automatically. Both ask about recognized high-risk actions, including recursive deletion of project folders such as `src` and `tests`. Common generated folders (`build`, `dist`, `node_modules`) are exempt from that check. Both ask before agents make separate copies.

SSH approval is tied to the host, account, pairing and working directory. Changing any of these restores **Always ask** for the new destination. Each **Divide work** task has its own setting and starts with **Always ask**. Only the Mac running CoMons can change these settings.

**Commands can modify or delete files outside the project.** CoMons checks only requests the CLI sends for approval. Some risks may go undetected. Switch back to **Always ask** at any time. Stop the current run if necessary. A decision already delivered cannot be recalled.

<details>
<summary>Agent settings and which local operations qualify for auto-approval</summary>

A request must offer both **Allow once** and **Allow for this run** to qualify. CoMons approves each eligible request once.

| Agent | Setup and behavior | Eligible operations |
| --- | --- | --- |
| [Claude Code](docs/D1-acceptance.zh-TW.md) | Hover over Claude to choose a model and reasoning effort. Approval cards use bidirectional stream JSON and the stdio callback. Tested with 2.1.153. | `Read`, `Write`, `Edit` and `Bash`. |
| [Codex](docs/D2-acceptance.zh-TW.md) | Choose a model and reasoning effort. Codex App Server uses a `workspace-write` sandbox. Review network destinations and additional permissions separately. Tested with 0.177.4. | Ordinary commands and file changes. |
| [Antigravity](docs/D4-acceptance.zh-TW.md) | Install Google’s `agy` CLI even if you have the desktop app. Select a Gemini model. Single-agent turns use `agy acp --stdio` in default mode. Tested with 1.5.31. | Recognized `run_command`, `write_file` and `edit_file` requests. |
| [Hermes](docs/D3-acceptance.zh-TW.md) | Native and Docker TUI gateways use each instance’s rules. Check the profile and working directory. Next to other agents, Hermes 1.0 and later can read, search and edit files but not run commands, and CoMons refuses edits outside its copy. The legacy local CLI skips per-command approvals. | Gateway commands that support approval for the run. |

Give Hermes instances nicknames in **Settings → Agents → Hermes profiles**. Mount the project directory in an existing Docker container. Change the model in Hermes, then click **Check agents again**. Unlinking an instance preserves its files and conversations.

[Agent controls screenshot](docs/images/sidebar-hover.png) · [Settings screenshot](docs/images/settings-agents.png) · [Approval notices](docs/D5-acceptance.zh-TW.md) · [Group approvals](docs/D6-acceptance.zh-TW.md) · [Project policies](docs/D7-acceptance.zh-TW.md)

</details>

## Work on a Mac mini over SSH

Install CoMons.app on the Mac you work from. The four built-in agents run on the remote Mac and support in-chat approvals for individual requests and handoffs.

1. On the remote Mac, enable **System Settings → General → Sharing → Remote Login** for your account. Install Command Line Tools and the agent CLIs you need. Connect both Macs over your LAN or Tailscale.
2. In CoMons, choose **Add folder → Another computer**. Enter the account and address, such as `alex@mac-mini.local`, and select **Connect and set up**.
3. In the Terminal window that opens, verify the host fingerprint and enter your remote account password if prompted. CoMons sets up a dedicated SSH key and installs the host helper. Return to the picker and choose the remote folder.

**Updating the remote Mac.** You never install CoMons there. After an app update, CoMons refreshes its remote helper over your SSH login. If SSH asks for a password, click **Reconnect** in the remote folder picker and sign in once. Check the host, account, project and working directory before approving. After a disconnect, inspect the remote files before retrying. Disconnecting the host preserves project history, SSH key authorization and CLI sign-ins.

SSH lets the app work on remote files. The web interface still listens on the local Mac. See [SSH tests and remaining external checks](docs/D8-acceptance.zh-TW.md) for what has been verified on a single Mac using OpenSSH loopback.

## Use a custom CLI in a local project

Custom agents run individually on this Mac. **They can execute commands or edit files without approval cards.** A temporary test folder changes the working directory and leaves the CLI’s file permissions unchanged.

1. Open **Settings → Agents → Custom agents → Add agent**. Enter a name, set **Command** to `python3` and click **Check**.
2. Add two arguments in separate fields, `-u` and the absolute path to one of the examples below. Keep the path in one field, even if it contains spaces. Select the matching output format.
3. Open **Test run**, enter a message and choose a temporary folder. Check the command and folder, then run the example. You should see the working directory and the first chunk, followed two seconds later by the second chunk and your message. Click **Save** and select the new agent in a local project.

| Output | CLI contract |
| --- | --- |
| [Plain text (text)](examples/custom_agents/demo_text.py) | Write to stdout, flush each chunk and exit with code 0. |
| [JSON event stream (jsonl)](examples/custom_agents/demo_events.py) | Write one JSON object per line. Send `{"type":"delta","text":"Hello"}`, then `{"type":"done"}` and exit with code 0. Report failures with `{"type":"error","message":"reason"}`. |

Each turn sends the message to stdin as UTF-8. Write diagnostics to stderr. Definitions are stored under `custom_agents` in `~/Library/Application Support/AgentRoom/config.json`. Removing an entry preserves the executable and chat history.

## More documentation

[Traditional Chinese guide](docs/USAGE.zh-TW.md) · [Simplified Chinese guide](docs/USAGE.zh-CN.md) · [Roadmap](ROADMAP.md)

## License

[MIT License](LICENSE) © 2026 JkitH.

The DMG includes Git as a separate local command-line tool. Its GPLv2 license, matching source archive and build scripts are in `CoMons.app/Contents/Resources/Git/`. Python and its third-party notices are in `Contents/Resources/Python/`.

Hermes Agent also uses MIT. If you distribute a fork or copy of Hermes Agent, its maintainers require your own Google Cloud OAuth client. See the [Hermes Agent license and credential notice](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE).
