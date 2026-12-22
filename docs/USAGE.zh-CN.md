# AgentRoom 使用说明（本地项目与 SSH 主机）

> 服务在笔记本上运行。首次使用请[下载 DMG](https://github.com/JkitH/AgentRoom/releases/latest/download/AgentRoom-universal.dmg)，将 AgentRoom 拖到「应用程序」后打开。Safari 和 Chrome 也可以开启 [本地网页](http://127.0.0.1:8790/)。如果 8790 端口已被占用，AgentRoom 会改用下一个可用的端口，号码存在 `~/Library/Application Support/AgentRoom/port`。「笔记本」是你手上那台、「主机」是透过 SSH 连接的远程 Mac；两个名字都可以在左下角「机器名称」改成你喜欢的。开源后的方向见 [ROADMAP.md](../ROADMAP.md)。
> 在「设置 → 外观与语言」切换界面语言，也可以在网址后面加 `?lang=zh-CN` 切换到简体中文。选择英文界面时，四位内置助手默认用英文报告进度和回复，交接后也一样。想用其他语言，直接在消息中指定即可。切换语言从下一条消息生效，过去的对话会保留原文。

一个项目文件夹 = 一段对话。对话中随时可以换 Claude / Hermes / Antigravity / Codex 接手；
换人时，新的 agent 会拿到「它不在时发生的事」，不用从头讲。

## 谁在哪台跑

本地项目默认使用笔记本上的 CLI。配对另一台 Mac 后，打开输入框上方的 Hermes 卡片，点击「改用主机的 Hermes」。即使笔记本没装 Hermes 也能切换。每个文件夹都会记住自己的选择，在同一张卡片中可以切回笔记本。其他伙伴仍在笔记本运行，对话记录会保留。

远程 Hermes 可以单独回答或接手任务。设置同步文件夹映射后，它会使用主机上的副本。没有映射时，它只能根据对话回答，看不到本地文件和附件。多人模式只列出能在项目所在电脑上执行该操作的伙伴。

下表是本地项目选用主机 Hermes 时的配置。

| | 在哪里跑 | 用谁的登录 / 设置 |
|---|---|---|
| App + 服务 | 笔记本（`/Applications/AgentRoom.app` 或 `~/Applications/AgentRoom.app`） | — |
| Claude | 笔记本 | 笔记本上 `claude` 的订阅账号 |
| Codex | 笔记本 | 笔记本上 Codex CLI 登录的账号 |
| Antigravity | 笔记本 | 笔记本上 `agy`（Antigravity CLI）的 Google 账号 |
| Hermes | 主机 | 主机的 `~/.hermes`（默认 profile） |

项目文件夹在主机上（清单里标「主机」）时，四个 agent 都在主机上跑，改的就是主机上的文件，
用主机自己的 Claude / Antigravity 登录（见「主机上的项目」）。

## 怎么用

- 打开 AgentRoom.app（服务跟着 App 开；关窗口不会停，⌘Q 才停）
- 点「加入文件夹」选「这台 Mac」或「另一台电脑」。
- 选「这台 Mac」时，桌面 App 会开原生选择器，Safari 或 Chrome 会开网页文件夹选择器。即使已设置 SSH，每个新本地项目仍使用本地的 CLI。
- 第一次选 SSH 时，先在 Mac mini 开启「远程登录」。在笔记本填入 Mac mini 的账号和位址，按「连接并设置」，依自动开启的终端提示登录。网页会在配对成功后显示远程文件夹。
- 输入框上方的 Claude｜Hermes｜Antigravity｜Codex 选谁回答（⌘1 到 ⌘9 依画面顺序切换），或在消息开头打 `@antigravity`、`@hermes` 等名称；输入框和送出键跟着换成那个 agent 的颜色。工作中送出键变成「停止 <agent>」
- 一句话可以分派给好几位，例如 `手机结账一直失败。@hermes 整理反馈 @antigravity 设计流程 @claude 改好程序`。每个 `@名字` 后面的文字是那一位的工作，第一个名字之前的文字每位都会看到。英文不区分大小写，中文前后不必加空格，也可用 Hermes 的昵称。
  - 输入 `@` 会列出伙伴和昵称，用上下键选择、Enter 或 Tab 填入、Esc 关闭，也可以直接点击。
  - 发送前，输入框上方会列出每位的工作，并可选「只看」或「可修改文件」。选「一位回答」时先设为「可修改文件」，多人模式先设为「只看」。「可修改文件」沿用该伙伴原本的批准方式。自定义 CLI 只能在本机项目使用，也不能限制为「只看」。
  - 一次可分派二到八段，依次进行，每段都会收到前一位的回复。同一位写两次就做两段。`@claude 和 @codex 检查测试` 这样连着写，两位会各做一次同样的工作。
  - 有一位出错、没有回复或被停止，后面的就不会开始，对话会列出没有执行的工作。等待期间若伙伴改名、停用或 SSH 配对改变，也会停在那一段。
  - 分派中的伙伴不能再把工作转交给别人，交接次数上限也不适用。
  - 名字对不上或只有 `@` 时，请选「交给」某位或「当成一般文字」，处理完才能发送。电子邮件、网址、`@types/node` 这类包名和代码里的 `@` 不算点名。想整句照原样发送，点「不要分派」。
  - 分派的工作里，`/技能` 会作为普通文本处理。
- 从桌边右侧的菜单选「大家一起看」，从 Claude、Codex、Antigravity、Hermes 中任选两到四位，也可直接输入 `@claude @antigravity 请分析这个问题`。每张回复卡独立显示实时输出，各有停止按钮。刷新页面会接回各自的进度。
- Antigravity 在只读分析时会收到最多 128 个经过筛选的项目相对路径，再按需读取文件。清单不完整时会注明，并跳过隐藏文件、符号链接和常见的密钥文件。
- 从同一个菜单选「各做一版」，用按钮或消息开头的 `@` 从 Claude、Codex、Antigravity、Hermes 中选两到四位。每位都从当前分支的同一提交建立独立的 Git worktree。未提交的更改留在原项目。如果文件夹还没有提交，可选「建立起始版本」，或指定一位直接改原文件、其余参与者只读。
- 若选择运行中的 Docker Hermes，容器需要可写入的 Git 目录挂载，且 Hermes 版本须支持限制文件工具的写入范围。远程项目如果无法选择多人模式，打开菜单会重新检查主机。如果提示更新远程门卫，点击「重新配对」，在终端完成登录后回到原项目。
- 每张改文件卡会先打开第一个改过的文件，也能点其他文件名看内容。点「用这一版」会把该份更改合入卡片上标示的分支。「不用，先备份起来」会留下找回命令。如果合并有冲突，原项目会保留原状，可选一位当前能独立改文件的 agent 处理冲突，再单独审查修正版。刷新后可继续审查。DMG 版使用内置 Git。从源码安装或使用 SSH 时，项目所在的 Mac 需要 Git 2.38 及以上版本。
- 合并或放弃后，AgentRoom 会清理 worktree 和临时分支。如果仍有未提交或被 Git 忽略的文件，会保留目录并显示路径。备份只包含已审查的提交。请先移走需要保留的文件，处理剩余更改后点「再清一次副本」。
- 「停止」中止工作中的 agent；「新对话」封存目前对话、四个 agent 都从头开始
- 需要 Claude 派工时，直接对 Claude 说「请把这个修改交给 Codex，完成后你来验收」。展开「委派内容」可以看 Codex 收到的工作。Codex 会在同一个项目运行，完成后 Claude 会拿到原始需求、委派内容与回报，接回来检查。
- Claude、Codex、Antigravity 和已绑定的 Hermes 都能接手工作。在回复开头写 `@Antigravity 请检查这项更改`，服务就会把原始需求与交办内容传给它。每条用户消息默认最多交接三次，交回验收也算一次。可在设置中调整为 0 到 20 次，或在工作中点「停止整条交接」。只要服务持续运行，关闭标签页后交接仍会继续。旧版 SSH 主机请在远程文件夹选择器点「重新配对」更新门卫。
- Claude 和 Codex 登录后，在左侧各自的模型菜单调整模型，再按「推理强度」选该模型支持的等级。设置从下一则消息生效，各台 Mac 分别记住你的选择。Claude 提供 Ultracode 时，可以在同一处开关。
- 把鼠标移到桌边的伙伴上就能选模型，每则回复下方会标出是哪个模型回的：
  - Claude 和 Codex 的模型清单由项目所在 Mac 的 CLI 提供，也可以选「使用 CLI 默认」。
  - Antigravity 显示 `agy` 提供的 Gemini 模型。
  - Hermes 只显示该实例或远程 profile 自己设置的模型。在 Hermes 切换模型后，回到 AgentRoom 或在设置点「重新检查伙伴」即可更新；开着的页面也会定期更新。
- **Hermes 用哪个 agent（profile）**：左侧 Hermes 下面那颗按钮，每个项目各自记住
  - 清单是主机上 Hermes 的 profile（`hermes profile list`），每个有自己的记忆、人设（SOUL.md）、skills 和对话纪录，
    在主机上调哪个 profile，AgentRoom 叫到的就是调好的那个。有多个 profile 时可在身分菜单切换，模型名称会独立显示
  - 「主机」=主机上 Hermes 没指定时用的那个 profile（`hermes profile use` 设置的）
  - 说明里写「never user-facing」的 profile（Hermes 内部用的沙盒）不列出
  - 存在 `projects.json` 的 `hermes_profile`，按「新对话」不会重设；没开项目时按钮只能看不能改
  - 换 profile 后，下一则消息会在那个 profile 开新的一段，并把之前的对话交接过去（session 存在各 profile 自己的 state.db，不能跨 profile 接续）
  - 回复上方和你的消息旁会标出是哪个 profile；`/` 的 skill 清单也换成那个 profile 自己的 skills
  - Skills 安装窗口仍只装到默认 profile（`~/.hermes/skills`）
- agent 启动后 2 分钟都没有任何输出，会自动停掉并在对话里说明（`config.json` 的 `first_output_seconds`）

### 在本机聊天室使用自定义 CLI

在这台 Mac 打开「设置 → 自己加的伙伴」。点「加一位」，输入名字与命令。点「检查」可看到找到的路径与执行权限。内置 Agent 的 CLI 可执行文件也只能从这台 Mac 的 App 或本机地址更改。可以直接填入 `python3` 等命令名称，也可以粘贴完整路径。

每个参数各占一格。例如先填 `-u`，再填下方示例脚本的完整路径。用箭头调整顺序，点 × 删除。选择与脚本对应的输出格式，切到「试运行」，输入消息并选择工作目录。临时目录会在测试后清理。工作目录决定 CLI 的起始位置。选择临时目录时，CLI 仍使用当前账号的文件权限。检查命令及目录后点「试运行」，即可查看实时输出、停止或重试。结果独立于聊天记录。

点「保存」后即可在本机聊天室选用。列表支持改名、修改参数、停用或重新启用。已停用的 Agent 须重新启用并保存，才能再次开始聊天或测试。运行中的工作会用启动时的设置完成。确认移除后，原始脚本、历史消息及当时使用的名称都会保留。

[新增表单](images/custom-cli-add.png) · [管理列表](images/custom-cli-management.png) · [试运行界面](images/custom-cli-test.png)

也可以在 `~/Library/Application Support/AgentRoom/config.json` 的 `custom_agents` 查看同一份设置。省略 `enabled` 表示启用，已创建的 ID 固定。请将下列路径换成自己电脑上的实际位置。

```json
{
  "custom_agents": [
    {
      "id": "demo-text",
      "name": "Python 纯文本",
      "command": "python3",
      "args": ["-u", "/absolute/path/examples/custom_agents/demo_text.py"],
      "output": "text",
      "enabled": true
    },
    {
      "id": "demo-events",
      "name": "Python 事件流",
      "command": "python3",
      "args": ["-u", "/absolute/path/examples/custom_agents/demo_events.py"],
      "output": "jsonl"
    }
  ]
}
```

两个示例都会先显示工作目录与第一段，两秒后显示第二段与测试消息。在脚本路径后加上第三个参数 `10`，就有十秒可以尝试停止。

每条消息会在当前项目目录启动选定的 CLI 一次。文本消息原样以 UTF-8 写入 stdin，写完即关闭，有附件时会附上附件说明。每个参数直接传递，含空格的路径也只需一个字符串。输出第一段后请 flush，让聊天室立即显示。

使用英文界面发送聊天消息时，AgentRoom 会设置环境变量 `AGENTROOM_REPLY_LANGUAGE=en`。自定义 CLI 可以读取这个值，请模型默认用英文回复。

- `text` 将 stdout 逐段追加到回答，退出码 0 表示成功。
- `jsonl` 的每行都是一个 JSON 对象。`{"type":"delta","text":"第一段"}` 追加文本，最后发送 `{"type":"done"}` 并以 0 退出。要报告失败，发送 `{"type":"error","message":"原因"}`。诊断写入 stderr，执行失败时可在错误区看到。
- 自定义 CLI 供本机单独对话。聊天室保留已完成或已中止的回复，使用自定义 CLI 时，消息里单独一个 `@` 会作为普通文本处理；写上两位以上才会分派。

### 多个 Hermes

「这台 Mac」项目会在输入框上方列出各个 Hermes。选取名称即可送出消息，各实例分开保存 Hermes session，同一个项目仍共用 AgentRoom 聊天纪录。

点 Hermes 旁的「昵称」即可命名，例如「小紫」。输入 `@小紫 请检查这个项目` 会直接交给它。可请目前的 agent 调用小紫；agent 以第一行 `@小紫`、下一行工作内容发起交接，结果会回到原 agent 检查。昵称跟着实例或远程 profile 保存，留白保存可还原。远程项目只会派给该主机的 Hermes。

- **原生安装**可使用 PATH 上的 `hermes`。装在自订位置时，将 AgentRoom 的 `agents.hermes.bin` 设为 CLI 完整路径。
- **Docker 容器**由设置里的「重新检查伙伴」从目前的 Docker context 读取。官方 `hermes-agent` 映像或标有 `io.agentroom.hermes=true` 的容器会依名称列出。先启动既有容器，并将项目或其上层目录挂入容器供读写。
- **只有资料卷**时，已有的 `hermes-data` 和 `nousresearch/hermes-agent:latest` 本地映像可直接使用。AgentRoom 在每次对话时挂入资料卷和选取的项目，完成后会移除该次容器。

额外的原生安装、profile 或其他名称的资料卷，可在 `~/Library/Application Support/AgentRoom/config.json` 的 `agents.hermes.instances` 加入下列格式的项目，再到设置点「重新检查伙伴」。每个实例使用固定且唯一的 `id`，`name` 是画面显示的名称。请替换范例路径和资料卷名称。

```json
[
  {"id": "writer", "name": "写作", "python": "/path/to/hermes/.venv/bin/python", "profile": "writer"},
  {"id": "dev", "name": "开发", "volume": "hermes-dev", "image": "nousresearch/hermes-agent:latest"}
]
```

原生和 Docker 实例使用安装内建的 TUI gateway 流式输出。Docker 容器用自己的 Hermes 设置连接模型；若模型跑在这台 Mac 的 Ollama，Docker Desktop 内可使用 `http://host.docker.internal:11434/v1`。

## 主机上的项目

- 浏览器只列主机家目录里的文件夹。上方捷径：GitHub（同步到笔记本）、projects、apps、家目录；
  也可以在里面「新文件夹」直接建一个新项目
- 选在 `~/Documents/GitHub` 里 → Resilio 会同步到笔记本，笔记本上也能直接开来改；
  其他地方 → 只在主机上（点标题的路径会说笔记本上没有副本）
- 不能当项目的：家目录本身、`Library`、家目录里放设置和密钥的隐藏文件夹，以及任何包含密钥文件的文件夹
  （例外开放：程序文件夹 `~/.hermes/skills`、`plugins`、`scripts`、`hooks`）
- 四个 agent 都由主机门卫启动，运行权限见「权限」，命令行写死在门卫里，笔记本只能选 agent、文件夹和模型
- 附件存到主机上项目的 `.agentroom/files/`；画面上的图片经门卫读回来（附件缓存一天）
- 预览（右上「预览」）：有笔记本副本就读副本；只在主机上的项目，经门卫的 `view` 即时读主机上的文件
  （网页、图片、代码都能看，文件夹会列清单；隐藏文件不给看，单个文件上限 40 MB）
- 不用等同步：四个 agent 在同一台机器上

**第一次要在主机上登录 Claude 和 Antigravity**（左下角各有一行「主机上：…」，未登录时有「主机登录」按钮）：
按下去 AgentRoom 会跳出登录窗口，并在笔记本的浏览器打开登录网页；登录后把网页显示的**授权码**贴回窗口、按「完成登录」。
不用终端，也不用主机的密码。背后是门卫在主机上开一个背景小程序跑登录（十分钟没贴授权码就自动取消；按 × 会取消；窗口不见了再按一次「主机登录」会接回同一次登录，手上的授权码照样能用）。
主机的密钥圈在 SSH 连接里是锁住的，所以：

- Claude 用 `claude setup-token` 拿一年期的订阅 token，存在主机 `~/.agentroom-remote/claude-token`（只有自己能读），门卫叫 Claude 时带给它
- Antigravity 跑 `agy` 的 Google 登录，`agy` 在 SSH 里会改把登录存成自己的文件
- 登录中的暂存盘在主机 `~/.agentroom-remote/login/`（只有自己能读，完成或取消就删）
- 备用：在主机上运行 `~/.agentroom-remote/login.sh claude` 或 `~/.agentroom-remote/login.sh antigravity`（`remote/host_login.sh`）也可以登录

## Mac 原生功能

- **通知**：agent 做完（或出错、被中止）而你没在看那个项目时，跳系统通知；点通知直接打开那个项目。
  第一次开会问「允许通知」。你正看着那个项目就不跳
- **Dock 数字**：AgentRoom 不在前景时进来的回复数，切回来就清掉
- **菜单列小图示**：四个点；有 agent 在工作时它那颗会亮着闪，其他变淡。点开看每个项目谁在工作、做多久，点一下直接打开；
  也有「登录时自动打开」和「结束」
- **Dock 右键菜单**：同一份项目清单
- 这些都靠 App 每 2 秒问一次服务的 `/api/activity`（只在本机）

## 图片和文件

- 输入框左边的回形针选文件，或直接 ⌘V 粘贴截图、把文件拖进窗口；可以只附文件不打字
- 文件存在项目文件夹的 `.agentroom/files/`（里面有 `.gitignore`，不会进 git）。
  放这里是因为四个 agent 都打得开：Claude、Antigravity、Codex 在笔记本上直接读，Hermes 读主机上同步过去的那一份
- agent 收到的是文件路径，自己打开看：Claude 用 Read（图片、PDF 都行），Antigravity 用它的读文件工具，
  Hermes 用 vision_analyze（主机设置的看图模型）
- iPhone 照片（HEIC）、TIFF、BMP 上传时自动转成 JPG；单个文件上限 40 MB
- 之后换别的 agent 接手，它也知道前面附过哪些文件，需要时会自己去开
- 消息里的图点一下放大；agent 回复里用 `![说明](图片路径)` 指到项目里的图，会直接显示
- 项目不在同步文件夹时，Hermes 看不到附件（会被告知请别人转述）

## Skills

左下角「Skills」打开安装窗口：

- **来源**（贴在输入框按「读取」，或「选文件…」，或把文件拖进窗口）：
  - GitHub：整个 repo（`github.com/owner/repo`，会列出里面所有 skill 让你勾）、子文件夹（`…/tree/main/skills/pdf`）或 SKILL.md 链接
  - 任何 `.zip` / `.skill` / `.tar.gz` 的网址或文件
  - 项目里的文件夹（相对路径，例如 `skills/my-skill`），或笔记本上的完整路径
- 读取后先列出找到的 skill（名称、说明、文件数），有程序文件、SKILL.md 超过 5000 字（Hermes 压缩上下文时会把它略掉）会标黄字提醒；确认后才写入
- **装给谁**（可复选，会记住上次的选择）：

  | | 位置 |
  |---|---|
  | Claude · 笔记本 | `~/.claude/skills/<名稱>/` |
  | Antigravity · 笔记本 | `~/.gemini/config/skills/<名称>/`（agy 的全域 skill） |
  | Hermes · 主机 | 主机 `~/.hermes/skills/<分類>/<名稱>/`（分类默认取 SKILL.md 里的 category，没有就 `agentroom`） |
  | Claude / Antigravity · 主机 | 主机上同样的位置，给主机上的项目用 |

- 「已安装」分页列出每个位置现有的 skill，可以移除
- **不会直接删任何东西**：同名的旧版、被移除的 skill 都移到备份文件夹——笔记本是 `~/Library/Application Support/AgentRoom/skill-backups/`，主机是 `~/.agentroom-remote/skill-backups/`
- AgentRoom 装的 skill 里会多一个 `.agentroom-skill.json`，记录来源网址和安装时间
- 每一轮都是新启动的 CLI，所以装好后下一轮对话就会用到
- **在对话里用**：平常讲需求 agent 会自己挑 skill；要指定就在输入框开头打 `/`，会跳出目前选的 agent 能用的 skill
  （上下键选、Enter／Tab 插入、Esc 关闭，可以接着打字过滤），例如 `/pdf 把附件合併成一份`
  - 清单依 agent 和项目而定：Hermes 列主机的；主机上的项目列主机的 Claude／Antigravity；另外会列项目里的 skill
    （Claude 的 `.claude/skills/`、Antigravity 的 `.agents/skills/`，标「项目」，同名时优先）
  - 送出时 AgentRoom 会把 `/名稱` 换成一段明确的指示（「这一轮请使用这个 skill，先读 <SKILL.md 路径>」）再交给 agent，
    因为消息通常包在交接说明里，不能靠 CLI 自己的斜线指令；对话里照样显示你打的 `/名稱`
  - 不是 skill 的 `/xxx` 原样送出
  - Claude 也会列出 Claude App 从 claude.ai 同步下来的 skill（`~/.claude/skills/synced/…`，标「Claude App」，排在后面；要增删请到 claude.ai，AgentRoom 不动它们）
-主机的部分经门卫（`skills` / `skill-install` / `skill-remove`），共用的检查在 `server/skillpack.py`

## 浏览器预览

- 标题栏右边「预览」（⌘P）在右侧打开预览面板；地址栏可以输入：
  - 项目里的网页：`index.html`、`web/`、`docs/a.html`（下拉会列出项目里的 HTML 文件）
  - 开发服务器：`localhost:5173`、`http://127.0.0.1:3000`（agent 在对话里提过的也会列在下拉）
  - 一般网址：`example.com`
- 内开／外开：面板里直接看；「外开」用默认浏览器打开同一个网址；「⤢」放大到整个窗口；「桌面／手机」切换 390px 手机宽度；左边缘可拖拽调宽
- agent 回复完会自动刷新预览（可关）
- 对话里的 `xxx.html`、localhost 链接点一下就在预览里开；⌘＋点一下改用浏览器开
- 项目文件由服务的另一个端口 `8791`（`AGENTROOM_PREVIEW_PORT`）提供，跟 AgentRoom 画面不同来源，
  被预览的网页拿不到 AgentRoom 的密钥、也调用不到 `/api`；隐藏文件（`.env`、`.git`、`.agentroom`…）一律不给
-主机上的项目：用笔记本上的同步副本；只在主机上的文件夹只能输入网址预览
- 有些网站不允许被内嵌（画面空白），按「外开」

## Hermes 怎么碰到笔记本上的文件

`~/Documents/GitHub` 两台用 Resilio Sync 同步。项目在这里面时，Hermes 直接改主机那一份：

1. 轮到 Hermes：先等笔记本上的变更同步到主机（画面会出现「同步」）
2. Hermes 在主机的同一个文件夹工作
3. 做完：等它的变更同步回笔记本，才换下一个 agent

最多各等 90 秒（`config.json` 的 `sync_wait_seconds`），逾时会在对话里标红提醒。
比对时略过 `.git`、`node_modules`、`.venv` 等大文件夹。

项目不在同步文件夹 → Hermes 按钮显示「只聊天」，它只看对话、不碰文件。
刚创建的新文件夹还没出现在主机上时，会先等它同步过去；等不到就直接说明，不会叫 Hermes。

更新 App 后，AgentRoom 会通过你的 SSH 登录自动更新 Mac mini 的门卫。远程有工作在运行时会等它完成。如果 SSH 需要密码，请在远程文件夹选择器点击「重新配对」并登录一次。

## 笔记本连主机的密钥

- 笔记本：`~/.ssh/agentroom_host`（AgentRoom 专用）
- 主机：`~/.ssh/authorized_keys` 里这把钥匙限定只能从配对时 Mac mini 看到的笔记本 IP 登录，
  而且登录后只能运行 `~/.agentroom-remote/gate.py`：叫四个 agent、列可选模型和登录状态、在主机上登录 Claude / Antigravity、浏览 / 创建项目文件夹、
  访问项目附件、比对文件夹、停止，其他一律拒绝
  （纪录在 `~/.agentroom-remote/gate.log`）
- 收回权限：在主机 `authorized_keys` 移除对应笔记本公钥且指定 `~/.agentroom-remote/gate.py` 的那一行

## 思考强度

Claude 和 Antigravity 默认使用 `high`。本机和 SSH 的 Antigravity 单人对话通过 ACP 的 `thought_level` 设置支持的强度。
要改就在 `config.json` 的 `agents.claude` / `agents.gemini` 加 `"effort": "xhigh"`（low|medium|high|xhigh|max）。
Antigravity 的模型名称若已带强度（如 `gemini-4-hydrogen-high`），就以模型为准。

## 权限

### 发送前确认批准方式

输入框下方会显示本次使用的批准方式。选择 agent、切换 Hermes 实例或在开头用 `@` 点名时，提示会跟随回复者变化。使用自定义 CLI 时，单独一个 `@` 仍作为消息原文处理。分派给好几位时，每一位各用自己的批准方式。

| 提示 | 运行前要确认的事项 |
| --- | --- |
| 聊天室批准 | 只有 CLI 主动询问的操作才会显示批准卡。提示会列出所需协议。如果旧版无法建立批准通道，请更新 CLI 并重新检查。 |
| 无聊天室批准 | 自定义 CLI 的 `text` 和 `jsonl` 只返回输出。请核对 CLI 自身权限。测试可能直接修改项目，选择临时目录时也保留原有的文件权限。 |
| 跳过批准 | 本机旧版 Hermes 流式输出 CLI 会直接执行命令。如需逐笔处理请求，请选择支持 TUI gateway 的 Hermes。 |
| SSH · 远程逐项批准 | 远程 Claude、Codex、Antigravity 和 Hermes 的单人对话和交接。确认主机和账号，CLI 主动询问时在对话中决定。 |
| SSH · 多人只读 | 伙伴可直接开始分析远程项目。 |
| SSH · 逐个批准写入者 | 每位写入者各有一张启动批准卡。核对远程账号、目录和修改范围。 |
| SSH · 无法批准 | 暂停发送。检查连接、远程伙伴的登录及版本，在远程文件夹选择器点击「重新配对」更新门卫，再核对草稿。 |
| SSH 无聊天室批准 | 其他远程通道沿用主机门卫的设置，请先确认项目所在主机与工具权限。 |

撰写单人任务时，如果同一位 agent 的批准方式发生变化，即使切回窗口时提示已更新，第一次发送仍会保留草稿且不启动任务。请确认新提示后再次发送。自动交接会显示接手者本轮的批准方式。

如果草稿开头点名的 Hermes 改名，或昵称已改配给另一个实例，聊天室会保留草稿。即使先开启多人模式，也不会自动改发给按钮选中的其他成员。请修改开头的 `@昵称`，或移除点名后重新选择收件人。

发送失败时，原消息和附件会回到空白输入框。如果已在写下一条消息或切换项目，请回到原项目，发送或移走当前内容和附件，再点「还原未送出的草稿」。待还原的草稿只保留在当前标签页，刷新或关闭标签页就会清除。

### 设置项目权限

在运行 AgentRoom 的 Mac 打开「设置 → 项目权限」。选中要编辑的项目，核对完整路径及各个 agent 的批准方式。选择项目不会切换聊天。如果其他标签页更改你正在查看的项目权限，设置页会同步更新。默认的「人工批准」只会显示 CLI 主动发出的请求。

对于可信的本地项目，可选择「自动放行」，保存并确认风险。命令可能修改或删除项目目录以外的文件。下一条新消息开始生效，当前工作和待批准的卡片保持原样。聊天记录会标明哪些操作由项目设置自动允许。其他标签页更改设置后，确认新提示再发送，草稿和附件会保留。

| 本地通道 | 支持自动放行 | 例外 |
| --- | --- | --- |
| Claude Code | Read、Write、Edit、Bash | MCP、委派及其他工具 |
| Codex | 普通命令、一般文件修改 | 额外权限、指定网络目的地、变更后的差异、需要本人确认的命令 |
| Antigravity | 可识别的命令、写入和编辑 | 其他工具和只支持单次批准的请求 |
| 原生或 Docker Hermes | 支持本轮批准的一般命令 | 只允许单次、受限的操作及 MCP 询问 |

多人改文件、直接写入原项目及解决冲突仍需逐个批准，合并仍由你决定。SSH 项目不适用本机自动放行。自定义 CLI 和旧版 Hermes 可能直接执行命令。

项目设置在归档或重启后仍然有效。切回「人工批准」并保存，可停止后续自动授权。已送达的授权无法撤回，手动选择的「本次全部允许」在这一轮仍然有效。需要时可停止工作。移除并重新添加项目会恢复人工批准。

### 多人改文件和交接批准

在本机或 SSH 项目选择「各做一版」后，每位 agent 都会先获得各自的工作目录。从输入框上方的「在等你决定」列表点击名字，可直接跳到对应卡片。刷新页面后仍可分别处理。

- **独立改文件**。核对任务、工作目录、目标分支和起始版本后，选择「允许本轮修改文件」或「拒绝」。每位 agent 只在自己的 worktree 运行，保留原有工具限制，本轮不逐项询问。完成后仍需审查，合并才会改动原项目。另请一位 agent 处理冲突时会再次询问。
- **直接改原项目**。还没有 Git 提交时，只有指定的写入者需要批准。「允许直接修改文件」会让它直接修改原文件，没有合并步骤。其他人可以继续只读分析。
- **拒绝或停止**。只结束选中的回合。等待期间如果工作目录被替换或起始版本已更改，原批准失效。重新发送后需再次批准。
- **服务中断**。重启后，待批准的请求会失效。尚未启动且没有变更的本机 worktree 和临时分支会自动清理。如有手动修改，工作目录会保留。
- **暂存后又有修改**。如果同一文件在 Git 暂存区和工作目录中有不同变更，审查会暂停。请在该 worktree 核对两个版本，处理差异后再按「重新读取」。
- **自动交接**。批准卡会标明第几次交接、交办者和接手者。每次接手和交回验收都重新判断权限。交给本机旧版 Hermes 时，启动前会询问一次。允许后它可以直接执行命令，拒绝则停止整条交接。

**SSH 多人改文件**请先重新配对，更新两端的批准通道。卡片会分开列出远程项目和实际运行目录。请核对主机、账号和起始版本，解决冲突时另核对来源提交。若选择直接改文件，只有 Claude 或 Codex 可担任写入者。断线后服务不会自动重发，请先检查远程文件和审查状态。

### Claude 单人对话与自动交接

在本机项目选择 Claude，可直接在回复中的「等待操作批准」卡片处理请求。先核对主机、项目、工作目录和命令或路径。展开「查看操作内容」可查看完整命令、写入内容、修改前后的文本或工具参数。

- **允许一次**会同意这一笔。**拒绝**会把拒绝结果发回 Claude。**本次全部允许**会同意同一次运行中后续可批准的请求。Claude 会先应用自己的允许和拒绝规则。
- 刷新页面或从另一个标签页返回项目可以继续批准。在任一标签页处理后，其他标签页也会显示结果。等待期间可点「停止」取消操作和后续交接。
- 临时授权绑定单次运行。新消息、任务结束或停止、Claude 交接后返回、服务重启都要重新批准，即使 Claude 延续同一个会话。
- 本机单人对话及交接支持此功能。实测版本为 Claude Code 2.1.153，需要支持双向 stream JSON 和 stdio 批准回调。若显示协议错误，请检查设置中的本机 CLI 路径与版本。
- **SSH 单人对话**请核对卡片上的主机别名、`user@host`、配对标识、执行账号、项目和工作目录。可展开完整命令与变更。Claude 已允许的操作可能不会询问。远程不应用本机项目的自动放行。Claude 的「本次全部允许」只涵盖同一次运行、同一工作目录下符合条件的 Read、Write、Edit、Bash。MCP、分派及其他工具仍需逐项确认。Claude 分派给 Codex 及交回 Claude 验收时会各自重新批准。
- **等待时**可刷新页面。请求在 15 分钟后到期。停止、撤回、断线或服务重启后，旧卡失效。「已允许」表示决定已送达。只有取得独立工具结果时才会标明成功或失败。如果结果未知，请先检查远程文件再决定是否重新发送。系统不会自动重试该操作。
- 本机 Hermes 的 TUI gateway 根据各实例的设置决定何时询问。支持的批准请求会显示在聊天室。旧版 Hermes 流式输出 CLI 带 `HERMES_YOLO_MODE=1` 启动。
- 本机和 SSH 的 Antigravity 单人对话和交接都通过 ACP 批准。只有 CLI 询问时才显示卡片，已允许的操作可能直接修改文件。
- 上述 Claude、Hermes、Antigravity 的运行权限由各自的 CLI 控制。

### Codex 单人对话与自动交接

本机与 SSH 的 Codex 使用 App Server。已有的 SSH 主机请先点击「重新配对」更新到 v2 门卫。两端会重新确认配对与执行账号。远程无法批准时会暂停发送，保留草稿。在 `workspace-write` 沙盒内可执行的操作会照常进行。Codex 请求批准时，先核对工作目录、命令、原因，或逐个展开新增、修改、删除的文件内容。工具完成后，卡片可显示原生工具报告的结果。

- “允许一次”和“拒绝”只回应当前请求。普通命令或文件修改可选“本次全部允许”，只对本轮随后符合条件的操作有效。
- 额外读写权限或网络权限使用“允许本轮使用此权限”。核对全部路径及读写类型。全局网络请求会明确说明覆盖所有目的地。指定目的地的连接请求会显示主机、协议和可用的端口信息，也可能涵盖该目的地已排队的连接。
- 刷新可找回待批准卡。按“停止”会取消本轮请求。下一条消息、恢复同一 Thread、Agent 交接及服务重启都会重新判断权限。

### Hermes 单人对话与自动交接

SSH 主机请重新配对以更新 v2 门卫，并确认主机上的 Hermes 支持逐项回复的 TUI gateway。若缺少支持，聊天室会保留草稿并暂停发送。使用 `@昵称` 时，请核对 SSH 目标、执行账号、Profile 和工作目录。若在等待时切换默认 Profile 或更改其设置，旧卡会失效。

本地项目选用远程 Hermes 后，本机伙伴可以把任务交给它。已设置同步路径时，批准卡会列出本机目录和远程副本。没有对应路径时，命令在该项目的远程临时目录执行，Hermes 无法看到本机项目文件。两种情况都不沿用本机自动放行。

原生与 Docker 实例使用相同的批准卡。先核对实例名称或昵称、运行环境、项目和工作目录。若容器挂载到不同路径，“工作目录”是容器内的路径，“本机目录”是 Mac 上的原始位置。卡片显示 Hermes 提供的操作和原因，敏感内容可能已由 Hermes 隐藏。

- “允许一次”和“拒绝”只回应选中的操作。两张卡可以分开处理，刷新后仍能找回等待中的请求。
- 只有 gateway 明确提供相应选项时，才显示“本次全部允许”。它只覆盖同一轮后续符合条件的请求。新消息、交接、交回验收或停止都会结束授权。原有的 Hermes 批准规则保持不变。
- 超时或已撤回的请求无法再批准。若版本不支持逐笔识别，或要求输入密码等其他交互，该轮会停止并提示原因。

### Antigravity 单人对话与自动交接

项目所在的电脑需要安装支持 `agy acp --stdio` 的 Antigravity CLI 并登录，实测版本为 1.5.31。每轮开始会切换到 `default` 模式。CLI 根据自己的权限设置决定何时询问。若无法建立 ACP 连接或设置模式，本轮会停止。

- SSH 主机若已配对，请重新配对安装包含 ACP 模块的 v2 门卫。旧门卫缺少 ACP 时，Antigravity 会暂停发送并保留草稿。
- 核对远程主机、项目路径、工具目录和完整命令。写入或编辑文件时，展开“查看操作内容”查看路径、写入内容或修改前后的文本。
- “允许一次”和“拒绝”只处理当前这笔。若 CLI 只提供永久选项，卡片只能拒绝。“本次全部允许”适用于本轮后续可识别的命令、写入和编辑，其他工具仍须逐笔确认。SSH 的工具目录若与项目目录不同，或文件位于项目外，也须另外确认。
- 刷新可找回等待中的卡片。停止后不能再提交决定。下一条消息、点名交接和交回验收都会重新批准，续接原对话也一样。

## 文件

- `server/agentroom.py` 服务（Python 内置模块）、`server/adapters.py` 各 agent 的调用方式、`server/syncstate.py` 同步比对、`server/skillpack.py` skill 的读取／安装（笔记本和主机门卫共用）
- `web/` 画面（App 加载随安装版本打包的文件）
- `mac/` App（`mac/build.sh` 重编并装到 `~/Applications`；编译产物放 `~/Library/Caches/AgentRoom-build`，不进同步文件夹）
- `remote/host_gate.py`主机门卫、`remote/host_login.sh`主机备用登录脚本、`remote/setup_host.sh` 在主机安装这些并授权密钥
-笔记本数据：`~/Library/Application Support/AgentRoom/`（`projects.json`、`rooms/<id>/chat.jsonl`、`config.json`）
-笔记本纪录：`~/Library/Logs/AgentRoom/service.log`

## 安装（笔记本）

DMG 版已内置 Python 和 Git，使用本地项目无需安装 Xcode 命令行工具。此版使用临时签名，尚未经过 Apple 公证。

若要从源码安装，请用 Finder 双击 [安裝 AgentRoom.command](../安裝%20AgentRoom.command)。若系统要求安装命令行工具，按「安装」并等待。安装工具会把服务、网页与配对用的文件一起放入 `~/Applications/AgentRoom.app`，然后开启 App。下次直接打开 App 即可。

使用 Mac mini 时，在笔记本网页完成[首次配对](../README.zh-TW.md#第一次連-mac-mini)。Mac mini 只需开放 SSH，并备妥运行项目所需的 agent。配对需要 macOS 命令行工具提供的 Python，若缺少会提示安装。

第一次打开 App，macOS 会问「AgentRoom 想访问“文稿”文件夹」→ 允许。
没按之前，agent 会停在启动前（2 分钟后自动停掉并提示）。

从源码安装时，构建脚本会尝试使用固定的本机签章（`mac/signing.sh` 创建，放在独立的
`~/Library/Keychains/agentroom-signing.keychain-db`），所以之后重编不会再问。
这把签章只用来签 AgentRoom，不被信任做别的事。

App 关掉省电休眠（App Nap），每 10 秒检查服务，挂掉会在几秒内自动重开。

## 之后：iPhone

服务目前只听笔记本本机，而且 App 要开着。iPhone 版要另外决定服务常驻在哪台、怎么经 Tailscale 连进来。
手机版排版已做好（`web/`）。
