"use strict";
const TOKEN = window.AGENTROOM_TOKEN;
const bridge = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.agentroom;
const NATIVE = !!bridge;
if (NATIVE) {
  document.body.classList.add("native");
  // The page covers the title bar, so its empty parts have to move the window themselves.
  document.addEventListener("mousedown", (e) => {
    if (e.button === 0 && e.target.closest(".win-bar, #top, .brand") && !e.target.closest("button, a, input, select, #ppath"))
      bridge.postMessage({ action: "drag" });
  });
}

const $ = (s) => document.querySelector(s);
const store = {
  get(k, d) { try { const v = localStorage.getItem("ar." + k); return v === null ? d : v; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("ar." + k, v); } catch (e) {} },
};

document.documentElement.classList.toggle("reduce-motion", store.get("reduceMotion") === "1");

let ORDER = ["claude", "hermes", "gemini", "codex"];
let AG = {
  claude: { name: "Claude", color: "#E08262" },
  hermes: { name: "Hermes", color: "#9B82F3" },
  gemini: { name: "Antigravity", color: "#E5A23C" },
  codex: { name: "Codex", color: "#71C9B2" },
};
let allAgents = AG;
let agentOrder = ORDER;
let operations = {};
let blocked = {};  // why each companion missing from `operations` can't take part
let groupRevision = null;
let hostUpdating = false;  // the app is refreshing its helper on the other computer
let customAgentErrors = [];
let localHermes = [];
let unboundHermes = {};
let unavailableHermes = new Set();
function hermesLocalHint(h) {
  const loc = (h && h.local) || {};
  return loc.state === "missing" ? `${LN} 沒有安裝 Hermes` : (loc.hint || `${LN} 上的 Hermes 目前不能用`);
}

function selectAgentStatuses() {
  const native = cur?.host === "local" && !cur.hermes_ssh_target;
  AG = native && allAgents.hermes?.local ? { ...allAgents, hermes: allAgents.hermes.local } : allAgents;
  if (native && allAgents.hermes?.local && allAgents.hermes.local.state !== "ok") {
    AG = { ...AG, hermes: { ...AG.hermes, hint: hermesLocalHint(allAgents.hermes) } };
  }
  if (cur?.hermes_ssh_target && cur.hermes_ssh_target !== HOST_SSH) {
    AG = { ...AG, hermes: { name: "Hermes", color: AG.hermes.color, state: "error", where: cur.hermes_ssh_target,
      hint: "請重新連上原本的電腦，或改用本機 Hermes。", approval: {mode: "ssh_unavailable", target: cur.hermes_ssh_target} } };
  }
  const hermesEnabled = allAgents.hermes?.enabled !== false;
  ORDER = agentOrder.filter(a => allAgents[a]?.enabled !== false);
  if (onHost()) {
    AG = { ...AG };
    for (const a of agentOrder.filter(a => a !== "hermes")) {
      AG[a] = { ...AG[a], state: "checking", hint: "", ...allAgents[a].host };
    }
  }
  if (hermesEnabled && localHermes.length && !onHost()) {
    AG = { ...AG };
    if (native || (!HOST_SSH && !cur?.hermes_ssh_target)) AG.hermes = { ...AG.hermes, name: "Hermes" };
    const keys = [];
    for (const item of localHermes) {
      const key = "hermes:" + item.id;
      AG[key] = { ...item, name: item.nickname || "Hermes · " + item.name, color: FACES[faceOf(key)]?.color || "#8E97A8", where: item.kind, instance: item.id };
      keys.push(key);
    }
    ORDER.splice(ORDER.indexOf("hermes") + 1, 0, ...keys);
  }
  const hermes = AG.hermes;
  const profile = hermes.profiles?.find(p => p.id === hermesProfile) || hermes.profiles?.[0];
  const nickname = profile?.nickname ?? hermes.nickname;
  AG = { ...AG, hermes: { ...hermes, nickname, nickname_key: profile?.nickname_key || hermes.nickname_key,
    approval: profile?.approval || hermes.approval,
    model: profile ? profile.model : hermes.model, name: nickname || hermes.name } };
  hermesFiles = !AG.hermes.approval?.route?.scratch_id;
  const wrongHost = cur?.ssh_target && cur.ssh_target !== HOST_SSH;
  if (!hermesEnabled || unavailableHermes.has(AG.hermes.nickname_key) || wrongHost || (onHost() && !HOST_SSH)) {
    ORDER = ORDER.filter(a => a !== "hermes");
  }
  if ((selected === "hermes" && !ORDER.includes("hermes")) ||
      (selected.startsWith("hermes:") && (!hermesEnabled || unavailableHermes.has("instance:" + selected.slice(7))))) {
    selected = ORDER.find(a => AG[a]?.instance && AG[a].state === "ok") || ORDER.find(a => AG[a]?.state === "ok") || ORDER[0] || "";
    if (selected) store.set("agent", selected);
  }
  if (selected && !AG[selected] && selected.startsWith("hermes:") && hermesEnabled) {
    if (onHost()) selected = ORDER.includes("hermes") ? "hermes" : (ORDER[0] || "");
    else {
      const missing = selected.slice(7);
      AG = { ...AG, [selected]: { instance: missing, name: store.get("hermesName", "Hermes · " + missing),
        color: AG.hermes.color, state: "off", hint: "請重新檢查這個 Hermes 是否可用" } };
      ORDER = [...ORDER, selected];
    }
  }
  if (cur && ORDER.length && !ORDER.includes(selected)) {
    selected = ORDER.find(a => AG[a]?.state === "ok") || ORDER[0];
    store.set("agent", selected);
  } else if (cur && !ORDER.length) {
    selected = "";
  }
  if (["analysis", "worktree"].includes(paired)) participants = participants.filter(a => eligible(paired).includes(a));
}
/* Every agent wears its character's colour. */
function wearFaces(faces) {
  faceMap = faces || {};
  for (const [a, s] of Object.entries(allAgents)) {
    const face = FACES[faceOf(a)];
    if (face) s.color = face.color;
    if (s.local) s.local.color = s.color;
  }
}
let projects = [];
let chatPolicy = null;
const policyChanged = "「要不要先問你」剛剛改過，看一下旁邊的提示再送出。";
let cur = null;        // current project
let msgs = [];
let runs = [];         // each live reply has a stable run_id
let anyPast = false;  // whether this folder has conversations that were put away
let paired = false;  // false, "analysis", "team", or "worktree"
let repoHint = "";
let directWriter = "";
let participants = [];
const eligible = operation => operations[operation] || [];
const whyNot = a => (paired && blocked[paired === "analysis" ? "analysis" : "worktree"]?.[a]) || "";
const participantType = a => a.startsWith("hermes:") ? "hermes" : a;
const hasGroup = mode => new Set(eligible(mode).map(participantType)).size >= 2;
function initialParticipants(mode) {
  const available = eligible(mode);
  const previous = participants.filter(a => available.includes(a));
  if (previous.length >= 2) return previous;
  const preferred = [selected, ...(mode === "worktree" ? eligible("direct") : []), ...available].filter(a => available.includes(a));
  return preferred.filter((a, i) => preferred.findIndex(other => participantType(a) === participantType(other)) === i).slice(0, 2);
}
function validGroup(mode, agents, writer) {
  if (agents.length < 2 || new Set(agents.map(participantType)).size !== agents.length) return false;
  if (mode === "direct" && !agents.includes(writer)) return false;
  return agents.every(a => eligible(mode === "direct" && a !== writer ? "analysis" : mode).includes(a));
}
let es = null;
let hermesFiles = true;  // false: Hermes runs on the host and this folder isn't synced there
let hermesProfile = "";  // the Hermes profile (agent with its own memories) this project uses; "" = the host's default
let HN = "另一台電腦", LN = "這台 Mac";  // what the user calls the host and the laptop (renamable)
const at = (name) => `在${name}上`.replace(/^在(?=[!-~])/, "在 ").replace(/(?<=[!-~])上$/, " 上");  // 在另一台電腦上, 在 Mac mini 上
let HOST_SSH = "";           // ssh target of the host ("" = no host connection set up)
const onHost = () => !!(cur && cur.host === "host");
const hostOffline = (p) => p?.host === "host" && (!HOST_SSH || (p.ssh_target && p.ssh_target !== HOST_SSH));
const stateOf = a => AG[a]?.state;
const tilde = (p) => String(p || "").replace(/^\/Users\/[^/]+/, "~");
let selected = store.get("agent", "claude");
let pending = [];      // files attached to the message being written
const MAX_FILE = 40 * 1024 * 1024;

async function api(path, opts = {}, pid = cur?.id) {
  const url = new URL("/api" + path, location.origin);
  if (pid && /^\/(agents\b|settings\b|host\/setup\/disconnect$)/.test(path)) url.searchParams.set("pid", pid);
  const r = await fetch(url, {
    method: opts.method || "GET",
    signal: opts.signal,
    headers: { "X-AgentRoom-Token": TOKEN, "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let j = {};
  try { j = await r.json(); } catch (e) {}
  if (!r.ok) throw Object.assign(new Error(j.error || r.statusText), {status: r.status, recheck: j.recheck});
  return j;
}

function toast(t, ms = 3500) {
  const el = $("#toast");
  el.textContent = t; el.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (el.hidden = true), ms);
  (document.querySelector("dialog[open]") || document.body).append(el);  // above an open dialog
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const unesc = (s) => String(s).replace(/&(amp|lt|gt|quot|#39);/g, (m, k) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" }[k]));

/* images inside the project folder are shown through the service (only those; see attachments.resolve) */
const IMG_RE = /\.(png|jpe?g|gif|webp)$/i;
function fileURL(path, pid) {
  return `/api/projects/${pid || (cur && cur.id)}/file?p=${encodeURIComponent(path)}&t=${encodeURIComponent(TOKEN)}`;
}
function localImg(src) {
  if (!cur || /^[a-z]+:\/\//i.test(src.replace(/^file:\/\//, ""))) return null;
  let p = src.replace(/^file:\/\//, "").split("#")[0];
  try { p = decodeURIComponent(p); } catch (e) {}
  return IMG_RE.test(p) ? fileURL(p) : null;
}
const kb = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB");
const extOf = (name) => ((/\.([a-z0-9]{1,5})$/i.exec(name || "") || [])[1] || "檔").toUpperCase();

/* ------------------------------------------------------------ tiny markdown */
function inl(s) {
  return s.split(/(`[^`\n]+`)/).map((seg, i) => {
    if (i % 2) {
      const c = seg.slice(1, -1);  // `page.html` → click to preview it
      return /^[^\s<>"']+\.html?$/i.test(c) ? `<code class="pvlink" title="在預覽裡打開">${esc(c)}</code>` : "<code>" + esc(c) + "</code>";
    }
    let h = esc(seg);
    h = h.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    h = h.replace(/!\[([^\]\n]*)\]\(([^)\s]+)\)/g, (all, alt, src) => {
      const u = localImg(unesc(src));
      return u ? `<img class="mdimg zoom" src="${esc(u)}" alt="${alt}" loading="lazy">` : all;
    });
    h = h.replace(/\[([^\]\n]+)\]\(file:\/\/([^)\s#]+)(#[^)\s]*)?\)/g, '<a href="#" class="file" data-path="$2">$1</a>');
    h = h.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    h = h.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
    return h;
  }).join("");
}
function md(src) {
  const L = String(src || "").replace(/\r/g, "").split("\n");
  const out = [];
  let i = 0;
  const isList = (l) => /^\s*([-*+]|\d+[.)])\s+/.test(l);
  const isBlock = (l) => /^```/.test(l) || /^#{1,6}\s/.test(l) || isList(l) || /^\s*>/.test(l) || /^\s*(-{3,}|\*{3,})\s*$/.test(l);
  while (i < L.length) {
    const l = L[i];
    if (/^```/.test(l)) {
      const buf = []; i++;
      while (i < L.length && !/^```/.test(L[i])) buf.push(L[i++]);
      i++; out.push("<pre><code>" + esc(buf.join("\n")) + "</code></pre>"); continue;
    }
    if (/^#{1,6}\s/.test(l)) {
      const n = Math.min(l.match(/^#+/)[0].length + 2, 6);
      out.push(`<h${n}>${inl(l.replace(/^#+\s*/, ""))}</h${n}>`); i++; continue;
    }
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < L.length && /^\s*\|?\s*:?-{2,}/.test(L[i + 1])) {
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      let h = "<table><thead><tr>" + cells(l).map((c) => "<th>" + inl(c) + "</th>").join("") + "</tr></thead><tbody>";
      i += 2;
      while (i < L.length && /^\s*\|.*\|\s*$/.test(L[i])) {
        h += "<tr>" + cells(L[i]).map((c) => "<td>" + inl(c) + "</td>").join("") + "</tr>"; i++;
      }
      out.push(h + "</tbody></table>"); continue;
    }
    if (isList(l)) {
      const ordered = /^\s*\d/.test(l);
      let h = ordered ? "<ol>" : "<ul>";
      while (i < L.length && (isList(L[i]) || (/^\s{2,}\S/.test(L[i]) && !isBlock(L[i])))) {
        if (isList(L[i])) h += "<li>" + inl(L[i].replace(/^\s*([-*+]|\d+[.)])\s+/, "")) + "</li>";
        else h = h.replace(/<\/li>$/, "<br>" + inl(L[i].trim()) + "</li>");
        i++;
      }
      out.push(h + (ordered ? "</ol>" : "</ul>")); continue;
    }
    if (/^\s*>/.test(l)) {
      const buf = [];
      while (i < L.length && /^\s*>/.test(L[i])) buf.push(L[i++].replace(/^\s*>\s?/, ""));
      out.push("<blockquote>" + buf.map(inl).join("<br>") + "</blockquote>"); continue;
    }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(l)) { out.push("<hr>"); i++; continue; }
    if (!l.trim()) { i++; continue; }
    const buf = [];
    while (i < L.length && L[i].trim() && !isBlock(L[i])) buf.push(L[i++]);
    out.push("<p>" + buf.map(inl).join("<br>") + "</p>");
  }
  return out.join("");
}

/* ------------------------------------------------------------ rendering */
const color = (a) => (AG[a] || {}).color || FACES[faceOf(a)]?.color || "#8E97A8";
const aname = (a) => (AG[a] || {}).name || a;
// Older messages carry the longer name. A Hermes without a nickname goes by its own identity, never by the one picked now.
const speaker = (m) => m.instance_name?.replace(/ · 原生$/, "") || (m.agent === "hermes" ? "Hermes" + (m.profile ? " · " + profileName(m.profile) : "") : aname(m.agent));
const alias = (m) => (m.profile && m.instance_name ? profileName(m.profile) : "");
// Everyone works where the folder is. Only someone who works on another computer carries that computer's name.
const awayTag = (target) => (target && !onHost() ? `<em class="away" title="${esc(at(hostLabel(target)))}">${esc(hostLabel(target))}</em>` : "");
const awayOf = (a) => awayTag(AG[a]?.approval?.target);
// a local Hermes instance is its own participant, with its own character
const speakerId = (m) => (m.instance && faceOf("hermes:" + m.instance) ? "hermes:" + m.instance : m.agent);
const anyName = (a, name) => (AG[a]?.custom || AG[a]?.nickname || AG[a]?.instance ? `<span class="no-i18n">${esc(name)}</span>` : esc(name));
/* a time to come, in as few words as it takes */
function soon(ts) {
  const days = Math.round((new Date(ts).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5), at = new Date(ts);
  return (days <= 0 ? "" : days === 1 ? "明天 " : `${at.getMonth() + 1}/${at.getDate()} `) + hhmm(ts);
}
const hhmm = (ts) => new Date(ts).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
const dur = (ms) => (ms < 60000 ? Math.round(ms / 1000) + " 秒" : Math.floor(ms / 60000) + " 分 " + Math.round((ms % 60000) / 1000) + " 秒");

const toolKinds = [
  [/^(read|view|open|glob|grep|ls|list|search|find|cat|notebookread)/i, "看", (n) => `看了 ${n} 次檔案`],
  [/(edit|write|patch|create|delete|file_change|update_file)/i, "改", (n) => `改了 ${n} 次檔案`],
  [/(bash|shell|exec|command|terminal|run)/i, "跑", (n) => `跑了 ${n} 個指令`],
  [/(web|fetch|browser|url)/i, "查", (n) => `查了 ${n} 次網頁`],
  [/^reconnect$/, "重新連線", (n) => `自動重新連線 ${n} 次`],
];
const toolKind = (t) => toolKinds.find(([re]) => re.test(t.name));
const shortPath = (d) => (cur && d ? d.split(cur.path + "/").join("./").split(cur.path).join(".") : d || "");
const toolVerb = (t, tag = "b") => `<${tag} title="${esc(t.name)}">${toolKind(t)?.[1] || esc(t.name)}</${tag}>`;
/* How many steps of each kind, in one line. */
function toolCounts(tools) {
  const counts = toolKinds.map((k) => [k, tools.filter((t) => toolKind(t) === k).length]).filter(([, n]) => n);
  const other = tools.length - counts.reduce((sum, [, n]) => sum + n, 0);
  const blocked = tools.filter((t) => t.error).length;
  return [...counts.map(([k, n]) => k[2](n)), other ? `用了 ${other} 次其他工具` : "", blocked ? `${blocked} 次沒有成功` : ""].filter(Boolean).join("，");
}
/* Every step: the count, then a row each. Antigravity's steps, and Codex's from the other computer, don't say what they
   worked on: a list would only repeat 跑 and 看, so the count says it all. */
function stepsHTML(tools) {
  if (!tools.length) return "";
  const rows = !tools.some((t) => t.detail) ? "" : tools.map((t) =>
    `<div class="tool${t.error ? " err" : ""}">${toolVerb(t)}<span>${esc(shortPath(t.detail))}</span></div>`).join("");
  return `<div class="tools"><div class="tools-sum">${toolCounts(tools)}</div>${rows}</div>`;
}

/* What it said on the way folds into one line: its newest note, with everything one tap away. */
const plainLine = (t) => t.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
  .replace(/^\s*(#{1,6}|[-*+>]|\d+[.)])\s+/, "").replace(/[*_`~]+/g, "").trim();
function thoughtLine(text) {
  const lines = text.split("\n").map(plainLine).filter(Boolean);
  return lines[lines.length - 1] || "";
}
/* Everything it did on the way — its notes, its steps and the answers you gave — is one line showing only the newest.
   The rest opens by hand. latest says what came last while it works: "step", "answer" or "note". */
function processLine(said, tools, answers, latest) {
  const step = tools[tools.length - 1], note = said.trim() ? thoughtLine(said) : "";
  const now = latest === "step" && step?.detail ? `<span class="now">${toolVerb(step, "i")}<em class="no-i18n">${esc(shortPath(step.detail))}</em></span>`
    : latest === "answer" && answers.length ? `<span>${stackLabel(answers)}</span>`
    : note && latest !== "step" ? `<span class="no-i18n">${esc(note)}</span>`
    : `<span>${tools.length ? toolCounts(tools) : stackLabel(answers)}</span>`;
  return `<b>思考</b>${now}`;
}
// Its words stay as it wrote them (.body is never translated); the steps and answers are the app's own words.
const processInside = (said, tools, answers) => (said.trim() ? `<div class="body">${md(said)}</div>` : "") +
  (tools.length || answers.length ? `<div class="more">${stepsHTML(tools)}${answersHTML(answers)}</div>` : "");
const processHTML = (said, tools = [], answers = [], latest = "") => !said.trim() && !tools.length && !answers.length ? "" :
  `<details class="thought"><summary>${processLine(said, tools, answers, latest)}</summary>${processInside(said, tools, answers)}</details>`;
/* Where the first n characters of text end. The server counts an emoji as one character; here it takes two. */
function charsEnd(text, n) {
  let end = 0;
  for (const ch of text) {
    if (n-- <= 0) break;
    end += ch.length;
  }
  return end;
}

function prettyModel(id) {
  if (!id) return "";
  const m = /^claude-([a-z]+)-(\d+)-(\d+)/.exec(id);  // claude-opus-5-5 → Opus 5.5
  if (m) return m[1][0].toUpperCase() + m[1].slice(1) + " " + m[2] + "." + m[3];
  return id;
}

function filesHTML(files) {
  if (!files || !files.length) return "";
  return `<div class="atts">` + files.map((f) => f.kind === "image"
    ? `<img class="att-img zoom" src="${esc(fileURL(f.path))}" alt="${esc(f.name)}" title="${esc(f.name)}" loading="lazy">`
    : `<button class="att-file" data-path="${esc(f.path)}" title="在 Finder 顯示"><b>${esc(extOf(f.name))}</b><span>${esc(f.name)}</span><small>${kb(f.size || 0)}</small></button>`
  ).join("") + `</div>`;
}

const handoffPhase = {nickname_call: "已點名交接", nickname_work: "接手工作", nickname_review: "檢查交接結果", delegate: "已委派給 Codex", execute: "執行 Claude 的委派", review: "驗收 Codex 的結果", assigned: "分派的工作"};

const approvalOps = {hermes: "Hermes 操作", bash: "執行指令", write: "寫入檔案", edit: "修改檔案", read: "讀取檔案", file_change: "修改檔案", permissions: "更多權限", network: "連上網路", mcp: "使用外部工具", tool: "使用工具"};
const approvalChoices = {allow_once: "允許一次", allow_run: "這次都允許", allow_permissions: "這次先給它", deny: "拒絕"};
const approvalAsks = {hermes: "想執行一個操作", bash: "想執行一個指令", write: "想寫入檔案", edit: "想修改檔案", read: "想讀取檔案", file_change: "想修改檔案",
  permissions: "想多要一些權限", network: "想連上網路", mcp: "想使用外部工具", tool: "想使用一個工具",
  worktree: "想開始改自己的那一版", direct: "想直接修改這個資料夾", legacy_handoff: "想接手，而且會直接執行指令"};
const fileAsks = {write: "想寫入", edit: "想改", read: "想讀取", add: "想新增", update: "想改", delete: "想刪掉"};
// What cannot be taken back, the worst first. No setting answers these for the person.
const DANGERS = {
  disk: "會清掉整個磁碟，救不回來。", wipe: "會刪掉整個資料夾，救不回來。", outside: "會刪掉這個資料夾以外的東西。",
  data: "會刪掉資料庫裡的資料。", online: "會刪掉網路上的東西。", overwrite: "會蓋掉網路上的版本，別人改的可能會不見。",
  discard: "會丟掉還沒存好的修改。", secret: "會把密碼或金鑰傳出去。", download: "會下載網路上的程式，馬上執行。",
  publish: "會公開給所有人看，很難收回。", rules: "會讓夥伴以後少問你，或不問你。", startup: "會改到電腦以後自動執行的東西。",
  keys: "會看到你存在電腦裡的密碼或金鑰。", admin: "會用管理員的權限執行。", power: "會讓電腦關機或重新開機。",
  hidden: "裡面藏了看不見的字。", unclear: "看不出它會做什麼。"
};
const DANGER_SVG = `<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 3.2 17.6 16.5H2.4zM10 8.2v3.8M10 14.2v.1"/></svg>`;
function dangerHTML(kinds) {
  const known = (kinds || []).filter((k) => Object.hasOwn(DANGERS, k)).slice(0, 3);
  return known.length ? `<div class="approval-danger">${DANGER_SVG}<p>${known.map((k) => `<span>${DANGERS[k]}</span>`).join(" ")}${explain("這種事不管怎麼設定，都會先問你。")}</p></div>` : "";
}
/* a character that hides or reorders the others is shown as its number */
const HIDDEN_TEXT = /[\0-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff\u{e0000}-\u{e007f}]/gu;
const plainly = (text) => esc(text).replace(HIDDEN_TEXT, (c) => `<mark>U+${c.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}</mark>`);
const mayChangeFiles = ["hermes", "bash", "mcp", "tool"];
const launchScopes = {
  worktree: {title: "各做一版", allow: "可以，開始改", hint: "它會改自己的那一份，不會動到你的檔案。", more: "這次不會再一件一件問你。做完後，由你決定要不要用。"},
  direct: {title: "直接改你的檔案", allow: "可以，開始改", hint: "它會直接改你的檔案，這次不會再一件一件問你。", more: "其他夥伴只能看，不能改。"},
  legacy_handoff: {title: "讓 Hermes 接手", allow: "可以，讓它接手", hint: "這個版本的 Hermes 會直接改檔案或執行指令，不會再問你。", more: "拒絕的話，這次接力會停在這裡。"}
};

/* a path the way people know it: inside the folder, only the part after the folder */
function pathIn(path, ...folders) {
  const root = folders.filter(Boolean).map((f) => f.replace(/\/*$/, "/")).find((f) => path.startsWith(f));
  return root ? path.slice(root.length) : tilde(path);
}
/* text to look at before deciding. Long text starts short and says that there is more */
function shown(html, text, cls = "") {
  const lines = text.split("\n").length;
  const pre = `<pre class="${cls}">${html}</pre>`;
  return lines > 8 || text.length > 420 || html.includes('<span class="far">')
    ? `<div class="clip">${pre}<button type="button" data-unclip data-lines="${lines}">${unclipText(lines)}</button></div>` : pre;
}
const unclipText = (lines) => "看全部" + (lines > 1 ? `（${lines} 行）` : "");
/* what it says now and what it will say. The changed part is marked, and far away text waits behind 看全部 */
function beforeAfter(old, next) {
  let a = 0, z = 0;
  while (a < old.length && a < next.length && old[a] === next[a]) a++;
  if (/[\uD800-\uDBFF]/.test(old[a - 1] || "")) a--;  // never cut an emoji in half
  while (z < old.length - a && z < next.length - a && old[old.length - 1 - z] === next[next.length - 1 - z]) z++;
  if (/[\uDC00-\uDFFF]/.test(old[old.length - z] || "")) z--;
  const far = (t) => t && `<span class="far">${esc(t)}</span><i class="cut">⋯\n</i>`;
  const side = (label, t, cls) => {
    if (!t) return "";
    const head = t.slice(0, a).split("\n"), tail = t.slice(t.length - z).split("\n");
    const above = head.splice(0, head.length - 3).map((l) => l + "\n").join(""), below = tail.splice(3).map((l) => "\n" + l).join("");
    const middle = esc(t.slice(a, t.length - z));
    const html = far(above) + esc(head.join("\n")) + (middle && old ? `<mark>${middle}</mark>` : middle) +
      esc(tail.join("\n")) + (below && `<span class="far">${esc(below)}</span><i class="cut">\n⋯</i>`);
    return `<div class="was-now ${cls}"><small>${label}</small>${shown(html, t)}</div>`;
  };
  return side(next ? "原本" : "會刪掉", old, "was") + side(old ? "改成" : "內容", next, "now");
}
const diffHTML = (lines) => lines.map((line) => `<span class="${line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : ""}">${esc(line)}</span>`).join("\n");

// A new card lands where the last one was. Its buttons wait a moment, so a second click can't answer something nobody has read.
const HOLD = 1000;
const heldUntil = new Map();
function holdCard(id) {
  heldUntil.set(id, Date.now() + HOLD);
  setTimeout(() => {
    if (Date.now() < heldUntil.get(id) || sending.has(id)) return;
    document.querySelectorAll(`.approval[data-approval="${CSS.escape(id)}"] [data-decision]`).forEach((b) => (b.disabled = false));
  }, HOLD + 20);
}
const sending = new Set();  // cards whose answer is on its way
/* the other cards move up when one is answered */
function holdOthers() {
  document.querySelectorAll(".approval").forEach((card) => {
    holdCard(card.dataset.approval);
    card.querySelectorAll("[data-decision]").forEach((b) => (b.disabled = true));
  });
}

function approvalLog(a, op, launch) {
  const labels = {responding: "正在告訴它你的決定…", denied: "✕ 已拒絕", cancelled: "－ 已取消", expired: "－ 已經過期，不用再按", unknown: "不確定它有沒有收到你的決定"};
  const automatic = a.status === "allowed" && a.decision_source === "project_policy";
  const result = automatic ? "✓ 照你的設定，沒有先問" : a.status === "allowed" ? (a.decision === "allow_run" && !launch ? "✓ 你同意了，這次都允許" : "✓ 你同意了") : labels[a.status];
  const file = ["read", "write", "edit", "file_change"].includes(a.operation_type);
  const what = file ? pathIn(a.target || "", a.cwd, a.project_root) : a.operation_type === "network" ? a.target?.split(" · ")[1] : "";
  const target = what && `<code>${esc(what)}</code>`;
  const outcome = {completed: "做完了", failed: "沒做成", declined: "沒有執行"}[a.tool_outcome];
  const place = a.remote_target && !onHost() ? onPlace(a.remote_target) : "";
  return `<div class="approval-log" data-approval="${esc(a.approval_id)}" data-status="${esc(a.status)}">` +
    [`<span>${result}</span>`, `<span>${op}</span>${target && " " + target}`, place, outcome && `<span>${outcome}</span>`].filter(Boolean).join(" · ") + `</div>`;
}

/* Answers given go into the line of what it did on the way. Cards still waiting, an answer on its way
   and one that may not have arrived stay out where they can be seen. */
const settled = (a) => !["pending", "responding", "unknown"].includes(a.status);
function stackLabel(done) {
  const count = (test) => done.filter(test).length, policy = (a) => a.decision_source === "project_policy";
  return [
    [count((a) => a.status === "allowed" && !policy(a)), (n) => `你同意了 ${n} 件`],
    [count((a) => a.status === "allowed" && policy(a)), (n) => `照你的設定同意了 ${n} 件`],
    [count((a) => a.status === "denied"), (n) => `拒絕了 ${n} 件`],
    [count((a) => a.status === "cancelled"), (n) => `${n} 件已取消`],
    [count((a) => a.status === "expired"), (n) => `${n} 件已過期`],
  ].filter(([n]) => n).map(([n, say]) => say(n)).join("，");
}
/* The answers you gave, a line each. Lines in a row that would read the same are one line with a count:
   one "allow this run" covering four commands reads "×4" instead of four lines alike. */
function answersHTML(answers) {
  const lines = [];
  for (const a of answers) {
    const html = approvalHTML(a), look = html.replace(/ data-approval="[^"]*"/, ""), last = lines[lines.length - 1];
    if (last?.look === look) last.n++;
    else lines.push({html, look, n: 1});
  }
  return lines.map(({html, n}) => n < 2 ? html : html.replace(/<\/div>$/, ` <span class="times">×${n}</span></div>`)).join("");
}
const waitingHTML = (list, run) => list.filter((a) => !settled(a)).map((a) => approvalHTML(a, run)).join("");
/* Draw the cards again. A card someone may be reading stays as it is; only the one that changed is new. */
function fillApprovals(list, run, changed) {
  const keep = new Map([...list.querySelectorAll(".approval")].filter((c) => c.dataset.approval !== changed).map((c) => [c.dataset.approval, c]));
  const focused = list.contains(document.activeElement) ? document.activeElement : null;
  list.innerHTML = waitingHTML(run.approvals, run);
  for (const card of list.querySelectorAll(".approval")) if (keep.has(card.dataset.approval)) card.replaceWith(keep.get(card.dataset.approval));
  if (focused?.isConnected) focused.focus({preventScroll: true});
}

function approvalHTML(a, run) {
  const launch = launchScopes[a.operation_type];
  const op = launch?.title || approvalOps[a.operation_type] || approvalOps.tool;
  if (a.status !== "pending") {
    heldUntil.delete(a.approval_id);
    return approvalLog(a, op, launch);
  }
  if (!heldUntil.has(a.approval_id)) holdCard(a.approval_id);
  const held = Date.now() < heldUntil.get(a.approval_id) || sending.has(a.approval_id) ? " disabled" : "";
  const input = a.tool_input || {}, rest = {...input};
  const take = (key) => { const v = rest[key]; delete rest[key]; return v; };
  const hermes = a.agent === "hermes", codex = a.agent === "codex";
  const who = hermes ? [a.instance_name, a.instance_name?.endsWith(" · " + a.instance_kind) ? "" : a.instance_kind,
    a.agent_instance === "hermes" ? "" : a.agent_instance, a.profile && "Profile " + a.profile].filter(Boolean).join(" · ") : aname(a.agent);
  const cwd = take("cwd") || a.cwd, home = [a.cwd, cwd, a.project_root];
  const rows = [];  // everything only some people need, under one fold
  const row = (label, value) => value && rows.push(`<div class="approval-cwd"><span>${label}</span><code>${esc(value)}</code></div>`);

  // What it wants to do, naming the file when there is one.
  let ask = approvalAsks[a.operation_type] || approvalAsks.tool, body = "", notes = [];
  const name = (verb, what) => { ask = `${verb} <span class="no-i18n">${esc(what)}</span>`; };
  const words = [codex && take("reason"), typeof input.description === "string" && take("description"), a.description]
    .find((w) => w && ![a.tool_name, input.command, input.file_path, String(input.file_path).split("/").pop(), pathIn(input.file_path || "", ...home)].includes(w));
  const labels = {read: "讀取", write: "寫入", deny: "不能碰"};
  if (launch) {
    const task = take("task");
    if (a.handoff_from && task) body = shown(esc(task), task, "approval-preview");
    else if (task) rest.task = task;
    if (take("source_commit")) notes.push("這次要把撞到的地方整理好。");
    row("從哪裡開始", input.base && `${take("target")} · ${take("base").slice(0, 10)}`);
    row("要整理的那一版", input.source_commit?.slice(0, 10));
  } else if (["bash", "hermes", "network"].includes(a.operation_type)) {
    const command = take("command");
    if (command) body = shown(plainly(command), command, "approval-preview");
  } else if (["edit", "write", "read"].includes(a.operation_type)) {
    const path = take("file_path");
    if (path) { name(fileAsks[a.operation_type], pathIn(path, ...home)); row("檔案", path); }
    if (a.operation_type === "edit") {
      const edits = a.agent === "gemini" && take("edits");
      body = edits ? edits.map((e) => `<div>${beforeAfter(e.old_string, e.new_string)}</div>`).join("")
        : beforeAfter(take("old_string") || "", take("new_string") || "");
      if (take("replace_all")) notes.push("每個一樣的地方都會改。");
    } else if (a.operation_type === "write") body = beforeAfter("", take("content") || "") || "<p>會是一個空的檔案。</p>";
  } else if (a.operation_type === "file_change") {
    const changes = take("changes") || [];
    if (changes.length > 1) ask = `想改 ${changes.length} 個檔案`;
    else if (changes[0]) name(fileAsks[changes[0].kind.type] || "想改", pathIn(changes[0].path, ...home));
    body = changes.map((c, i) => {
      const edit = c.kind.type === "update";
      const diff = shown(edit ? diffHTML(changedLines(c.diff)) : esc(c.diff), c.diff, edit ? "diff" : "");
      const moved = c.kind.move_path ? `<p><span>會改名成</span> <code>${esc(pathIn(c.kind.move_path, ...home))}</code></p>` : "";
      row("檔案", c.path);
      return changes.length === 1 ? moved + diff
        : `<details${i ? "" : " open"}><summary><span>${{add: "新增", delete: "刪掉"}[c.kind.type] || "修改"}</span> <code>${esc(pathIn(c.path, ...home))}</code></summary>${moved}${diff}</details>`;
    }).join("");
  } else if (a.operation_type !== "permissions") {
    // A tool this app doesn't know. Show everything it was given.
    const args = a.agent === "gemini" ? take("arguments") : rest;
    const list = Object.entries(args && typeof args === "object" ? args : {arguments: args}).filter(([, v]) => v != null);
    const text = [a.tool_name, ...list.map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`)].join("\n");
    body = shown(esc(text), text, "approval-preview");
    if (args === rest) for (const [k] of list) delete rest[k];
  }
  const dest = codex && input.networkApprovalContext;
  if (dest) { name("想連到", dest.host); row("要連的位置", `${dest.protocol} · ${dest.host}${dest.port ? " · " + dest.port : ""}`); }

  // Access it doesn't have yet.
  const extra = codex && (take("permissions") || take("additionalPermissions"));
  if (extra) {
    const lines = new Set(extra.network?.enabled ? ["<p>可以連到任何網站</p>"] : []);
    const fs = extra.fileSystem || {};
    const roots = {root: "整台電腦的檔案", minimal: "系統需要的檔案", project_roots: "這個資料夾", tmpdir: "系統的暫存資料夾", slash_tmp: "/tmp"};
    for (const key of ["read", "write"]) for (const path of fs[key] || []) lines.add(`<div>${labels[key]} <code>${esc(path)}</code></div>`);
    for (const {access, path} of fs.entries || []) {
      const special = path.value || {}, target = path.path || path.pattern, suffix = special.subpath ? "/" + special.subpath : "";
      lines.add(`<div>${labels[access]} ` + (!target && Object.hasOwn(roots, special.kind)
        ? `<code class="ui-label">${roots[special.kind]}<span class="no-i18n">${esc(suffix)}</span></code>`
        : `<code>${esc(target || JSON.stringify(special) + suffix)}</code>`) + "</div>");
    }
    body += `<div class="approval-access">${[...lines].join("")}</div>`;
  }
  if (a.scope === "session") notes.push("它想一直保有這個權限，這裡只能拒絕。");

  // Where, when that is not simply this folder on this Mac.
  const away = a.remote_target ? hostLabel(a.remote_target) : "";
  const place = away ? `<p class="approval-place">${onPlace(a.remote_target)}</p>` : "";
  const inside = !hermes && !launch && mayChangeFiles.includes(a.operation_type) && cwd !== a.cwd && cwd !== a.project_root
    ? `<p class="approval-place">在這裡執行：<code>${esc(pathIn(cwd, a.cwd, a.project_root))}</code></p>` : "";
  const risk = launch ? (away ? {worktree: "它會改那台電腦上自己的那一份，不會動到你的檔案。", direct: "它會直接改那台電腦上的檔案，這次不會再一件一件問你。"}[a.operation_type] || launch.hint : launch.hint)
    : a.scratch ? "這個資料夾沒有同步到那台電腦，所以會在那邊的暫存資料夾執行，可能改到那台電腦的檔案。"
    : !mayChangeFiles.includes(a.operation_type) ? "" : away ? "會在那台電腦上執行，可能新增或修改檔案。" : "會在這台電腦上執行，可能新增或修改檔案。";
  const danger = dangerHTML(a.danger);
  const more = launch ? launch.more : a.supported_decisions.includes("allow_run") ? "「這次都允許」只到這次做完為止，下一則訊息會重新問你。" : "";

  if (hermes) row("是哪一位", who);
  row("資料夾", cwd);
  if (!a.remote_target && a.cwd !== cwd) row("這台電腦上的資料夾", a.cwd);
  if (a.remote_target) {
    if (a.project_root !== cwd) row("那台電腦上的資料夾", a.project_root);
    row("這台電腦上的資料夾", a.local_project);
    row("電腦", a.remote_target);
    row("帳號", a.remote_account);
    row("連線編號", a.remote_binding);
  }
  const names = {attachments: "附件", task: "交代的內容", networkApprovalContext: "要連的位置", grantRoot: "想一直使用的位置", content: "內容", permissions: "權限", additionalPermissions: "權限"};
  const raw = Object.entries(rest).filter(([k, v]) => v != null && !["kind", "base", "target"].includes(k)).map(([k, v]) => `<div><small>${Object.hasOwn(names, k) ? names[k] : esc(k)}</small><pre>${esc(typeof v === "string" ? v : JSON.stringify(v, null, 2))}</pre></div>`).join("");
  // Things the person's own settings already answered don't count.
  const nth = (run?.approvals || []).filter((x) => x.decision_source !== "project_policy").findIndex((x) => x.approval_id === a.approval_id) + 1;
  const choices = Object.entries(approvalChoices).filter(([k]) => a.supported_decisions.includes(k));
  return `<section class="approval" tabindex="-1" data-approval="${esc(a.approval_id)}" data-run="${esc(a.run_id)}" aria-label="等你決定：${op}">
    ${nth > 1 ? `<span class="approval-nth">第 ${nth} 件</span>` : ""}
    <h3><span class="no-i18n">${esc(hermes ? a.instance_name || aname("hermes") : aname(a.agent))}</span> ${ask}，可以嗎？</h3>
    ${place}${inside}
    ${a.handoff_from ? `<p class="approval-place"><span class="no-i18n">${esc(a.handoff_from)}</span> 交給它的工作</p>` : ""}
    ${words ? `<p class="approval-why">它說：<span class="no-i18n">${esc(words)}</span></p>` : ""}
    ${body}
    ${danger}
    ${[...notes, danger ? "" : risk].filter(Boolean).map((t) => `<p class="approval-scope">${t}</p>`).join("")}
    <div class="approval-actions">${choices.map(([k, label]) => `<button type="button" class="btn" data-decision="${k}"${held}>${launch && k === "allow_run" ? launch.allow : label}</button>`).join("")}${more ? explain(more) : ""}</div>
    <details class="approval-more"><summary>詳細資訊</summary>${rows.join("")}${raw}</details>
  </section>`;
}

async function submitApproval(button) {
  const card = button.closest(".approval"), id = card.dataset.approval;
  const buttons = card.querySelectorAll("[data-decision]");
  sending.add(id);
  buttons.forEach(b => b.disabled = true);
  try {
    await api(`/projects/${cur.id}/runs/${card.dataset.run}/approvals/${id}`, {
      method: "POST", body: {decision: button.dataset.decision}
    });
  } catch (e) {
    toast(e.message);
    buttons.forEach(b => b.disabled = false);
  } finally { sending.delete(id); }
}

/* the part of an assigned message this companion was given */
const stepHTML = (s) => !s ? "" : `<div class="part"><span>第 ${s.index + 1} 段，共 ${s.count} 段</span><b class="no-i18n">${esc(s.text)}</b>${s.readonly ? "<span>只看</span>" : ""}</div>`;
/* steps nobody started: someone stopped, failed or was refused before them */
function skippedHTML(m, done) {
  const active = LiveTask.lead();
  if (active?.request_id === m.id) {
    if (active.live.blocked !== "paused") return "";
    done = active.live.index + 1;
  }
  const left = m.steps.slice(done);
  if (!left.length || runs.some((r) => r.user_id === m.id)) return "";
  return `<div class="skipped"><span>沒有執行：</span>${left.map((s) => `<span class="no-i18n">${esc(s.name)}（${esc(s.text)}）</span>`).join("")}</div>`;
}

/* When one request brings several replies, the long ones fold to who, what they did and what they found.
   The newest result of work done in turn stays open. Errors, questions and short replies always show. */
const openedReplies = new Map();  // what the person opened or closed by hand
const replyKey = (m) => m.run_id || m.id;
const longReply = (text) => text.length > 220 || text.split("\n").length > 6;
function gist(text) {
  let code = false;
  const lines = text.split("\n").filter((l) => {
    if (/^\s*(```|~~~)/.test(l)) { code = !code; return false; }
    return !code && /[^\s|:*_=-]/.test(l);
  });
  return plainLine(lines.find((l) => !/^\s*(#|\||!\[)/.test(l)) || lines[0] || "");
}
const foldLabel = (open) => open ? "收起" : "看全部";
function foldReply(card) {
  const live = card.classList.contains("live"), shut = live ? "tail" : "folded";
  const open = card.classList.contains(shut), button = card.querySelector("[data-fold]");
  openedReplies.set(card.dataset.reply, open);
  card.classList.toggle(shut, !open);
  button.textContent = foldLabel(open);
  button.setAttribute("aria-expanded", open);
  if (live && !open) keepTail(card);
}
const keepTail = (card) => { const body = card.querySelector(".said > .body"); body.scrollTop = body.scrollHeight; };

function agentMsgHTML(m, version, fold) {
  // What it said on the way: the start of its text, or kept apart when only its last words are the reply (Claude).
  const end = m.thought_end > 0 ? charsEnd(m.text, m.thought_end) : 0, said = end ? m.text.slice(0, end) : typeof m.thought === "string" ? m.thought : "";
  const reply = m.text.slice(end).trimStart();
  const meta = [alias(m), prettyModel(m.model), hhmm(m.ts), m.ms ? dur(m.ms) : ""].filter(Boolean).join(" · ");
  const folds = !!fold && longReply(reply), open = !folds || (openedReplies.get(replyKey(m)) ?? fold.open);
  return `<div class="m agent${open ? "" : " folded"}"${folds ? ` data-reply="${esc(replyKey(m))}"` : ""} style="--c:${color(speakerId(m))}">
    <div class="av">${portrait(speakerId(m))}</div>
    <div class="said">
    ${version ? "" : `<div class="who"><b class="no-i18n">${esc(speaker(m))}</b>${awayTag(m.remote_target)}${folds && m.step ? `<span class="job no-i18n">${esc(m.step.text)}</span>` : ""}${m.phase && !m.step && handoffPhase[m.phase] ? `<span class="phase">${handoffPhase[m.phase]}</span>` : ""}<span class="meta">${esc(meta)}</span>${folds ? `<button type="button" class="fold" data-fold aria-expanded="${open}">${foldLabel(open)}</button>` : ""}</div>`}
    ${folds ? `<p class="gist no-i18n">${esc(gist(reply))}</p>` : ""}
    ${stepHTML(m.step)}
    ${m.assignment ? `<details class="assignment"><summary>看它收到的交代</summary><div class="body">${esc(m.assignment)}</div></details>` : ""}
    ${version ? "" : processHTML(said, m.tools || [], (m.approvals || []).filter(settled)) + `<div class="body">${md(reply)}</div>`}
    ${waitingHTML(m.approvals || [])}
    ${m.quota === "exhausted" || m.rate_limited ? `<details class="err-box"><summary>${m.rate_limited ? "暫時受到限流" : "額度已用完"}</summary><div class="no-i18n">${esc(m.error || "")}</div></details>` :
      m.error ? `<div class="err-box">${m.error.split("\n").map((l) => `<span>${esc(l)}</span>`).join("\n")}${helpHTML(m)}</div>` : ""}
    ${checkedHTML(m)}
    ${m.limit_reached ? `<div class="stopped">接力到上限了（${esc(m.limit)} 次），先停下來等你。</div>` : ""}
    ${m.unsent ? `<button type="button" class="btn soft sm" data-unsent="${esc(m.id)}">還原未送出的草稿</button>` : ""}
    ${m.unread ? `<div class="stopped">你補充的 ${esc(m.unread)} 句它還沒讀到，下次跟它說話會一起送。</div>` : ""}
    ${m.quota || m.rate_limited || m.error ? "" : m.closed ? '<div class="stopped">中途關掉了，還沒做完</div>' : m.interrupted ? '<div class="stopped">已中斷，接續這一步</div>' : m.stopped ? `<div class="stopped">已經停下來</div>` : ""}
    </div>
  </div>` + (version ? reviewHTML(version, m.agent, m, said, reply, meta) : "");
}

// Every way out is a button beside the problem, so nobody has to look for a setting.
const HELP = { test: "請它測一下", retry: "再試一次", continue: "繼續", check: "再檢查一次", pair: "重新連線", folder: "換一個資料夾" };
const helpButtons = (ways, id = "") => `<div class="err-help">${ways.map((w) =>
  `<button type="button" class="btn soft sm" data-help="${w}" data-message="${esc(id)}">${HELP[w]}</button>`).join("")}</div>`;
function helpHTML(m) {
  const ways = { retry: ["retry"], continue: ["continue"], check: ["check", "pair"], pair: ["pair", "retry"], folder: ["folder"] }[m.help];
  return ways ? helpButtons(ways, m.id) : "";
}
/* What its tools reported about tests, never what it said. What is still missing only matters while it is the latest word. */
function checkedHTML(m) {
  const c = m.checked, last = msgs.at(-1) === m && !runs.length && !m.error;
  if (!c) return "";
  const n = Number.isSafeInteger(c.count) && c.count > 0 ? c.count : 0;
  if (c.state === "passed") return `<div class="checked good"><span>✓ ${c.changed ? "改完有測過" : "測過了"}${n ? `，${n} 項都通過` : ""}</span></div>`;
  const text = c.state === "failed" ? "測試沒有過" : !last ? "" : {stale: "測完又改了檔案，還沒再測", none: "改了程式，還沒測過"}[c.state];
  return text ? `<div class="checked"><span>${text}</span>${last && c.state !== "failed" ? helpButtons(["test"], m.id) : ""}</div>` : "";
}
function helpWith(button) {
  const way = button.dataset.help;
  if (way === "pair") return repairHost();
  if (way === "folder") return openPicker("host");
  if (way === "check") return checkHost(button);
  // Put it back for a look. Sending again is the person's decision, to the agent they can see.
  const at = msgs.findIndex((m) => m.id === button.dataset.message);
  if (LiveTask.waitsAt(msgs[at])) return LiveTask.control("retry");
  const job = msgs[at]?.team_result && Teams.current()?.id === msgs[at].request_id && $("#teamBar [data-quick=retry]");
  if (job) return job.click();
  const asked = msgs.slice(0, at).reverse().find((m) => m.role === "user");
  const input = $("#input");
  if (!asked) return;
  const text = way === "continue" ? window.I18N.t("接著做完剛才中斷的工作。先看哪些已經做好，不要重做。")
    : way === "test" ? window.I18N.t("請把測試跑一次，沒過就修好。") : asked.text;
  if (input.value.trim() && input.value !== text) return toast("輸入框裡還有沒送出的字，先送出或清掉再試。");
  const key = speakerId(msgs[at]);
  if (!/^\s*@/.test(text) && ORDER.includes(key)) pick(key);
  input.value = text;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
  toast(way === "test" ? "按送出就會開始測。" : way === "continue" ? "按送出就會接著做。" : "訊息放回輸入框了，按送出就會再試一次。");
}
async function checkHost(button) {
  button.disabled = true;
  try {
    await loadAgents(true);
    toast(recipientApproval(selected)?.mode === "ssh_unavailable" ? "還是連不上，請按「重新連線」。" : "檢查好了，可以再送一次。");
  } catch (e) { toast("還是連不上，請按「重新連線」。"); }
  finally { button.disabled = false; }
}

let repositoryCheck = 0;
async function selectWorktrees(initialize = false, members = null, restoring = false) {
  if (!initialize && !restoring) draftApproval = null;
  if (!initialize && ["worktree", "direct", "nogit"].includes(paired)) { paired = false; renderComposer(); return; }
  const id = cur?.id;
  if (!id || !hasGroup("worktree")) return;
  if (!initialize) participants = members || initialParticipants("worktree");
  const request = ++repositoryCheck;
  paired = "checking"; repoHint = "正在準備…"; renderComposer();
  try {
    const repo = await api(`/projects/${id}/repository`, initialize ? {method: "POST"} : {});
    if (cur?.id !== id || paired !== "checking" || repositoryCheck !== request) return;
    if (!repo.committed) {
      paired = "nogit"; repoHint = "大家要從同一份內容開始改。先把現在的內容存一份，好嗎？";
      renderComposer(); return;
    }
    if (!repo.target) throw new Error("這個資料夾停在 Git 的某個舊版本上，先切回平常用的分支再試。");
    repoHint = "大家各改一份，不會動到你的檔案。";
    paired = "worktree"; selected = participants[0] || selected; renderComposer(); $("#input").focus(); closeSlash();
  } catch (e) { if (request === repositoryCheck && cur?.id === id && paired === "checking") { paired = false; renderComposer(); toast(e.message); } }
}

const reviewCache = new Map();
const decisionText = {ready: "等你挑選", conflict: "和你現在的檔案撞到了", merged: "已採用", discarded: "沒有採用"};
const changeText = {A: "新", M: "改", D: "刪", R: "移"};

/* the words that changed, without Git's own headers */
function changedLines(diff) {
  const lines = diff.split("\n"), start = lines.findIndex((l) => l.startsWith("@@"));
  if (start < 0) return lines;  // renamed or not text: what Git says is all there is
  return lines.slice(start + 1).filter((l) => !l.startsWith("\\ ")).map((l) => (l.startsWith("@@") ? "⋯" : l));
}

// Parse into an inert template. Only local assets from the exact same snapshot
// may enter a scriptless frame. No navigation, forms, live files or network.
function snapshotContent(snapshot) {
  const {kind, data, assets = {}} = snapshot;
  if (kind === "image") return `<img class="snapshot-image" src="${esc(data)}" alt="預覽成果">`;
  if (kind === "text") return `<pre tabindex="0" class="no-i18n">${esc(data)}</pre>`;
  const doc = document.createElement("template");
  doc.innerHTML = kind === "markdown" ? md(data) : data;
  const source = node => (node.getAttribute("href") || node.getAttribute("src") || "").replace(/^\.\//, "").split(/[?#]/)[0];
  for (const node of doc.content.querySelectorAll('link[rel~="stylesheet"]')) {
    const key = source(node);
    if (!key.toLowerCase().endsWith(".css") || !Object.hasOwn(assets, key)) continue;
    const style = document.createElement("style");
    style.textContent = assets[key].replace(/<\/style/gi, "<\\/style");
    node.replaceWith(style);
  }
  doc.content.querySelectorAll("script,link,meta,base,object,embed,iframe,frame,template,noscript,foreignObject").forEach(n => n.remove());
  for (const node of doc.content.querySelectorAll("*")) {
    const key = source(node);
    for (const attr of [...node.attributes]) {
      if (/^(on|src|href|xlink:href|action|formaction|ping|target|autofocus|poster|background)/i.test(attr.name))
        node.removeAttribute(attr.name);
    }
    if (node.localName === "img" && Object.hasOwn(assets, key) && assets[key].startsWith("data:image/"))
      node.setAttribute("src", assets[key]);
  }
  const policy = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'";
  const page = `<!doctype html><meta http-equiv="Content-Security-Policy" content="${policy}"><style>
    body{font:16px/1.55 system-ui;overflow-wrap:anywhere;background:white;color:#242132} img{max-width:100%} pre{white-space:pre-wrap}
    </style><div inert>${doc.innerHTML}</div>`;
  return `<p>靜態預覽，不執行程式或載入外部資源。</p><iframe class="snapshot-frame" title="預覽成果" sandbox="" referrerpolicy="no-referrer" srcdoc="${esc(page)}"></iframe>`;
}

function reviewPreview(files, cache) {
  const file = files.find(f => f.path === cache.path);
  if (!file) return "";
  const options = files.map(f => `<option class="no-i18n"${f === file ? " selected" : ""}>${esc(f.path)}</option>`).join("");
  let text = "";
  if (cache.diff?.match(/^@@ /m)) {
    text = changedLines(cache.diff).filter(line => !line.startsWith("-")).map(line => line.replace(/^[+ ]/, "")).join("\n").trimEnd();
  }
  const content = file.status === "D" ? "<p>這個檔案已刪除。</p>"
    : cache.fileError ? "" : cache.diff == null ? "<p>正在整理改了什麼…</p>"
    : cache.snapshot ? snapshotContent(cache.snapshot)
    : text ? `<p>修改後的片段</p><pre tabindex="0">${esc(text)}</pre>` : "<p>沒有可預覽的文字。</p>";
  const snippet = cache.snapshot && text && (cache.snapshot.kind !== "text" || text !== cache.snapshot.data.trimEnd())
    ? `<details data-part="snippet"><summary>修改後的片段</summary><pre class="no-i18n" tabindex="0">${esc(text)}</pre></details>` : "";
  return `<div class="review-preview"><select aria-label="預覽檔案" class="sp-select" data-preview-file>${options}</select>${content}${snippet}</div>`;
}

function reviewSummary(reply, files, useReport) {
  const items = useReport && files.length ? reportedChanges(reply) : [];
  const body = reply ? `<div class="body">${md(reply)}</div>` : "";
  const full = reply ? `<details data-part="reply"><summary>查看完整回覆</summary>${body}</details>` : "";
  if (items.length) {
    return `<div class="review-summary"><b>夥伴回報</b><ul class="no-i18n">${items.map(item => `<li>${esc(item)}</li>`).join("")}</ul></div>` + full;
  }
  // For older replies or a different commit, use only changes visible in Git.
  const groups = {A: [], M: [], D: []};
  const labels = {A:"已新增", M:"已修改", D:"已刪除"};
  for (const file of files) (Object.hasOwn(groups, file.status) ? groups[file.status] : groups.M).push(file.path);
  const rows = Object.entries(groups).filter(([,paths]) => paths.length).map(([status,paths]) =>
    `<li><span>${labels[status]}</span> <span class="no-i18n">${esc(paths.slice(0,2).join("、"))}${paths.length > 2 ? "…" : ""}</span></li>`);
  const changes = rows.length ? `<div class="review-summary"><ul>${rows.join("")}</ul></div>` : "";
  return changes + (!files.length && reply.length <= 140 && reply.split("\n").length <= 3 ? body : full);
}

function reviewHTML(id, agent, m, said = "", reply = "", meta = "") {
  const cache = reviewCache.get(id);
  const r = cache?.review || m?.review;
  const files = r?.files || [];
  const pending = r && ["ready", "conflict"].includes(r.status);
  const disabled = !cache?.review || cache.busy ? "disabled" : "";
  const button = (act, label) => `<button type="button" data-decision="${act}" ${disabled}>${esc(label)}</button>`;
  const sameVersion = m?.review?.commit && m.review.commit === r?.commit;
  const summary = reviewSummary(reply, files, sameVersion && !m.error && !m.stopped && !m.interrupted);
  const log = processInside(said, m?.tools || [], (m?.approvals || []).filter(settled));
  // Only native command results recorded for this version count. A reply, a launch approval
  // or a started tool cannot prove success, nor can a result from a different snapshot.
  const records = sameVersion
    ? (m.test_runs || []).filter(t => Number.isInteger(t.exit_code) && t.runner) : [];
  const tests = records.filter(t => !t.stale);
  const failed = tests.some(t => t.exit_code !== 0);
  const count = t => t.exit_code === 0 && Number.isSafeInteger(t.passed) && t.passed > 0 ? `${t.passed} 項測試通過` : "";
  const status = failed ? "測試指令失敗" : tests.length === 1 && count(tests[0]) ? count(tests[0]) :
    tests.length ? "測試指令成功" : records.length ? "改檔後尚未驗證" : "尚未驗證";
  const evidence = records.map(t => (t.stale ? "<span>改檔前</span> " : "") + `<code>${esc(t.runner)} · exit ${esc(t.exit_code)}</code>` +
    (count(t) ? ` <span>${count(t)}</span>` : "")).join("");
  const error = cache?.error || cache?.fileError || r?.cleanup_error || (!r && m?.review_error);
  const loading = cache?.diff == null;
  return `<section class="review" data-review="${esc(id)}">
    <header class="who"><b>${esc(m ? speaker(m) : aname(agent))} 這一版</b><span>${r ? esc(decisionText[r.status] || r.status) : "正在整理改了什麼…"}</span><span class="meta">${esc(meta)}</span></header>
    ${summary}
    ${r ? `<div class="review-facts"><span>${files.length ? `變更 ${files.length} 個檔案` : "沒有改到檔案"}</span><span class="review-check${failed ? " review-error" : ""}">${status}</span></div>` : ""}
    ${r?.conflicts?.length ? `<p class="review-error">撞到的檔案：${r.conflicts.map(esc).join("、")}</p>` : ""}
    ${error ? `<p class="review-error">${esc(error.replaceAll("「用這一版」", "「採用這版」"))}</p>` : ""}
    ${cache?.error && !cache.review ? '<button data-decision="refresh">重新讀取</button>' : ""}
    ${pending ? `<p class="review-note">採用會更新資料夾，備份會保留這版並清掉副本。</p>` : ""}
    <footer>${files.length ? `<button type="button" data-decision="preview" aria-expanded="${!!cache?.preview}" ${disabled}>${cache?.preview ? "收起預覽" : "預覽成果"}</button>` : ""}
      ${pending ? button("merge", "採用這版") + button("discard", "只留備份") + (r.status === "conflict" ? eligible("worktree").map(a => button("resolve-" + a, "請 " + aname(a) + " 整理")).join("") : "")
        : !r ? "" : r.cleaned ? "<span>副本已經清掉</span>" : button(r.status === "merged" ? "merge" : "discard", "再清一次副本")}</footer>
    ${cache?.preview ? reviewPreview(files, cache) : ""}
    ${r?.backup ? `<details data-part="backup"><summary>想找回這一版</summary><p>在終端機執行：</p><code class="no-i18n">${esc(r.recovery_command || `git branch recovered-${id} ${r.backup}`)}</code></details>` : ""}
    ${files.length ? `<details data-part="diff"><summary>查看程式碼差異</summary>
      <div class="review-files">${files.map(f => `<button type="button" data-file="${esc(f.path)}" ${disabled} aria-expanded="${cache?.path === f.path}"><b>${esc(changeText[f.status] || f.status)}</b><span class="no-i18n">${esc(f.path)}</span><i>${cache?.path === f.path ? "收起" : "看內容"}</i></button>`).join("")}</div>
      ${cache?.path && !cache.fileError ? `<pre tabindex="0" class="review-patch${loading ? " ui-label" : ""}">${(loading ? ["正在整理改了什麼…"] : changedLines(cache.diff)).map(line => `<span class="${line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : ""}">${esc(line)}</span>`).join("\n")}</pre>` : ""}
    </details>` : ""}
    ${log || evidence ? `<details data-part="log"><summary>查看執行紀錄</summary>${evidence}${log}</details>` : ""}
  </section>`;
}

function loadVisibleReviews() {
  const pid = cur?.id;
  for (const el of document.querySelectorAll(".review[data-review]")) {
    const id = el.dataset.review;
    if (reviewCache.has(id)) continue;
    const cache = {};
    reviewCache.set(id, cache);
    api(`/projects/${pid}/reviews/${id}`).then(review => { cache.review = review; })
      .catch(e => { cache.error = e.message; })
      .finally(() => { if (cur?.id === pid && reviewCache.get(id) === cache) render(); });
  }
}

async function readReviewFile(id, path) {
  const cache = reviewCache.get(id), pid = cur.id;
  if (!cache?.review || cache.busy) return;
  const request = cache.request = Symbol();
  cache.path = path;
  cache.diff = cache.snapshot = null;
  cache.fileError = "";
  render();
  try {
    const result = await api(`/projects/${pid}/reviews/${id}?path=${encodeURIComponent(path)}`);
    if (cache.request !== request) return;
    if (result.commit !== cache.review.commit) throw new Error("這一版剛剛更新過，請再看一次。");
    cache.diff = result.diff;
    cache.snapshot = result.snapshot;
  } catch (e) {
    if (cache.request !== request) return;
    cache.fileError = e.message;
    cache.path = null;
    cache.preview = false;
  }
  if (cur?.id === pid && reviewCache.get(id) === cache) render();
}

$("#msgs").addEventListener("change", e => {
  if (!e.target.matches("[data-preview-file]")) return;
  const id = e.target.closest(".review").dataset.review;
  const file = reviewCache.get(id)?.review?.files[e.target.selectedIndex];
  if (file) readReviewFile(id, file.path);
});

$("#msgs").addEventListener("click", async e => {
  const btn = e.target.closest("[data-decision], [data-file]");
  if (!btn) return;
  const review = btn.closest("[data-review]");
  if (!review) return;  // a button on an approval card
  const id = review.dataset.review, pid = cur.id;
  const cache = reviewCache.get(id), action = btn.dataset.decision;
  if (action === "refresh") { reviewCache.delete(id); render(); return; }
  if (!cache?.review || cache.busy) return;
  if (action === "preview") {
    cache.preview = !cache.preview;
    if (cache.preview && !cache.path) {
      const files = cache.review.files, present = files.filter(f => f.status !== "D");
      const first = present.find(f => /\.html?$/i.test(f.path)) ||
        present.find(f => /\.(md|markdown|png|jpe?g|gif|webp)$/i.test(f.path)) || present[0] || files[0];
      return readReviewFile(id, first.path);
    }
    return render();
  }
  if (btn.hasAttribute("data-file")) {
    if (cache.path !== btn.dataset.file) return readReviewFile(id, btn.dataset.file);
    cache.request = cache.path = null;
    cache.preview = false;
    return render();
  }
  const route = `/projects/${pid}/reviews/${id}`;
  try {
    cache.error = "";
    if (action.startsWith("resolve-")) {
      cache.busy = true; render();
      await api(route, {method: "POST", body: {action: "resolve", agent: action.slice(8), commit: cache.review.commit,
        ui_language: I18N.lang, expected_remote_revision: onHost() ? groupRevision : undefined}});
    } else {
      cache.busy = true; render();
      const result = await api(route, {method: "POST", body: {action, commit: cache.review.commit}});
      if (cur?.id === pid && reviewCache.get(id) === cache) reviewCache.set(id, {review: result});
    }
  } catch (err) { cache.error = err.message; }
  finally { cache.busy = false; if (cur?.id === pid) render(); }
});

function render() {
  const box = $("#msgs");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  let h = "";
  let lastTo = null;
  const pairedReplies = new Map();
  const pairs = new Set(msgs.filter(m => m.agents).map(m => m.id));
  for (const m of msgs) {
    if (pairs.has(m.request_id)) pairedReplies.set(m.request_id + m.agent, m);
  }
  const assigned = new Map(msgs.filter(m => m.role === "user" && m.steps).map(m => [m.id, {m, done: 0}]));
  // A solo task can become an ordered plan. Keep the initial message intact
  // while deriving the remaining work from the latest accepted edits.
  // Solo handoffs have an audit entry but no numbered step results to count.
  for (const m of msgs) if (m.plan_id && m.plan?.length > 1) assigned.set(m.plan_id, {m:{id:m.plan_id, steps:m.plan}, done:0});
  for (const m of msgs) if (assigned.has(m.request_id) && m.step && !m.interrupted) assigned.get(m.request_id).done = m.step.index + 1;
  // Who answered the same request, in order. Whoever comes last is what the person is waiting for.
  const turns = new Map();
  const answered = (id, key) => { if (id) turns.set(id, [...turns.get(id) || [], key]); };
  for (const m of msgs) if (m.role !== "user") answered(m.request_id, replyKey(m));
  for (const r of runs) if (!r.assisting) answered(r.user_id, r.run_id);
  const foldOf = (m, open) => {
    const all = turns.get(m.request_id) || [];
    return all.length > 1 ? {open: open ?? all.at(-1) === replyKey(m)} : null;
  };
  for (const m of msgs) {
    if (m.role === "user") {
      if (m.team) {
        h += `<div class="m user">${filesHTML(m.files)}<div class="bubble">${bubbleText(m.text)}</div><div class="to">分工合作</div></div>` + Teams.card(m.id);
        lastTo = null;
        continue;
      }
      // one relay marker per hand-over: the message that brings in another agent (or another Hermes agent) says so
      const who = m.name || [speaker(m), alias(m)].filter(Boolean).join(" · ");
      const route = m.previous_name ? esc(m.previous_name) + " → " : "";
      const indices = m.indices || (Number.isInteger(m.index) ? [m.index] : []);
      const position = indices.length ? ` · <span>第 ${indices.map(i => i + 1).join("、")} 步</span>` : "";
      const to = m.steps ? "steps" : m.agents ? (m.worktrees ? "worktrees" : "analysis") : m.agent + "|" + (m.instance || "") + "|" + (m.profile || "");
      const handover = !m.action && !m.agents && !m.steps && lastTo !== null && lastTo !== to;
      if (!m.action || m.action === "takeover") lastTo = to;
      if (handover) h += `<div class="pass"><span class="tiny">${portrait(speakerId(m))}</span><span>換 <b class="no-i18n">${esc(who)}</b> 接手</span></div>`;
      const mode = m.agents && (m.worktrees ? "各做一版" : m.direct_writer ? `${anyName(m.direct_writer, aname(m.direct_writer))} 動手改，其他人看` : "一起討論");
      h += `<div class="m user" style="--c:${color(speakerId(m))}">${filesHTML(m.files)}${m.text ? `<div class="bubble">${bubbleText(m.text)}</div>` : ""}` +
        (m.agents ? `<div class="to">${mode}</div>` : "") +
        (m.action ? `<div class="to"><span class="no-i18n">${route}${esc(who)}</span> · <span>${esc(LiveTask.labels[m.action])}</span>${position}</div>` : "") +
        (m.steps ? `<div class="to">依序進行：<span class="no-i18n">${m.steps.map(s => esc(s.name)).join(" → ")}</span></div>` : "") + `</div>`;
      const task = assigned.get(m.id);
      if (task && !task.done) h += skippedHTML(task.m, 0);
      if (m.agents) {
        h += `<div class="group ${m.worktrees ? "cards" : "says"}">`;
        for (const a of m.agents) {
          const done = pairedReplies.get(m.id + a);
          const live = runs.find(r => r.user_id === m.id && r.agent === a);
          const version = !live && !done?.prepare_failed && !done?.cancelled_checkout && m.worktrees?.[a];
          h += `<div class="one">` + (done ? agentMsgHTML(done, version, m.worktrees ? null : foldOf(done, m.direct_writer === a)) : live ? liveHTML(live) : version ? reviewHTML(version, a) : "");
          h += `</div>`;
        }
        h += `</div>`;
      }
    } else if (!pairs.has(m.request_id)) {
      h += agentMsgHTML(m, undefined, foldOf(m));
      const task = assigned.get(m.request_id);
      if (task && !m.interrupted && m.step?.index + 1 === task.done) h += skippedHTML(task.m, task.done);
    }
  }
  for (const r of runs) {
    const kind = Teams.current()?.active[r.run_id]?.kind;
    if (!r.analysis && !["propose", "vote"].includes(kind)) h += liveHTML(r);
  }
  const fresh = !!cur && !msgs.length && !runs.length;
  document.body.classList.toggle("fresh", fresh);
  $("#resetBtn").hidden = !cur || !msgs.length;
  Past.show(anyPast);
  if (fresh) h = `<h2 class="hello">「<span class="no-i18n">${esc(cur.name)}</span>」今天要做什麼？</h2>`;
  // A sync or another writer's review can redraw the room while someone is reading a card. Keep that card as it is.
  const expanded = [...box.querySelectorAll(".live .live-process details[open]")].map(el => el.closest(".live").id);
  const reading = new Map([...box.querySelectorAll(".live-approvals .approval")].map(card => [card.dataset.approval, card]));
  const focused = document.activeElement?.closest(".live-approvals .approval") && document.activeElement;
  const openParts = [...box.querySelectorAll(".review details[open][data-part]")].map(el =>
    [el.closest(".review").dataset.review, el.dataset.part]);
  box.innerHTML = h;
  for (const [id, part] of openParts) {
    const detail = box.querySelector(`.review[data-review="${CSS.escape(id)}"] [data-part="${part}"]`);
    if (detail) detail.open = true;
  }
  for (const card of box.querySelectorAll(".live-approvals .approval")) {
    const same = reading.get(card.dataset.approval);
    if (same) card.replaceWith(same);
  }
  if (focused?.isConnected) focused.focus({preventScroll: true});
  renderIdeas(fresh);
  loadVisibleReviews();
  renderLive();
  for (const id of expanded) {
    const details = document.getElementById(id)?.querySelector(".live-process details");
    if (details) details.open = true;
  }
  if (nearBottom) box.scrollTop = box.scrollHeight;
  renderComposer();
}

const MAKE_IDEAS = ["把文字改得更順、更好讀", "換一種版面排法", "找一個小問題修好"];
const IDEAS = ["先看看，這個資料夾裡有什麼？", "幫我列出還沒做完的事", "有哪裡可以改得更好？"];
function renderIdeas(show) {
  const el = $("#ideas");
  const list = !show ? [] : paired === "worktree" ? MAKE_IDEAS : IDEAS;
  if (el.childElementCount === list.length && (!list.length || el.firstElementChild.textContent === window.I18N.t(list[0]))) return;
  el.innerHTML = show ? list.map((t) => `<button type="button">${t}</button>`).join("") : "";
  el.querySelectorAll("button").forEach((b) => (b.onclick = () => {
    if ($("#input").value) return;
    $("#input").value = b.textContent;
    autosize();
    $("#input").focus();
  }));
}

/* a message that starts with /<skill>: show the skill as a tag */
function bubbleText(t) {
  const m = /^\/([A-Za-z0-9][\w.-]{0,63})(?=\s|$)/.exec(t);
  return m ? `<span class="slash">/${esc(m[1])}</span>${esc(t.slice(m[0].length))}` : esc(t);
}

function liveHTML(r) {
  return `<div class="m agent live" id="live-${esc(r.run_id)}" data-reply="${esc(r.run_id)}" style="--c:${color(speakerId(r))}">
    <div class="av" data-st="${liveState(r)}">${portrait(speakerId(r), liveState(r))}</div>
    <div class="said">
    <div class="who"><b class="no-i18n">${esc(speaker(r))}</b>${awayTag(r.remote_target)}<span class="elapsed"></span>
    ${r.analysis ? `<button type="button" class="fold" data-fold aria-expanded="false" hidden>${foldLabel(false)}</button><button type="button" class="stop-reply" data-stop="${esc(r.run_id)}" aria-label="停止 ${esc(speaker(r))}">停止 <span class="no-i18n">${esc(speaker(r))}</span></button>` : ""}</div>
    ${stepHTML(r.step)}
    <div class="live-process"></div><div class="body"></div><div class="live-stuck" role="status" hidden></div><div class="live-approvals">${waitingHTML(r.approvals || [], r)}</div>
    </div>
  </div>`;
}
const liveState = (r) => (awaitingApproval(r) ? "ask" : "busy");
/* What came last while it works, so its line shows the newest: a step, an answer you gave, or its words.
   Its words fold away when something new starts. Folded with a step or an answer, they came before it. */
function foldAt(r, end) {
  if (end == null || end === r.thought_end) return;
  const from = r.thought_end > 0 ? charsEnd(r.text, r.thought_end) : 0;
  if (r.text.slice(from, charsEnd(r.text, end)).trim()) r.latest = "note";
  r.thought_end = end;
}
function takeStep(r, ev) {
  foldAt(r, ev.thought_end);
  if (ev.type === "delta") r.text += ev.text;
  else { r.tools.push(ev.tool); r.latest = "step"; }
}
/* The server's list of live runs. A run still going keeps which came last, unless this page missed some of it. */
function liveRuns(next) {
  return next.map((r) => {
    const old = runs.find((o) => o.run_id === r.run_id);
    return old && old.thought_end === r.thought_end && old.tools.length === r.tools.length ? {...r, latest: old.latest} : r;
  });
}
function takeApproval(run, ev) {
  const a = ev.approval, index = run.approvals.findIndex((old) => old.approval_id === a.approval_id);
  foldAt(run, ev.thought_end);
  if (settled(a) && !(index >= 0 && settled(run.approvals[index]))) run.latest = "answer";
  if (index < 0) run.approvals.push(a);
  else run.approvals[index] = a;
}

function awaitingApproval(run) {
  return run.approvals?.some(a => a.status === "pending");
}

function renderLive() {
  const box = $("#msgs");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
  for (const r of runs) {
    const el = document.getElementById("live-" + r.run_id);
    if (!el) continue;
    const secs = Math.max(0, Math.round((Date.now() - r.started) / 1000));
    el.querySelector(".elapsed").textContent = [alias(r), awaitingApproval(r) ? "在等你決定" : (!r.step && handoffPhase[r.phase]) || "正在忙", dur(secs * 1000)].filter(Boolean).join(" · ");
    const av = el.querySelector(".av");
    if (av.dataset.st !== liveState(r)) { av.dataset.st = liveState(r); av.innerHTML = portrait(speakerId(r), liveState(r)); }
    // What it did on the way is one line showing the newest. Someone who opened it keeps it open while it grows.
    const end = r.thought_end > 0 ? charsEnd(r.text, r.thought_end) : 0, said = r.text.slice(0, end);
    const answers = (r.approvals || []).filter(settled);
    const steps = [said.length, r.tools.length, answers.map((a) => a.status + (a.tool_outcome || "")).join(), r.latest].join("|");
    if (el.stepsKey !== steps) {
      const box = el.querySelector(".live-process"), open = box.querySelector("details[open]");
      if (!open) box.innerHTML = processHTML(said, r.tools, answers, r.latest);
      else {
        open.querySelector("summary").innerHTML = processLine(said, r.tools, answers, r.latest);
        open.querySelectorAll(":scope > :not(summary)").forEach((part) => part.remove());
        open.insertAdjacentHTML("beforeend", processInside(said, r.tools, answers));
      }
      el.stepsKey = steps;
    }
    const stuck = r.stuck ? `${r.stuck}${LiveTask.lead()?.run_id === r.run_id ? "+" : ""}` : "", note = el.querySelector(".live-stuck");
    if (note.dataset.at !== stuck) {
      note.dataset.at = stuck;
      note.hidden = !stuck;
      note.innerHTML = stuck && `<span>同樣的問題已經出現 ${r.stuck} 次，可能卡住了。</span>` +
        (stuck.endsWith("+") ? `<button type="button" class="btn soft sm" data-relieve>換人接手</button>` : "");
    }
    // The box below shows only its newest words.
    const key = r.text.length + ":" + end;
    if (el.liveKey !== key) {
      const text = r.text.slice(end).trimStart(), fold = el.querySelector("[data-fold]");
      el.querySelector(".said > .body").innerHTML = md(text) + '<span class="cursor"></span>';
      el.liveKey = key;
      if (fold) {
        // Several people talk at once. Each keeps to its newest lines, so nobody pushes the others away.
        const long = longReply(text), open = !!openedReplies.get(r.run_id);
        fold.hidden = !long;
        fold.textContent = foldLabel(open);
        fold.setAttribute("aria-expanded", open);
        el.classList.toggle("tail", long && !open);
        if (long && !open) keepTail(el);
      }
    }
  }
  if (nearBottom) box.scrollTop = box.scrollHeight;
}
let liveQueued = false;
function queueLive() {
  if (liveQueued) return;
  liveQueued = true;
  requestAnimationFrame(() => { liveQueued = false; renderLive(); });
}
setInterval(() => runs.length && renderLive(), 1000);

/* who stands behind the message box, and how they are doing */
const issueText = {login: "還沒登入", missing: "還沒安裝", cli_missing: "少了指令工具", off: "目前關閉", error: "連不上", checking: "正在確認"};
const runOf = (a) => runs.find((r) => speakerId(r) === a || r.agent === a);
function poseOf(a) {
  const run = runOf(a);
  if (run) return liveState(run);
  return {ok: "ok", checking: "ok", login: "sleep", error: "sleep"}[stateOf(a) || (AG[a]?.custom ? "ok" : "")] || "missing";  // a companion you added reports no state
}
function wayOut(a) {
  if (!AG[a] || !["login", "missing", "cli_missing"].includes(stateOf(a))) return "";
  const { s, hostAgent } = agentDisplayData(a);
  const action = (a === "hermes" && hermesHostButton()) || agentAction(a, s, hostAgent).replace(/(>登入) .*?(<)/, "$1$2");
  return `<div class="way-out"><span>${esc(issueOf(a))}</span>${action}</div>`;
}
$("#approvalHint").addEventListener("click", (e) => {
  const host = e.target.closest("[data-hermes-host]");
  if (host) return chooseHermesHost(host);
  const help = e.target.closest("[data-help]");
  if (help) return helpWith(help);
  const b = e.target.closest("[data-pop-login], [data-pop-host-login]");
  if (b) login(b.dataset.popLogin || b.dataset.popHostLogin, b.hasAttribute("data-pop-host-login"));
});
function issueOf(a) {
  const st = stateOf(a);
  if (issueText[st] && st !== "checking") return onHost() && a !== "hermes" ? `在${HN}上${issueText[st]}` : issueText[st];
  if (a === "hermes" && !hermesFiles) return "只能聊天";
  return "";
}
function hintOf(a) {
  if (a === "hermes" && stateOf(a) === "ok" && !hermesFiles) return `這個資料夾沒有同步到 ${HN}，那邊的 Hermes 看不到檔案。`;
  return (onHost() && a !== "hermes" && AG[a].host?.hint) || AG[a].hint || "";
}

function renderSwitch() {
  const sw = $("#switch"), bench = sw.parentElement;
  bench.classList.toggle("notice", hostOffline(cur) || !ORDER.length);
  if (hostOffline(cur)) {
    sw.dataset.key = "";
    sw.innerHTML = '<button type="button" class="pill">重新連上另一台電腦</button>';
    sw.firstElementChild.onclick = askFolder;
    $("#modeBtn").hidden = true;
    $("#input").placeholder = "連上另一台電腦後，就能繼續這段對話";
    return;
  }
  if (!ORDER.length) {
    sw.dataset.key = "";
    sw.innerHTML = '<span class="sw-empty">夥伴都關閉了</span>';
    $("#modeBtn").hidden = true;
    $("#composer").style.setProperty("--c", "#8E97A8");
    if (!runs.length) $("#input").placeholder = "先到設定打開至少一位夥伴";
    return;
  }
  // Rebuild only when the line-up changes, so the characters keep moving while you type.
  const key = JSON.stringify(ORDER.map((a) => [a, aname(a), faceOf(a), awayOf(a)]));
  if (sw.dataset.key !== key) {
    sw.dataset.key = key;
    bench.classList.toggle("many", ORDER.length > 5);
    bench.classList.toggle("wide", ORDER.length > 4);
    sw.innerHTML = ORDER.map((a) => `<button type="button" class="pill${awayOf(a) ? " far" : ""}" data-a="${esc(a)}"><span class="hold"></span><span class="nm">${anyName(a, aname(a))}${awayOf(a)}</span></button>`).join("");
    sw.querySelectorAll("[data-a]").forEach((b) => {
      hoverCard(b, b.dataset.a);
      b.onclick = () => pickFromBench(b.dataset.a, b);
    });
  }
  sw.querySelectorAll("[data-a]").forEach((b) => {
    const a = b.dataset.a, pose = poseOf(a), issue = issueOf(a);
    const team = Teams.current() || paired === "team";
    b.classList.toggle("team-pm", !!team && Teams.manager(a));
    const on = team ? Teams.members().includes(a) : plan ? plan.steps.some(s => s.agent === a) : groupDraft ? groupDraft.agents.includes(a) : a === selected;
    b.classList.toggle("on", on);
    b.classList.toggle("warn", !!issue);
    b.setAttribute("aria-pressed", on);
    b.setAttribute("aria-label", [aname(a), awayOf(a) && at(hostLabel(AG[a].approval.target)), {busy: "正在忙", ask: "在等你決定"}[pose] || issue || "準備好了"].filter(Boolean).join("，"));
    b.disabled = !!groupDraft && !team && !eligible(groupDraft.mode === "analysis" ? "analysis" : "worktree").includes(a);
    b.style.setProperty("--c", color(a));
    if (b.dataset.pose !== pose) { b.dataset.pose = pose; b.querySelector(".hold").innerHTML = portrait(a, pose); }
    const soloHint = groupDraft && !team && !b.disabled && !runs.length && !LiveTask.lead() ? `只交給 ${aname(a)}` : "";
    if (soloHint) {
      b.title = soloHint;
      b.setAttribute("aria-label", soloHint);
    } else b.removeAttribute("title");
    // Someone who can't join stays clickable, so a click can say why and what to do about it.
    const why = b.disabled && whyNot(a);
    b.setAttribute("aria-disabled", !!why);
    if (why) { b.disabled = false; b.setAttribute("aria-label", aname(a) + "，" + why); }
  });
  const mode = $("#modeBtn");
  mode.hidden = !!runs.length || !!LiveTask.lead() || !!Teams.current() || ORDER.length < 2;
  const modeName = groupDraft?.mode || paired;
  const label = plan ? "本次接力" : modeName === "team" ? "分工合作" : !modeName ? "一位回答" : modeName === "analysis" ? "一起討論" : "各做一版";
  if (mode.dataset.label !== label) { mode.dataset.label = label; mode.innerHTML = label + DOWN_SVG; }
  // On the empty desk the caption invites collaboration. Keep the actual
  // selection in the tooltip and restore it as soon as there is a draft.
  const invite = !modeName && !plan && !groupDraft && composerEmpty();
  if (invite !== mode.hasAttribute("data-tip")) {
    if (invite) mode.dataset.tip = label;
    else delete mode.dataset.tip;
    mode.firstChild.textContent = invite ? "多人協作" : label;
  }
  if (mode.hidden) closeModes();
  else if (!$("#modeMenu").hidden) renderModes();
  $("#composer").style.setProperty("--c", color(groupDraft?.agents[0] || selected));
  if (!runs.length) $("#input").placeholder = Teams.current() ? "點開會議日誌，加入討論或查看進度…" : paired === "team" ? "輸入團隊目標…" : paired === "worktree" ? "想改什麼？大家各做一版…" : paired === "direct" ? "想改什麼？" : paired === "analysis" ? "問一個問題，大家各自回答…" : stateOf(selected) === "login" ? `${aname(selected)} 還在睡，登入就會醒來` : `跟 ${aname(selected)} 說…`;
  $("#composer").classList.toggle("several", !!modeName || !!plan);
  if ($("#ideas").childElementCount) renderIdeas(true);
}

function pickFromBench(a, button) {
  const run = runOf(a);
  if (run && awaitingApproval(run) && (selected === a || !run.live)) return showApproval(run.run_id);
  if (Teams.current()) return Teams.edit();
  const called = plan && !runs.length && mentionItems().find(x => x.agent === a);
  if (called) {  // everyone already has a job in the message: a click adds the next one
    const inp = $("#input"), gap = inp.value && !/\s$/.test(inp.value) ? " " : "";
    inp.value += gap + "@" + called.insert + " ";
    inp.setSelectionRange(inp.value.length, inp.value.length);
    autosize(); inp.focus();
    return;
  }
  if (button.getAttribute("aria-disabled") === "true") return openAgentPopover(a, button, true);
  if (groupDraft && !runs.length && !LiveTask.lead()) return solo(a);
  if (!paired) {
    const again = selected === a;
    pick(a);
    cheer(button.querySelector(".ch"));
    // a second click, or someone who can't answer yet: say what can be done about it
    if (again || stateOf(a) !== "ok") openAgentPopover(a, button, true);
    else closeAgentPopover();
    return;
  }
}

// Explicit @steps retain the click-to-append shortcut. Leaving a collaboration
// keeps the message literal, so an @address can't override the person just picked.
function solo(a) {
  closeModes();
  if (plan || groupDraft?.address || (paired && /[@＠]/.test($("#input").value))) useLiteralDraft();
  assign.access.clear();
  pick(a);
  closeSlash();
}

const MODES = [
  ["analysis", "pair-toggle", "一起討論", "選兩到四位各自回答，只看不改。"],
  ["team", "team-toggle", "分工合作", "自己指派，或請夥伴討論分工。"],
  ["worktree", "worktree-toggle", "各做一版", "選兩到四位各改一份，你再挑一份用。"],
];
function closeModes(refocus) {
  const menu = $("#modeMenu");
  if (menu.hidden) return;
  menu.hidden = true;
  $("#modeBtn").setAttribute("aria-expanded", "false");
  if (refocus) $("#modeBtn").focus();
}
let checkingGroups = null;
async function checkGroups() {
  const id = cur.id;
  if (checkingGroups === id) return renderModes();
  checkingGroups = id;
  renderModes();
  try {
    showAgentStatus(await api("/agents/host/refresh", {method: "POST"}));
  } catch (e) {
    if (cur?.id === id) toast("狀態檢查失敗，請再試一次。");
  } finally {
    if (checkingGroups === id) checkingGroups = null;
    if (cur?.id === id && !$("#modeMenu").hidden) renderModes();
  }
}
// A mode change applies to this message only. Keep an explicit way back to the
// same steps without ever applying a step's grants to a group or a solo message.
function useLiteralDraft() {
  if (plan) {
    assign.resume = {text:plan.text, key:reviewKey(plan), paired, participants:[...participants], access:new Map(assign.access)};
  }
  assign.off = true;
}
function resumeSteps() {
  const saved = assign.resume;
  if (!saved || saved.text !== $("#input").value.trim()) return;
  Teams.leaveDraft();
  closeModes();
  paired = saved.paired;
  participants = saved.participants;
  if (paired === "checking" && !hasGroup("worktree")) paired = false;
  assign.resume = null;
  assign.off = false;
  assign.access = saved.access;
  if (reviewKey(addressedDraft(saved.text)) !== saved.key) assign.access.clear();
  draftApproval = null;
  if (paired === "checking") selectWorktrees(false, participants);
  else renderComposer();
  $("#input").focus();
}
function memberChoices() {
  if (plan || groupDraft?.address || !["analysis", "worktree", "nogit"].includes(paired)) return [];
  return eligible(paired === "analysis" ? "analysis" : "worktree");
}
function toggleMember(member) {
  if (!memberChoices().includes(member)) return;
  draftApproval = null;
  participants = participants.includes(member) ? participants.filter(k => k !== member) :
    [...participants.filter(k => participantType(k) !== participantType(member)), member];
  renderComposer();
}
function renderMemberPicker() {
  const picker = $("#memberPicker");
  const choices = $("#modeBtn").hidden ? [] : memberChoices();
  picker.hidden = !choices.length;
  const key = JSON.stringify(choices.map(a => [a, aname(a), awayOf(a)]));
  if (picker.dataset.key !== key) {
    picker.dataset.key = key;
    picker.innerHTML = '<div class="member-count"><span role="status"></span><span>點角色回到單人</span></div>' + choices.map(a =>
      `<button type="button" data-participant="${esc(a)}">${CHK_SVG}<span class="no-i18n">${esc(aname(a))}</span>${awayOf(a)}</button>`).join("");
  }
  if (picker.hidden) return;
  const count = choices.filter(a => participants.includes(a)).length;
  const status = picker.querySelector("[role=status]");
  const label = count < 2 ? `還要選 ${2 - count} 位` : `已選 ${count} 位`;
  if (status.textContent !== I18N.t(label)) status.textContent = label;
  status.classList.toggle("needed", count < 2);
  for (const b of picker.querySelectorAll("button")) b.setAttribute("aria-pressed", participants.includes(b.dataset.participant));
}
$("#memberPicker").onclick = e => toggleMember(e.target.closest("button")?.dataset.participant);
$("#memberPicker").onkeydown = e => {
  if (e.key === "Escape") { e.preventDefault(); $("#modeBtn").focus(); return; }
  const buttons = [...e.currentTarget.querySelectorAll("button")];
  const delta = {ArrowRight:1, ArrowDown:1, ArrowLeft:-1, ArrowUp:-1}[e.key];
  if (delta && buttons.length) {
    e.preventDefault();
    buttons[(buttons.indexOf(e.target) + delta + buttons.length) % buttons.length].focus();
  }
};
function renderModes() {
  const menu = $("#modeMenu"), now = ["analysis", "team"].includes(paired) ? paired : paired ? "worktree" : "one";
  const checked = plan ? "team" : groupDraft?.mode === "analysis" ? "analysis" : now;
  const available = memberChoices();
  const checking = checkingGroups === cur?.id;
  const needsUpdate = onHost() && !groupRevision && ORDER.some(a => stateOf(a) === "ok");
  const reason = hostUpdating ? "正在更新遠端電腦，好了就能選。" : checking ? "正在檢查遠端夥伴…" : needsUpdate ? "另一台電腦需要更新，請按「重新連線」。"
    : onHost() && !groupRevision ? "無法確認遠端夥伴的狀態，請檢查連線。" : "";
  let html = MODES.map(([k, cls, name, about]) => {
    const can = k === now || (k === "team" ? !!plan || Teams.available() : hasGroup(k));
    const missing = k === "worktree" ? "現在沒有兩位以上能在這個資料夾各做一版。" : "要有兩位以上準備好的夥伴。";
    return `<button type="button" role="menuitemradio" class="${cls}" data-mode="${k}" aria-checked="${k === checked}"${can ? "" : " disabled"}>${CHK_SVG}<b>${name}</b>` +
      `<small>${plan && k === "team" ? "調整這次的接力分工。" : can ? about : reason || missing}</small></button>`;
  }).join("");
  if (available.length) html += '<button type="button" role="menuitem" data-pick-members aria-controls="memberPicker">調整成員</button>';
  if (plan && Teams.available()) html += '<button type="button" role="menuitem" data-team-settings>改用團隊設定</button>';
  if (assign.resume) html += '<button type="button" role="menuitem" data-resume-steps>恢復接力</button>';
  if (plan || groupDraft) {
    html += '<button type="button" role="menuitem" class="mode-one">回到一位回答</button>';
  }
  if (onHost() && (!hasGroup("analysis") || !hasGroup("worktree")) && !checking && !hostUpdating) {
    html += `<button type="button" role="menuitem" data-group-action="${needsUpdate ? "pair" : "check"}"><b>${needsUpdate ? "重新連線" : "再檢查一次"}</b></button>`;
  }
  if (menu._html === html && !menu.hidden) return;
  const active = menu.contains(document.activeElement) && document.activeElement.dataset;
  const focus = active?.pickMembers !== undefined ? "[data-pick-members]" : `[data-mode="${active?.mode}"]:enabled`;
  menu._html = html;
  menu.innerHTML = html;
  menu.hidden = false;
  floatBy(menu, $("#modeBtn"), true);
  (menu.querySelector(focus) || menu.querySelector("[aria-checked=true]:enabled") || menu.querySelector("button:enabled") || menu).focus({ focusVisible: false });
}
function openModes() {
  closeAgentPopover();
  $("#modeBtn").setAttribute("aria-expanded", "true");
  if (onHost() && (!hasGroup("analysis") || !hasGroup("worktree"))) checkGroups();
  else renderModes();
}
$("#modeBtn").onclick = () => ($("#modeMenu").hidden ? openModes() : closeModes());
$("#modeMenu").onclick = (e) => {
  const action = e.target.closest("[data-group-action]")?.dataset.groupAction;
  if (action === "check") return checkGroups();
  if (action === "pair") return repairHost();
  if (e.target.closest(".mode-one")) return solo(selected);
  if (e.target.closest("[data-pick-members]")) {
    closeModes();
    $("#memberPicker button")?.focus();
    return;
  }
  if (e.target.closest("[data-resume-steps]")) return resumeSteps();
  const b = e.target.closest("button[data-mode], [data-team-settings]");
  if (!b) return;
  const mode = b.dataset.mode;
  closeModes();
  if (plan && mode === "team") return reviewPlan();
  if (mode === "team" || b.hasAttribute("data-team-settings")) {
    if (plan) useLiteralDraft();
    paired = "team";
    draftApproval = null;
    participants = initialParticipants("analysis");
    renderComposer();
    closeSlash();
    return Teams.edit();
  }
  if (b.getAttribute("aria-checked") === "true" && !plan && !groupDraft?.address) return $("#input").focus();
  Teams.leaveDraft();
  let members = null;
  if (plan) {
    // Never silently add a recipient who wasn't in the relay.
    const choices = eligible(mode);
    members = [...new Set(plan.steps.map(s => s.agent))].filter(a => choices.includes(a));
    useLiteralDraft();
  } else if (paired === "team" && Assign.parse($("#input").value.trim(), handleNames()).steps) {
    useLiteralDraft();
  }
  assign.access.clear();
  draftApproval = null;
  if (mode === "worktree") { paired = false; return selectWorktrees(false, members); }
  paired = "analysis";
  participants = members || initialParticipants("analysis");
  if (participants.length) selected = participants[0];
  renderComposer(); $("#input").focus(); closeSlash();
};
$("#modeMenu").onkeydown = (e) => {
  const items = [...$("#modeMenu").querySelectorAll("button:not(:disabled)")], i = items.indexOf(document.activeElement);
  if (items.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) { e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus(); }
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeModes(true); }
  if (e.key === "Tab") closeModes(true);
};

/* put a floating card next to the thing it is about, above it when there is room */
function floatBy(el, at, end) {
  const r = at.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
  el.style.left = Math.max(10, Math.min(innerWidth - w - 10, end ? r.right - w : r.left + (r.width - w) / 2)) + "px";
  el.style.top = (r.top - h - 8 > 8 ? r.top - h - 8 : Math.max(8, Math.min(innerHeight - h - 8, r.bottom + 8))) + "px";
}

const DIRECT = "會直接執行指令，不會先問你";
// What this folder's companions do before they act. The same names appear beside the message box and in settings.
const POLICY_NAMES = {manual: "一律詢問", auto: "自動", allow: "一律同意"};
// Behind ? on the companion's card and in settings.
const POLICY_WHY = {
  manual: "要權限時會在對話裡跳出卡片，你同意了才繼續。它本來就能做的小事不會問。",
  auto: "常見的事直接做，少見的才跳出卡片問你。",
  allow: "自動同意請求，辨識出高風險時才會問你。",
};
/* The folder's setting as a run feels it: a run keeps the setting it started with, and asks again once that changes. */
function policyFor(run, info) {
  if (!cur || !chatPolicy || !info) return "";
  const scope = info.mode === "ssh_interactive" && info.remote_revision && info.target === chatPolicy.ssh?.target
    ? chatPolicy.ssh : info.mode === "interactive" && !onHost() ? chatPolicy : null;
  if (!scope) return "";
  return run && run.auto_revision !== chatPolicy.revision ? "manual" : scope.mode;
}
// The paired computer goes by the name the person gave it. An address only shows for a computer that is no longer paired.
const hostLabel = (target) => (target && target !== HOST_SSH ? target : HN);
const onPlace = (target) => `<span>${esc(at(hostLabel(target)))}</span>`;
const TICK_ICON = '<path d="M5 8l2 2 4-4"/><circle cx="8" cy="8" r="6"/>';
const WARN_ICON = '<path d="M7 2.7a1.15 1.15 0 0 1 2 0l5.3 9.2a1.15 1.15 0 0 1-1 1.7H2.7a1.15 1.15 0 0 1-1-1.7zM8 6v3m0 2v.2"/>';
/* The other computer that anyone in this folder works on, if any. */
const askTarget = (who = ORDER) => (onHost() ? HOST_SSH : who.includes("hermes") && AG.hermes?.approval?.mode === "ssh_interactive" ? AG.hermes.approval.target : "");
/* How this companion asks before it acts. In the message box (short) only the label shows, and the reason waits behind ?
   Away from the chat (apart), the reason also says the setting belongs to the open folder. */
function approvalNotice(info, {agent, name, detail, policy, short, apart, aside} = {}) {
  if (!info || info.mode === "parallel") return "";
  const {mode, group} = info, warn = ["legacy_hermes", "custom_cli", "ssh", "ssh_unavailable"].includes(mode);
  // The top of the chat already says so when the folder itself is on the other computer.
  const place = info.target && !(short && onHost()) ? hostLabel(info.target) : "";
  const profile = info.route?.profile !== "default" && info.route?.profile;
  const who = [name, place, profile].filter(Boolean).map((part) => `<span${part === place ? "" : ' class="no-i18n"'}>${esc(part)}</span> · `).join("");
  const team = mode === "team" && Teams.hasWriter();
  const ruled = team ? Teams.ask() : POLICY_NAMES[policy] ? policy : "";
  let label = "會先問你", why = "", note = "";
  if (mode === "interactive" || mode === "ssh_interactive") {
    if (ruled) { label = POLICY_NAMES[ruled]; if (!short) why = (apart ? "目前資料夾的設定。" : "") + POLICY_WHY[ruled]; }
    else why = short ? "有些小動作它會直接做，不會每次都問。" : "對話裡會出現卡片，按了同意才會繼續。";
    if (info.route?.scratch_id) note = "這個資料夾沒有同步過去，會在那台電腦的暫存資料夾做。";
  } else if (mode === "team") {
    label = ruled ? POLICY_NAMES[ruled] : "大家只看不改";
    if (ruled) note = "有改檔權限的成員會直接改原檔";
  } else if (group === "analysis") label = "大家只看不改";
  else if (mode === "worktree" || group === "worktree") label = "每位動手前都會先問你";
  else if (mode === "direct" || group === "direct") label = "動手的那位會先問你";
  else if (mode === "ssh_unavailable") {
    label = "現在連不上";
    if (hostUpdating) note = "正在更新另一台電腦，請等一下。";
  } else if (mode === "legacy_handoff") {
    label = "接手前會先問你";
    why = "同意後，這個版本的 Hermes 會直接執行指令，不再逐一問你。";
  } else {
    label = '<i class="long">會直接執行指令，</i>不會先問你';
    why = {legacy_hermes: "這個版本的 Hermes 沒有辦法在這裡擋下來。", custom_cli: "自己加的夥伴照它原本的設定做事，可能直接改檔案。"}[mode]
      || "在另一台電腦上工作時沒有同意卡片，可能直接改檔案。";
  }
  if (detail) why = detail;
  // Beside the message box, a warning keeps its reason one tap away. In settings it is always in sight.
  if (warn && !short) { note ||= why; why = ""; }
  const text = (ruled
    ? `<button type="button" class="ask" data-remote="${mode === "ssh_interactive"}"${team ? " data-team" : ""} aria-haspopup="menu" aria-controls="askMenu" aria-expanded="false" title="要不要先問你">${label}${DOWN_SVG}</button>`
    : `<strong>${label}</strong>`) + (why ? explain(why) : "");
  const loose = ruled && ruled !== "manual" ? " " + ruled : "";  // auto or allow: it may act without asking
  if (aside) note = aside;  // short enough to stay on the same line as the switch
  return `<div class="approval-mode${!aside && (mode === "team" || note || (who && info.target)) ? " own-line" : ""}${aside ? " with-aside" : ""}${loose}" data-mode="${esc(mode)}">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true">${warn || mode === "legacy_handoff" || loose === " allow" ? WARN_ICON : TICK_ICON}</svg>
    <div>${who}${text}${note ? ` <span class="why">${note}</span>` : ""}</div></div>`;
}

// Resolve @Hermes exactly as send() does, including a selected local instance.
function draftAgent(handle) {
  if (!handle) return selected;
  if (handle.agent !== "hermes" || handle.nickname) return handle.agent;
  if (AG[selected]?.instance) return selected;
  if (ORDER.includes("hermes")) return "hermes";
  const available = ORDER.filter(a => AG[a]?.instance && AG[a].state === "ok");
  return available.length === 1 ? available[0] : "";
}

// Keep the original destination across catalog refreshes, even if a former
// @nickname now parses as ordinary text or points to a different instance.
let draftApproval = null;
const recipientChanged = "收件的夥伴變了，請重新選一位，或改開頭的 @名字。";
const modeChanged = "這位夥伴問你的方式變了，看一下旁邊的提示再送出。";
// What the user decided about the names in this draft. Emptying the box forgets it.
const newAssign = () => ({off: false, plain: new Set(), access: new Map()});
let assign = newAssign();
let plan = null;  // the draft in the box, when it gives several companions their own part
let groupDraft = null;  // the actual parallel recipients, including a leading @ list
const MAX_STEPS = 8;  // same as server/agentroom.py
function recipientApproval(agent, key) {
  const profile = agent === "hermes" && AG.hermes.profiles?.find(p => p.nickname_key === key);
  return profile?.approval || AG[agent]?.approval;
}

function draftTarget(draft) {
  if (draft.steps) {
    const all = (field) => draft.steps.map(s => s[field] || "").join("\n");
    return {agent: all("agent"), key: all("key"), name: all("called"), group: "steps", mode: all("mode"), remoteRevision: all("revision")};
  }
  if (draft.mode) {
    // Keep the address bound while the repository check is in progress.
    const group = ["checking", "nogit"].includes(draft.mode) ? "worktree" : draft.mode;
    return {agent: draft.agents.join(","), key: draft.mentionKey, name: draft.address,
      group, writer: group === "direct" ? directWriter : undefined, remoteRevision: onHost() ? groupRevision : undefined};
  }
  const agent = draftAgent(draft.handle);
  const key = draft.handle?.nicknameKey || AG[agent]?.nickname_key || agent;
  const info = recipientApproval(agent, key);
  return {agent, key, name: draft.handle?.name || "", mode: info?.mode, remoteRevision: info?.remote_revision};
}

function changedRecipient(target) {
  return draftApproval && draftApproval.pid === cur?.id &&
    (draftApproval.agent !== target.agent || draftApproval.key !== target.key ||
      draftApproval.name !== target.name || draftApproval.group !== target.group ||
      draftApproval.writer !== target.writer);
}

// The same text can parse differently after a refresh. Only accept another
// address when its @names were actually added, removed or edited by the user.
function addressEdited(text) {
  const names = [...handleNames(), ...draftApproval.names.map(name => ({name}))];
  return Assign.shape(text, names) !== Assign.shape(draftApproval.text, names);
}

function renderApprovalHint(draft, running) {
  const node = $("#approvalHint");
  const target = draftTarget(draft);
  const recipient = target.agent;
  const text = $("#input").value.trim();
  // Manual groups can also have an explicit @address overriding the pills.
  // Only user selections may reset that binding, never a catalog refresh.
  if (!cur || (!text && !pending.length)) {
    draftApproval = null;
  } else if (draftApproval?.pid !== cur.id || addressEdited(text)) {
    draftApproval = {pid: cur.id, text, names: handleNames().map(n => n.name), revision: chatPolicy?.revision,
      task: LiveTask.binding(), ...target};
  } else {
    // Editing a granted job revokes its write access. Keep all recipient and
    // policy checks intact, including changes to other steps on a remote host.
    if (draft.steps && draftApproval.group === "steps" && (draftApproval.text !== text || draftApproval.recheckSteps) && !changedRecipient(target)) {
      const modes = draftApproval.mode.split("\n"), revisions = draftApproval.remoteRevision.split("\n");
      draft.steps.forEach((step, i) => {
        if (step.access === "read" && modes[i] !== "readonly") {
          modes[i] = "readonly";
          revisions[i] = step.revision || "";
        }
      });
      delete draftApproval.recheckSteps;
      draftApproval.mode = modes.join("\n");
      draftApproval.remoteRevision = revisions.join("\n");
    }
    draftApproval.text = text;
  }
  const agent = running?.agent || recipient;
  const info = running ? running.approval : recipientApproval(agent, target.key);
  const name = running ? (speakerId(running) === selected ? "" : speaker(running)) : draft.handle?.nickname || (agent !== selected ? aname(agent) : "");
  let html = "";
  if (!hostOffline(cur)) {
    if (draft.mode === "team" && (Teams.current() || !onHost() || groupRevision)) {
      // Team members have task-specific grants. The solo shortcut does not apply.
      html = approvalNotice({mode: "team"}, {short: true});
    } else if (!running && (draft.steps || (draft.mode === "analysis" && (!onHost() || groupRevision)))) {
      // renderPlan() says how each of them asks. The folder's setting stays in reach here too.
      html = approvalNotice(onHost() ? {mode: "ssh_interactive", target: HOST_SSH} : {mode: "interactive"},
        {policy: onHost() ? chatPolicy?.ssh?.mode : chatPolicy?.mode, short: true, aside: draft.mode && "大家只看不改"});
    } else if (!running && draft.mode) {
      if (onHost()) {
        html = approvalNotice({mode: groupRevision ? "ssh_group" : "ssh_unavailable", group: groupRevision && target.group, target: HOST_SSH}, {short: true});
      } else if (["worktree", "direct"].includes(draft.mode)) {
        html = approvalNotice({mode: draft.mode}, {short: true});
      }
    } else if (!running?.analysis && (running || ORDER.includes(agent))) {
      html = approvalNotice(info, {agent, name, policy: policyFor(running, info), short: true});
    }
    if (!running && changedRecipient(target)) html += '<div class="approval-mode changed">' + recipientChanged + '</div>';
    else if (!running && draftApproval && draftApproval.revision !== chatPolicy?.revision) {
      html += '<div class="approval-mode changed policy-change">' + policyChanged + '</div>';
    }
    if (!running && !hostUpdating && html.includes('data-mode="ssh_unavailable"')) html += helpButtons(["check", "pair"]);
  }
  const stuck = running || draft.mode || draft.steps ? "" : wayOut(agent);
  if (stuck) html = stuck + (changedRecipient(target) ? '<div class="approval-mode changed">' + recipientChanged + '</div>' : "");
  // Avoid repeating the live-region announcement on every keystroke.
  if (node._notice === html) return;
  node._notice = html;
  node.hidden = !html;
  node.innerHTML = html;
}

/* Who does what, in order, and who may change files. Shown before anything is sent. */
const askText = {interactive: "會先問你", ssh_interactive: "會先問你", legacy_handoff: "接手前會先問你"};
const policyAsks = {auto: "一般的事不問你", allow: "偵測到風險才問你"};
const assignBox = $("#assignBox");
let reviewing = null, editingSteps = null;
function planRights(steps) {
  const writes = steps.flatMap((s, i) => s.access === "write" ? [i + 1] : []);
  return writes.length ? `第 ${writes.join("、")} 步可直接修改原檔` : "大家只看不改";
}
function reviewKey(draft) {
  if (!cur || !draft?.steps || runs.length || LiveTask.lead() || hostOffline(cur)) return null;
  return JSON.stringify([cur.id, draft, chatPolicy?.revision, pending.map(p => [p.id, p.status]), LivePlan.backup()]);
}
function reviewPlan() {
  if (!plan || changedRecipient(draftTarget(plan))) return toast(recipientChanged);
  editingSteps = null;
  $("#assignResetHint").hidden = true;
  $("#assignAdjust").textContent = "調整分工";
  $("#assignEdit").textContent = "返回編輯";
  $("#assignConfirm").textContent = "確認分派";
  reviewing = reviewKey(plan);
  if (!reviewing) return;
  let automatic = plan.steps[0].access !== "read";
  const rows = plan.steps.map((s, i) => {
    const remote = !!s.revision;
    if (i && remote !== !!plan.steps[i-1].revision) automatic = false;
    const own = automatic && (s.mode === "ssh_interactive" || s.mode === "interactive")
      ? policyAsks[remote ? chatPolicy?.ssh?.mode : chatPolicy?.mode] : "";
    const how = s.error ? `<small class="bad">${esc(s.error)}</small>` : s.access === "read" ? ""
      : `<small${askText[s.mode] && !own ? "" : ' class="bad"'}>${own || askText[s.mode] || DIRECT}</small>`;
    return `<li style="--c:${color(s.agent)}"><span class="tiny">${portrait(s.agent)}</span>
      <div class="job"><b class="no-i18n" id="stepName${i}">${i+1}. ${esc(s.name)}</b>${awayOf(s.agent)}
      <span class="no-i18n">${esc(s.text)}</span>${how}</div>
      <select class="access" aria-labelledby="stepName${i}" data-step="${i}">
        <option value="read">只看</option><option value="write"${s.access === "write" ? " selected" : ""}>可改原檔</option>
      </select></li>`;
  }).join("");
  $("#assignSteps").innerHTML = (plan.context ? `<p class="shared"><span>大家都會看到：</span><span class="no-i18n">${esc(plan.context)}</span></p>` : "") +
    `<ol>${rows}</ol>`;
  $("#assignCount").textContent = I18N.t(`共 ${plan.steps.length} 步`);
  $("#assignRights").textContent = I18N.t(planRights(plan.steps));
  $("#assignConfirm").disabled = !!planIssue(plan);
  if (!assignBox.open) {
    assignBox.showModal();
    $("#assignSteps").scrollTop = 0;
  }
}
// Keep the card edits separate until they round-trip through the same @ parser
// as the composer. A newly typed mention must never silently add a recipient.
function cardJob(row) {
  return {called: row.querySelector(".step-owner").value, text: row.querySelector(".step-task").value.trim()};
}
// Grants in the editor belong to one row and the exact job at the time of consent.
// Leave the original draft untouched until the user applies the edits.
function stageAccess(row) {
  const access = row.querySelector(".access");
  if (access.value === "write") editingSteps.grants.set(row, JSON.stringify(cardJob(row)));
  else editingSteps.grants.delete(row);
}
function showEditorRights() {
  const rows = [...$("#assignSteps").querySelectorAll("li")];
  $("#assignRights").textContent = I18N.t(planRights(rows.map(row => ({access: row.querySelector(".access").value}))));
}
function editSteps() {
  if (!reviewing || reviewing !== reviewKey(plan)) return;
  const candidates = mentionItems().map(x => x.insert);
  const names = handleNames(), addresses = Assign.parse(plan.text, names, assign.plain).known;
  editingSteps = {names: JSON.stringify(names), grants: new Map()};
  $("#assignSteps").querySelectorAll("li").forEach((li, i) => {
    const step = plan.steps[i], job = li.querySelector(".job");
    const called = plan.text.slice(addresses[i].at + 1, addresses[i].end);
    const owners = [called, ...candidates.filter(n => n.toLowerCase() !== called.toLowerCase())];
    job.innerHTML = `<select class="step-owner no-i18n" aria-label="${esc(I18N.t("負責人"))} ${i+1}">` +
      owners.map(n => `<option>${esc(n)}</option>`).join("") +
      `</select><textarea class="step-task" rows="2" aria-label="${esc(I18N.t("工作內容"))} ${i+1}"></textarea>`;
    job.querySelector("textarea").value = step.text;
    const access = li.querySelector(".access");
    stageAccess(li);
    access.removeAttribute("aria-labelledby");
    access.setAttribute("aria-label", I18N.t("檔案權限") + " " + (i+1));
  });
  $("#assignAdjust").textContent = "取消調整";
  $("#assignConfirm").textContent = "完成調整";
  $("#assignConfirm").disabled = false;
  $("#assignResetHint").hidden = false;
  showEditorRights();
  $("#assignSteps .step-owner")?.focus();
}
function saveSteps() {
  if (!editingSteps || reviewing !== reviewKey(addressedDraft($("#input").value.trim())) ||
      editingSteps.names !== JSON.stringify(handleNames())) {
    assignBox.close();
    toast("分工已變更，請確認新的步驟再送出。");
    return false;
  }
  const rows = [...$("#assignSteps").querySelectorAll("li")];
  const tasks = rows.map(cardJob);
  const raw = [plan.context, ...tasks.map(t => `@${t.called} ${t.text}`)].filter(Boolean).join("\n");
  const next = addressedDraft(raw);
  const invalid = tasks.findIndex((t,i) => {
    const text = Assign.trimSeparators(t.text);
    return !text || t.called.toLowerCase() !== next.steps?.[i]?.called.toLowerCase() || text !== next.steps?.[i]?.text;
  });
  if (invalid >= 0 || next.unknown?.length || next.steps?.length !== tasks.length || next.context !== plan.context) {
    const field = rows[Math.max(0, invalid)].querySelector("textarea");
    field.focus();
    $("#assignRights").textContent = !field.value.trim() ? "請補上工作內容。" : "分工格式有變，請檢查工作內容或回原文編輯。";
    return false;
  }
  for (const step of plan.steps) assign.access.delete(step.slot);
  rows.forEach((row, i) => {
    if (editingSteps.grants.get(row) === JSON.stringify(tasks[i])) assign.access.set(next.steps[i].slot, "write");
  });
  if (next.steps.some((step, i) => (assign.access.get(step.slot) || "read") !== plan.steps[i].access)) draftApproval = null;
  if (tasks.some((t,i) => t.text !== plan.steps[i].text || t.called.toLowerCase() !== plan.steps[i].called.toLowerCase())) $("#input").value = raw;
  reviewing = editingSteps = null;
  autosize();
  return true;
}
$("#assignAdjust").onclick = () => {
  if (!editingSteps) return editSteps();
  reviewPlan();
  $("#assignAdjust").focus();
};
$("#assignSteps").oninput = e => {
  if (!editingSteps) return;
  const li = e.target.closest("li");
  if (!e.target.matches(".access")) li.querySelector(".access").value = "read";
  stageAccess(li);
  showEditorRights();
  if (e.target.matches(".step-owner")) {
    const owner = handleNames().find(n => n.name.toLowerCase() === e.target.value.toLowerCase());
    if (owner) li.querySelector(".tiny").innerHTML = portrait(draftAgent(owner), "ok");
  }
};
$("#assignSteps").onchange = e => {
  if (editingSteps) return;
  const step = e.target.dataset.step;
  if (step === undefined || !reviewing || reviewing !== reviewKey(plan)) return;
  assign.access.set(plan.steps[step].slot, e.target.value);
  reviewing = null;
  draftApproval = null;
  renderComposer();
  reviewPlan();
  $("#assignSteps").querySelector(`[data-step="${step}"]`)?.focus();
};
assignBox.onclose = () => {
  if (assignBox.open) return;
  reviewing = editingSteps = null;
  $("#assignSteps").replaceChildren();
};
$("#assignEdit").onclick = () => {
  if (editingSteps && !saveSteps()) return;
  assignBox.close();
  $("#input").focus();
};
$("#assignConfirm").onclick = () => {
  if (!assignBox.open || !reviewing) return;
  if (editingSteps) {
    if (saveSteps()) { reviewPlan(); $("#assignAdjust").focus(); }
    return;
  }
  assignBox.close();
  send(reviewing);
};
function renderPlan(draft) {
  if (assignBox.open && reviewing && reviewing !== reviewKey(draft)) {
    assignBox.close();
    toast("分工已變更，請確認新的步驟再送出。");
  }
  const node = $("#plan");
  let html = "";
  if ((draft.steps || draft.unknown?.length) && !runs.length && !hostOffline(cur)) {
    const used = draft.steps?.map(s => s.agent) || draft.known.map(x => x.name.agent);
    const free = mentionItems().filter(m => !used.includes(m.agent)).slice(0, 3);
    const unknown = draft.unknown.map((x, i) => {
      const give = free.map(m => `<button type="button" data-unknown="${i}" data-name="${esc(m.insert)}">交給 <span class="no-i18n">${esc(m.insert)}</span></button>`).join("");
      return `<div class="lost"><span>${x.word ? `沒有夥伴叫 <b class="no-i18n">@${esc(x.word.slice(0, 24))}</b>` : "有一個 @ 後面還沒有名字"}</span>${give}<button type="button" data-unknown="${i}">當成一般文字</button></div>`;
    }).join("");
    html = unknown;
    if (draft.steps) {
      const path = draft.steps.map(s=>esc(s.name)).join(" → ");
      const issue = draft.unknown.length ? "" : planIssue(draft);
      html += `<div class="rule"><div class="route"><b class="no-i18n">${path}</b>
        <span class="${issue ? "bad" : ""}">${esc(issue || planRights(draft.steps))}</span></div>
        <button type="button" data-review aria-haspopup="dialog"${draft.unknown.length ? " disabled" : ""}>調整分工</button>
        <button type="button" data-off>${paired === "analysis" ? "回到一起討論" : paired === "direct" ? "回到原模式" : paired ? "回到各做一版" : "不要分派"}</button></div>`;
    }
  } else if (draft.note && !runs.length && !sl.mention) {
    html = `<p class="rule"><span>${draft.note}</span>${draft.canUndo ? '<button type="button" data-off>不要點名</button>' : ""}</p>`;
  }
  if (node._html === html) return;
  const scroll = node.scrollTop;
  const hadUnknown = !!node.querySelector(".lost");
  node._html = html;
  node.hidden = !html;
  node.innerHTML = html;
  const lost = node.querySelector(".lost");
  if (lost && !hadUnknown) node.scrollTop = lost.offsetTop - node.offsetTop;
  else node.scrollTop = !lost && hadUnknown ? 0 : scroll;
}
$("#plan").onclick = (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const inp = $("#input");
  if (b.hasAttribute("data-review")) {
    reviewPlan();
    if (assignBox.open) editSteps();
    return;
  }
  if (b.hasAttribute("data-off")) useLiteralDraft();
  else {
    const lost = addressedDraft(inp.value.trim()).unknown?.[b.dataset.unknown];
    if (!lost) return;
    if (b.dataset.name) {
      const at = inp.value.length - inp.value.trimStart().length + lost.at + 1;
      // Replace an unfinished name, but keep a job typed immediately after a bare @.
      const replace = b.dataset.name.toLowerCase().startsWith(lost.word.toLowerCase());
      inp.value = inp.value.slice(0, at) + b.dataset.name + " " + inp.value.slice(at + (replace ? lost.word.length : 0)).trimStart();
    } else assign.plain.add(lost.word);
  }
  draftApproval = null;
  autosize();
  inp.focus();
};

function renderRunStatus() {
  const nav = $("#approvalQueue");
  const waiting = runs.filter(r => r.analysis && awaitingApproval(r));
  if (runs.length) {
    const active = runs.filter(r => !awaitingApproval(r));
    $("#input").placeholder = active.length ? `${active.map(speaker).join("、")} 正在忙…`
      : `${runs.map(speaker).join("、")} 在等你決定…`;
    if (runs[0].analysis) {
      $("#sendBtn").textContent = !active.length ? "在等你決定"
        : active.some(r => r.worktree || r.direct_writer) ? "改檔中" : "分析中";
    }
  }
  const html = waiting.length ? `<strong>${waiting.length} 位在等你決定</strong>` +
    waiting.map(r => `<button type="button" data-run="${esc(r.run_id)}" style="--c:${color(speakerId(r))}"><span class="tiny">${portrait(speakerId(r))}</span><span class="no-i18n">${esc(speaker(r))}</span></button>`).join("") : "";
  if (nav._notice === html) return;
  nav._notice = html;
  nav.hidden = !html;
  nav.innerHTML = html;
}

$("#approvalQueue").onclick = e => showApproval(e.target.closest("button")?.dataset.run);
// Sending always comes back to the newest message, wherever the reader was.
function toLatest() {
  const box = $("#msgs");
  box.scrollTop = box.scrollHeight;
}
function showApproval(rid) {
  const card = rid && document.getElementById("live-" + rid)?.querySelector(".approval");
  if (card) {
    card.focus({preventScroll: true});
    card.scrollIntoView({block: "center"});
  }
}

/* A guess at the next message, as grey text in the empty box. Tab or a tap takes it. Nothing is sent by itself. */
let nextPrompt = null;
const guessShown = () => !!nextPrompt && nextPrompt.after === msgs.at(-1)?.id && composerEmpty() && !runs.length
  && !LiveTask.lead() && !Teams.current() && !paired && !hostOffline(cur);
function renderGuess() {
  const on = guessShown(), input = $("#input");
  for (const mark of ["guess", "no-i18n"]) input.classList.toggle(mark, on);  // their own words, not a label
  if (on) input.placeholder = nextPrompt.text;
  $("#guessBtn").hidden = !on;
}
function takeGuess() {
  const input = $("#input");
  input.value = nextPrompt.text;
  nextPrompt = null;
  input.focus();
  input.dispatchEvent(new Event("input", {bubbles: true}));
}
$("#guessBtn").onclick = () => { if (guessShown()) takeGuess(); };

function renderComposer() {
  LiveTask.follow();
  const written = $("#input").value.trim();
  if (!written) assign = newAssign();
  if (assign.resume && assign.resume.text !== written) assign.resume = null;
  Teams.discardOtherDraft(written);
  const draft = addressedDraft(written);
  plan = draft.steps ? draft : null;
  groupDraft = draft.mode ? draft : null;
  for (const slot of assign.access.keys()) {
    if (!plan?.steps.some(s => s.slot === slot)) assign.access.delete(slot);
  }
  renderSwitch();
  renderMemberPicker();
  renderRunStatus();
  Teams.update();
  const restore = $("#restoreDraft");
  restore.hidden = !failedDrafts.some(d => d.pid === cur?.id);
  if (!restore.hidden) {
    restore.disabled = !composerEmpty();
    restore.textContent = restore.disabled ? "輸入框清空後，可以還原沒送出的草稿" : "還原未送出的草稿";
  }
  // Questions get their own block above the desk. A plain note goes on the line under the box, where nothing moves.
  const ask = !plan && paired === "nogit", hint = $("#worktreeHint"), note = $("#deskNote");
  hint.hidden = !ask;
  hint.textContent = ask ? repoHint : "";
  note.hidden = !!plan || ask || !paired || paired === "team" || paired === "analysis" || !!runs.length;
  note.textContent = note.hidden ? "" : repoHint;
  if (ask) {
    hint.insertAdjacentHTML("beforeend", explain("只會存在這個資料夾裡，不會上傳。") + "<br>");
    const choices = [["存一份，開始", () => {
      if (confirm("要把目前的檔案存成第一份 Git 紀錄嗎？只會存在這個資料夾裡，不會上傳。")) selectWorktrees(true);
    }], ...draft.agents.filter(a => validGroup("direct", draft.agents, a)).map(a => ["只讓 " + aname(a) + " 動手", () => {
      draftApproval = null;
      paired = "direct"; directWriter = a; repoHint = aname(a) + " 會直接改你的檔案，其他人只看。"; renderComposer();
    }])];
    for (const [label, click] of choices) {
      const b = document.createElement("button"); b.type = "button"; b.textContent = label; b.onclick = click; hint.append(b);
    }
  }
  const btn = $("#sendBtn");
  const running = runs[0];
  renderApprovalHint(draft, running);
  renderPlan(draft);
  if (Teams.current() || (paired === "team" && !running)) {
    btn.classList.remove("stop");
    btn.disabled = !written && !(Teams.current() && pending.length) || hostOffline(cur);
    btn.title = btn.textContent = "送出團隊任務";
  } else if (running?.analysis) {
    btn.classList.remove("stop"); btn.disabled = true;
  } else if (running) { btn.textContent = running.step ? "停止這次分派" : running.hops ? "停止整條交接" : "停止 " + speaker(running); btn.title = btn.textContent; btn.classList.add("stop"); btn.disabled = false; }
  else {
    const issue = planIssue(draft);
    const invalid = draft.mode && !validGroup(draft.mode, draft.agents, directWriter);
    btn.textContent = plan ? "檢查分派" : "送出"; btn.classList.remove("stop");
    btn.disabled = !!issue || invalid || !selected || hostOffline(cur) || (!draft.text && !pending.some(p => p.status === "ok"));
    btn.title = issue || (plan ? "檢查分派" : paired === "nogit" ? "先按「存一份，開始」。" : invalid ? "要選兩到四位準備好的夥伴。" : "Enter 送出，Shift+Enter 換行");
  }
  LiveTask.render(draft);
  renderGuess();
}

/* ------------------------------------------------------------ attachments */
function renderPending() {
  const el = $("#pending");
  el.hidden = !pending.length;
  el.innerHTML = pending.map((p) => {
    const src = p.url || (p.kind === "image" && p.path ? fileURL(p.path, p.pid) : "");
    const inner = src ? `<img src="${esc(src)}" alt="">` : `<b>${esc(extOf(p.name))}</b><span>${esc(p.name)}</span>`;
    const tip = p.status === "err" ? `${p.name}：${p.err}` : p.status === "up" ? `${p.name}（上傳中）` : `${p.name} · ${kb(p.size)}`;
    return `<div class="pend${src ? "" : " file"}${p.status === "up" ? " up" : ""}${p.status === "err" ? " bad" : ""}" data-id="${p.id}" title="${esc(tip)}">${inner}<button class="rm" aria-label="移除">×</button></div>`;
  }).join("");
}

function clearPending() {
  pending.forEach((p) => p.url && URL.revokeObjectURL(p.url));
  pending = [];
  renderPending();
}

function addFiles(list) {
  if (!cur) return;
  const stamp = new Date().toTimeString().slice(0, 8).replace(/:/g, "");
  for (const f of Array.from(list || [])) {
    if (f.size > MAX_FILE) { toast(`${f.name} 太大了（上限 40 MB）`); continue; }
    const pasted = !f.name || /^image\.(png|jpe?g|gif|tiff?)$/i.test(f.name);
    const name = pasted ? `貼上的圖片-${stamp}.${(f.type.split("/")[1] || "png").replace("jpeg", "jpg")}` : f.name;
    const isImg = /^image\//.test(f.type) || /\.(png|jpe?g|gif|webp|heic|heif|tiff?|bmp)$/i.test(name);
    const p = { id: Math.random().toString(36).slice(2), pid: cur.id, name, size: f.size, kind: isImg ? "image" : "file", status: "up",
                url: /^image\/(png|jpeg|gif|webp)$/.test(f.type) ? URL.createObjectURL(f) : null };
    pending.push(p);
    upload(p, f);
  }
  renderPending(); renderComposer();
}

async function upload(p, f) {
  try {
    const r = await fetch(`/api/projects/${p.pid}/files`, {
      method: "POST", body: f,
      headers: { "X-AgentRoom-Token": TOKEN, "X-File-Name": encodeURIComponent(p.name), "Content-Type": f.type || "application/octet-stream" },
    });
    let j = {};
    try { j = await r.json(); } catch (e) {}
    if (!r.ok || !j.file) throw new Error(j.error || r.statusText || "上傳失敗");
    Object.assign(p, { status: "ok", path: j.file.path, kind: j.file.kind, size: j.file.size, name: j.file.name });
  } catch (e) {
    p.status = "err"; p.err = e.message || "上傳失敗";
    if (pending.includes(p)) toast(`${p.name} 沒有附上：${p.err}`);
  }
  if (pending.includes(p)) { renderPending(); renderComposer(); }
}

function zoom(src) {
  const lb = $("#lightbox");
  lb.querySelector("img").src = src;
  lb.hidden = false;
}

function pick(a) {
  if (!ORDER.includes(a) || Teams.current()) return;
  Teams.leaveDraft();
  draftApproval = null;
  paired = false;
  selected = a;
  store.set("agent", a);
  if (AG[a].instance) store.set("hermesName", AG[a].name);
  document.querySelectorAll("[data-pick-hermes]").forEach(btn => {
    btn.setAttribute("aria-pressed", String(btn.dataset.pickHermes === a));
  });
  renderComposer();
  $("#input").focus();
  if (sl.open) updateSlash();
}

function renderProjects() {
  const nav = $("#projects");
  const html = projects.map((p) => {
    const elsewhere = cur?.id !== p.id, asks = elsewhere && p.waiting;
    const state = asks ? `，${aname(asks)} 在等你決定` : p.running ? `，${aname(p.running)} 正在忙` : "";
    const away = p.host === "host" ? `<em class="host">${esc(HN)}</em>` : "";
    return `<div class="proj${cur && cur.id === p.id ? " on" : ""}${p.exists === false ? " missing" : ""}" data-id="${p.id}" role="button" tabindex="0"` +
      ` aria-current="${!!(cur && cur.id === p.id)}" title="${esc(tilde(p.path) + (p.exists === false ? "（找不到這個資料夾）" : "") + state)}">` +
      `<div class="n"><b>${esc(p.name)}</b>${asks ? "<small>等你決定</small>" : ""}</div>${away}` +
      (elsewhere && (asks || p.running) ? `<span class="mini">${portrait(asks || p.running, asks ? "ask" : "busy")}</span>` : "") +
      `<button class="x" title="從清單移除（不會刪資料夾）" aria-label="移除">×</button></div>`;
  }).join("");
  // On a phone the list is behind this button.
  const menu = $("#menuBtn"), waiting = projects.some(p => p.waiting && cur?.id !== p.id);
  menu.classList.toggle("asks", waiting);
  menu.setAttribute("aria-label", waiting ? "打開專案列表，有資料夾在等你決定" : "打開專案列表");
  if (nav._html === html) return;
  nav._html = html;
  nav.innerHTML = html;
  nav.querySelectorAll(".proj").forEach((el) => {
    el.onclick = (e) => {
      if (e.target.classList.contains("x")) return removeProject(el.dataset.id);
      openProject(el.dataset.id);
    };
    el.onkeydown = (e) => { if (e.target === el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openProject(el.dataset.id); } };
  });
}

const GEAR_SVG = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg>`;
const DOWN_SVG = `<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 4.5 6 7.5 9 4.5"/></svg>`;
const CHK_SVG = `<svg viewBox="0 0 14 14" aria-hidden="true"><path d="m2.5 7.5 3 3 6-7"/></svg>`;

function modelOptionsOf(a, sOverride) {
  const s = sOverride || AG[a];
  if (!s || !s.models) return [];
  const curId = s.model || "", models = s.models.map(([id, name]) => [id, id ? name : "預設"]);
  return models.some(([id]) => id === curId) ? models : models.concat([[curId, curId]]);
}

async function setAgentModel(a, val, lab, hostMode) {
  const host = hostMode || (onHost() ? "host" : "local");
  const curId = (host === "host" && AG[a]?.host ? AG[a].host.model : AG[a]?.model) || "";
  if (val === curId) return;
  try {
    const j = await api(`/agents/${a}/model`, { method: "POST", body: { model: val, host } });
    showAgentStatus(j);
    toast(`${aname(a)} 改用 ${lab}`);
  } catch (e) { toast(e.message); renderAgentStatus(); }
}

async function setAgentReasoning(a, setting, id, hostMode, sOverride) {
  const host = hostMode || (onHost() ? "host" : "local");
  const s = sOverride || (host === "host" && AG[a]?.host ? AG[a].host : AG[a]);
  if (!s) return;
  const current = reasoningOption(s, setting);
  if (id === current) return;
  const value = setting === "ultracode" ? (id === "" ? null : id === "on") : id;
  try {
    showAgentStatus(await api(`/agents/${a}/${setting}`, { method: "POST", body: { host, model: s.model, [setting]: value } }));
    toast(`${aname(a)} 設定已更新`);
  } catch (e) { toast(e.message); loadAgents(false); }
}

const effortNames = { none: "不多想", minimal: "最快", low: "快一點", medium: "適中", high: "深入", xhigh: "很深入", max: "最深入", ultra: "最深入，並分工" };
const ultraOptions = [["", "預設"], ["on", "開啟"], ["off", "關閉"]];
function reasoningOption(s, setting) {
  if (setting === "ultracode") return s.ultracode == null ? "" : s.ultracode ? "on" : "off";
  return s.effort || "";
}
function reasoningOptions(s, setting) {
  if (setting === "ultracode") return ultraOptions;
  return [["", "預設"], ...(s.efforts || []).map(id => [id, effortNames[id] || id])];
}

/* Hermes agents (profiles): [id, name, second line, model]. Each profile is its own agent with its own
   memories, persona and skills, and runs on the model it was set up with — so the picker shows the two
   together, e.g. "the host（deepseek-v4.1-flash）", instead of a separate model dropdown. */

function agentName(id, label) {
  const n = !id || id === "default" ? HN : label || id;
  return String(n).replace(/（預設）$/, "");
}

function profileOpts() {
  const ps = (AG.hermes && AG.hermes.profiles) || [];
  return ps.map((x) => {
    return [x.id, x.nickname || agentName(x.id, x.label), x.description || "", x.model || ""];
  });
}

function profileName(id) { return agentName(id, ((AG.hermes && AG.hermes.profiles) || []).find((p) => p.id === id)?.label); }

async function chooseProfile(id) {
  if (!cur) { toast("先選一個資料夾，每個資料夾可以用不同的身分"); return; }
  if (id === hermesProfile) return;
  try {
    const j = await api(`/projects/${cur.id}/hermes-profile`, { method: "POST", body: { profile: id } });
    if (cur?.id !== j.project_id) return;
    showAgentStatus(j);
    // The user chose who answers, so a message already in the box goes to them.
    if (paired) { draftApproval = null; renderComposer(); }
    else pick("hermes");
    const lab = profileOpts().find(([key]) => key === hermesProfile)?.[1] || profileName(hermesProfile);
    toast(`下一則訊息開始由 ${lab} 接手，前面的對話會一起交給它`);
  } catch (e) { toast(e.message); renderAgentStatus(); }
}

function hermesHostButton() {
  if (cur?.host !== "local" || (!HOST_SSH && !cur.hermes_ssh_target)) return "";
  const target = cur.hermes_ssh_target ? "" : HOST_SSH;
  if (unavailableHermes.has(target ? allAgents.hermes.nickname_key : "native")) return "";
  return `<button type="button" class="btn soft sm" data-hermes-host="${esc(target)}"${runs.length ? " disabled" : ""}>改用 ${esc(target ? HN : LN)} 的 Hermes</button>`;
}

async function chooseHermesHost(button) {
  const pid = cur.id, target = button.dataset.hermesHost;
  button.disabled = true;
  try {
    const catalog = await api(`/projects/${pid}/hermes-host`, {method: "POST",
      body: {target, previous: cur.hermes_ssh_target || ""}});
    if (cur?.id !== pid) return;
    closeAgentPopover();
    showAgentStatus(catalog);
    pick("hermes");
    if (target && !AG.hermes.approval?.enabled) await loadAgents(true);
  } catch (e) {
    button.disabled = false;
    toast(e.message);
    if (e.status === 409) loadAgents(false);
  }
}

const STATE_LABELS = { ok: "準備好了", login: "還沒登入", missing: "還沒安裝", cli_missing: "少了指令工具", off: "目前關閉", checking: "正在確認", error: "連不上" };
const INSTALL_PAGES = { claude: "https://code.claude.com/docs/en/setup", codex: "https://github.com/openai/codex", gemini: "https://antigravity.google/", hermes: "https://github.com/NousResearch/hermes-agent" };
const statusLight = (st) => st === "ok" ? "ok" : st === "checking" ? "chk" : "bad";

function agentDisplayData(a) {
  const hostAgent = onHost() && a !== "hermes";
  const s = hostAgent ? { ...AG[a], state: stateOf(a), hint: AG[a].host?.hint || "", where: HN } : AG[a];
  return { s, hostAgent, isHermes: a === "hermes" || !!s.instance };
}

/* The card about one agent. Hover opens it, a click keeps it open. */
const popState = { agent: null, at: null, timer: null, pinned: false };
const popClosing = () => clearTimeout(popState.timer);

function schedulePopoverClose() {
  popClosing();
  popState.timer = setTimeout(() => {
    if (!popState.pinned && !$("#agentPopover").contains(document.activeElement)) closeAgentPopover();
  }, 210);
}

function closeAgentPopover() {
  popClosing();
  const pop = $("#agentPopover");
  if (pop.hidden) return;
  pop.hidden = true;
  pop.innerHTML = "";
  popState.at?.setAttribute("aria-expanded", "false");
  Object.assign(popState, { agent: null, at: null, pinned: false });
}

function openAgentPopover(a, at, pinned = false) {
  popClosing();
  if (!AG[a]) return;
  if (popState.at !== at) closeAgentPopover();
  closeModes();
  Object.assign(popState, { agent: a, at, pinned: popState.pinned || pinned });
  at.setAttribute("aria-expanded", "true");
  renderAgentPopoverContent(a);
  $("#agentPopover").hidden = false;
  floatBy($("#agentPopover"), at);
}

function hoverCard(el, a) {
  let timer;
  el.setAttribute("aria-haspopup", "dialog");
  el.setAttribute("aria-expanded", "false");
  let over = false;
  // pointermove, not pointerenter: a menu closing above a resting pointer is not a hover
  el.addEventListener("pointermove", (e) => {
    // while someone waits for a decision, nothing may cover the card that asks for it
    if (over || e.pointerType === "touch" || runs.some(awaitingApproval) || !$("#modeMenu").hidden) return;
    over = true;
    popClosing();
    timer = setTimeout(() => el.isConnected && openAgentPopover(a, el), 320);
  });
  // Redrawing the character under the pointer can swallow pointerleave, so arriving starts over too.
  el.addEventListener("pointerenter", () => { over = false; });
  el.addEventListener("pointerleave", () => { over = false; clearTimeout(timer); schedulePopoverClose(); });
  el.addEventListener("click", () => { over = true; clearTimeout(timer); });
}

function agentAction(a, s, hostAgent) {
  if (s.state === "login") return `<button type="button" class="btn main sm" ${hostAgent ? "data-pop-host-login" : "data-pop-login"}="${esc(a)}">登入 ${esc(allAgents[a]?.name || s.name)}</button>`;
  if (["missing", "cli_missing"].includes(s.state) && INSTALL_PAGES[a]) return `<a class="btn main sm" href="${INSTALL_PAGES[a]}" target="_blank" rel="noopener">看怎麼安裝</a>`;
  return "";
}

const pickList = (attr, options, now, label) => `<label class="fld">${label}<select class="sp-select" ${attr}>` +
  options.map(([id, lab]) => `<option value="${esc(id)}"${id === now ? " selected" : ""}>${esc(lab)}</option>`).join("") + `</select></label>`;

function renderAgentPopoverContent(a) {
  const pop = $("#agentPopover");
  if (!AG[a]) return closeAgentPopover();
  const { s, hostAgent, isHermes } = agentDisplayData(a);
  const ok = !s.state || s.state === "ok";
  const run = runOf(a);
  const doing = run ? (awaitingApproval(run) ? "在等你決定" : "正在忙") : s.custom ? "準備好了" : STATE_LABELS[s.state] || "連不上";

  const why = ok ? whyNot(a) : s.hint;
  let body = why ? `<p class="pop-hint">${esc(why)}</p>` : "";
  const act = (a === "hermes" ? hermesHostButton() : "") + agentAction(a, s, hostAgent);
  if (act || !ok) body += `<div class="pop-actions">${act}${ok || s.state === "checking" || s.state === "off" ? "" : '<button type="button" class="btn soft sm" data-pop-check>再檢查一次</button>'}</div>`;
  if (ok && isHermes) {
    if (a === "hermes" && !hermesFiles && !why) body += `<p class="pop-hint">${esc(hintOf(a))}</p>`;
    const profs = a === "hermes" ? profileOpts() : [];
    if (profs.length > 1) body += pickList("data-pop-profile", profs.map(([id, lab]) => [id, lab]), hermesProfile || profs[0][0], "這個資料夾用哪個身分");
    body += `<div class="fld"><span>模型</span><span class="val${s.model ? " no-i18n" : ""}">${esc(s.model || "由 Hermes 決定")}</span></div>`;
    if (s.nickname_key) body += `<div class="fld"><span>暱稱</span><button type="button" class="link" data-pop-rename>${s.nickname ? `<span class="no-i18n">${esc(s.nickname)}</span>` : "取一個"}</button></div>`;
  } else if (ok && !s.custom) {
    const opts = modelOptionsOf(a, s);
    if (opts.length > 1 || (a === "codex" && s.model)) body += pickList("data-pop-model", opts, s.model || "", "模型");
    if (s.efforts?.length) body += pickList("data-pop-effort", reasoningOptions(s, "effort"), reasoningOption(s, "effort"), "想多深");
    if (s.supports_ultracode) body += pickList("data-pop-ultra", ultraOptions, reasoningOption(s, "ultracode"), "Ultracode");
  }
  if (ok) body += approvalNotice(s.approval, {agent: a, policy: policyFor(run, s.approval)});
  if ((s.approval?.mode === "ssh_unavailable" || why?.includes("重新連線")) && HOST_SSH && (onHost() || cur?.hermes_ssh_target === HOST_SSH)) {
    body += '<button type="button" class="btn soft sm" data-pop-pair>重新連線</button>';
  }
  if (!hostAgent && cur?.host !== "local" && HOST_SSH && a !== "hermes" && s.host && s.host.state !== "ok") {
    body += `<div class="fld"><span>在${esc(HN)}上${esc(STATE_LABELS[s.host.state] || "連不上")}</span>` +
      (s.host.state === "login" ? `<button type="button" class="link" data-pop-host-login="${esc(a)}">登入</button>` : "") + `</div>`;
  }
  if (hostAgent && a === "claude" && ok && s.host?.can_delegate === false) {
    body += `<p class="pop-hint">想讓它自動分工給 Codex，要先重新連線另一台電腦。</p>`;
  }

  pop.style.setProperty("--c", s.color);
  pop.innerHTML = `<h3>${anyName(a, s.name)}</h3><p class="pop-st">${[s.where && esc(s.where), esc(doing)].filter(Boolean).join(" · ")}</p>${body}` +
    `<button type="button" class="pop-more" data-pop-settings>換角色與更多設定</button>`;

  const on = (q, f, type = "click") => pop.querySelectorAll(q).forEach((b) => b.addEventListener(type, () => f(b)));
  const picked = (b) => b.options[b.selectedIndex].textContent;
  on("[data-pop-login]", () => { closeAgentPopover(); login(a); });
  on("[data-pop-host-login]", () => { closeAgentPopover(); login(a, true); });
  on("[data-hermes-host]", chooseHermesHost);
  on("[data-pop-pair]", repairHost);
  on("[data-pop-check]", async (b) => { b.disabled = true; b.textContent = "檢查中…"; if (!await loadAgents(true)) toast("狀態檢查失敗，請再試一次。"); });
  on("[data-pop-model]", (b) => { b.blur(); setAgentModel(a, b.value, picked(b)); }, "change");
  on("[data-pop-effort]", (b) => { b.blur(); setAgentReasoning(a, "effort", b.value); }, "change");
  on("[data-pop-ultra]", (b) => { b.blur(); setAgentReasoning(a, "ultracode", b.value); }, "change");
  on("[data-pop-profile]", (b) => { b.blur(); chooseProfile(b.value); }, "change");
  on("[data-pop-rename]", () => renameHermesPrompt(a));
  on("[data-pop-settings]", () => { closeAgentPopover(); openSettings(a); });
}

async function renameHermesPrompt(a) {
  const target = AG[a];
  if (!target?.nickname_key) return;
  const nickname = prompt("Hermes 暱稱（可用 @暱稱 呼叫，留白會還原名稱）", target.nickname || "");
  if (nickname === null) return;
  try {
    showAgentStatus(await api("/agents/hermes/nickname", { method: "POST", body: { key: target.nickname_key, nickname } }));
    toast("暱稱已儲存");
  } catch (e) { toast(e.message); }
}

function renderAgentStatus() {
  const el = $("#agentStatus");
  if (!el.childElementCount) {
    el.innerHTML = `<div class="side-errors"></div><div class="ag-foot">` +
      `<button id="settingsBtn" class="nav-i">${GEAR_SVG}設定</button></div>`;
    $("#settingsBtn").onclick = () => openSettings();
    Look.onchange(renderSettingsPage);
  }
  el.querySelector(".side-errors").innerHTML = customAgentErrors.map(error => `<div class="err-box">${esc(error)}</div>`).join("");
  renderCrew();
  Setup.draw();
  refreshAgentPopover();
}

/* An open companion card follows what it describes, unless someone is using it. */
function refreshAgentPopover() {
  if (!popState.agent) return;
  if (!AG[popState.agent] || !popState.at?.isConnected) closeAgentPopover();
  else if (!$("#agentPopover").contains(document.activeElement)) {
    renderAgentPopoverContent(popState.agent);
    floatBy($("#agentPopover"), popState.at);
  }
}

/* the same four in the corner, and everyone in the empty room */
function renderCrew() {
  const draw = (el, key, html) => { if (el._key !== key) { el._key = key; el.innerHTML = html(); return true; } };
  draw($("#logo"), agentOrder.slice(0, 4).map(faceOf).join(), () => agentOrder.slice(0, 4).map((a) => portrait(a)).join(""));
  const crew = ORDER.filter((a) => !AG[a].custom);
  if (draw($("#crew"), JSON.stringify(crew.map((a) => [a, faceOf(a), poseOf(a), aname(a)])), () => crew.map((a) =>
    `<button type="button" data-crew="${esc(a)}">${portrait(a, poseOf(a))}<span>${anyName(a, aname(a))}</span></button>`).join(""))) {
    $("#crew").querySelectorAll("button").forEach((b) => {
      hoverCard(b, b.dataset.crew);
      b.onclick = () => openAgentPopover(b.dataset.crew, b, true);
    });
  }
}

$("#agentPopover").addEventListener("pointerenter", popClosing);
$("#agentPopover").addEventListener("pointerleave", schedulePopoverClose);

/* ------------------------------------------------------------ full-page settings */
let settingsData = null;
let settingsPane = "sp-agents", settingsAgent = "claude";
const AGENT_DESC = {
  claude: "會寫也會改，還能把工作分給 Codex。",
  hermes: "有自己的記憶，也可以住在另一台電腦上。",
  gemini: "Google 的夥伴，可以選用不同的模型。",
  codex: "動手改檔案、跑檢查，做完會回報。",
};

/* where: a settings pane ("sp-…") or an agent */
async function openSettings(where) {
  closeAgentPopover();
  document.body.classList.remove("drawer");
  if (where) showSettingsFor(where);
  const page = $("#settingsPage");
  page.hidden = false;
  policyManager.open();
  customManager.refresh();
  if (settingsData) renderSettingsPage();
  else page.querySelector(".sp-body").innerHTML = `<div class="sp-loading">讀取設定中…</div>`;
  try {
    settingsData = await api("/settings");
    if (!page.hidden) renderSettingsPage();
  } catch (e) {
    if (!page.hidden) page.querySelector(".sp-body").innerHTML = `<div class="sp-loading err">${esc(e.message)}</div>`;
  }
}

function showSettingsFor(where) {
  settingsPane = where.startsWith("sp-") ? where : AG[where]?.custom ? "sp-custom" : where.startsWith("hermes:") ? "sp-hermes" : "sp-agents";
  if (settingsPane === "sp-agents" && !where.startsWith("sp-")) settingsAgent = where;
}

function closeSettings() {
  policyManager.close();
  $("#settingsPage").hidden = true;
}

/* choose a character; ones that belong to someone else can't be taken */
function facePicker(a, now = faceOf(a)) {
  const owner = {};
  for (const [id, face] of Object.entries(faceMap)) if (face && id !== a) owner[face] = id;
  return `<div class="faces" role="radiogroup" aria-label="角色" data-faces="${esc(a)}">` + Object.entries(FACES).map(([face, f]) => {
    const by = owner[face];
    const name = by && allAgents[by]?.name || localHermes.find((x) => "hermes:" + x.id === by)?.name || "別人";
    return `<button type="button" class="face" role="radio" aria-checked="${face === now}" data-face="${face}"${by ? ` disabled aria-label="${esc(f.name)}，${esc(name)} 正在用"` : ""}>` +
      `${character(face)}<span class="no-i18n">${esc(f.name)}</span>${by ? `<small><span class="no-i18n">${esc(name)}</span> 在用</small>` : ""}</button>`;
  }).join("") + `</div>`;
}
function wireFaces(root) {
  root.querySelectorAll("[data-faces]").forEach((box) => box.querySelectorAll("[data-face]:not(:disabled)").forEach((b) => (b.onclick = async () => {
    const a = box.dataset.faces, face = b.dataset.face;
    if (face === faceOf(a)) return;
    if (!await patchSettings({ faces: { [a]: face } }, `換成 ${FACES[face].name} 的樣子了`)) return;
    render();
    const again = document.querySelector(`[data-faces="${CSS.escape(a)}"] [data-face="${face}"]`);
    again?.focus({ focusVisible: false });
    cheer(again?.querySelector(".ch"));
  })));
}

async function patchSettings(payload, okMsg = "已儲存設定") {
  try {
    const j = await api("/settings", { method: "POST", body: payload });
    settingsData = j.settings;
    showAgentStatus(j.agents);
    renderProjects();
    if (cur) renderPath();
    if (!$("#settingsPage").hidden) renderSettingsPage();
    if (okMsg) toast(okMsg);
    return true;
  } catch (e) {
    toast(e.message);
    return false;
  }
}

function settingsModelBlock(a, labelPrefix, sObj, hostMode) {
  if (!sObj) return "";
  const opts = modelOptionsOf(a, sObj);
  const curId = sObj.model || "";
  let html = "";
  if (opts.length) {
    html += `<div class="sp-subrow">` +
      `<div class="sp-info"><b>${esc(labelPrefix)}模型</b></div>` +
      `<div class="sp-ctrl"><select class="sp-select" data-sp-model="${esc(a)}" data-sp-host="${hostMode}" aria-label="模型">` +
      opts.map(([id, lab]) => `<option value="${esc(id)}"${id === curId ? " selected" : ""}>${esc(lab)}</option>`).join("") +
      `</select></div></div>`;
  }
  if (sObj.efforts?.length) {
    const curEff = reasoningOption(sObj, "effort");
    html += `<div class="sp-subrow">` +
      `<div class="sp-info"><b>${esc(labelPrefix)}想多深</b>${explain("想得越深越仔細，也越花時間。")}</div>` +
      `<div class="sp-ctrl"><select class="sp-select" data-sp-effort="${esc(a)}" data-sp-host="${hostMode}" aria-label="想多深">` +
      reasoningOptions(sObj, "effort").map(([id, lab]) => `<option value="${esc(id)}"${id === curEff ? " selected" : ""}>${esc(lab)}</option>`).join("") + `</select></div></div>`;
  }
  if (sObj.supports_ultracode) {
    const curUlt = reasoningOption(sObj, "ultracode");
    html += `<div class="sp-subrow">` +
      `<div class="sp-info"><b>${esc(labelPrefix)} Ultracode</b><p class="sp-desc">Claude 的深度寫程式模式。</p></div>` +
      `<div class="sp-ctrl"><div class="sp-pills">` +
      ultraOptions.map(([id, lab]) =>
        `<button type="button" class="sp-pill${id === curUlt ? " on" : ""}" data-sp-ultra="${esc(a)}" data-sp-host="${hostMode}" data-val="${esc(id)}">${esc(lab)}</button>`
      ).join("") + `</div></div></div>`;
  }
  return html;
}

/* How a companion asks in the open folder, as its settings card says it. Its card in the chat says the same.
   A Hermes routed to the other computer for this folder doesn't use the one on this Mac, so that one keeps its own words. */
function settingsAsk(a, remote = false) {
  const st = allAgents[a] || {};
  const info = a !== "hermes" ? st.approval : remote
    ? (st.approval?.route ? st.approval : st.host_approval) : st.local?.approval;
  const name = (a === "hermes" ? remote : onHost()) ? HN : LN;
  return approvalNotice(info, {agent: a, name, policy: policyFor(runOf(a), info), apart: true});
}
/* When the folder's setting changes, only that line in settings is redrawn, so nothing half-typed there is lost. */
function refreshSettingsAsk() {
  if ($("#settingsPage").hidden) return;
  document.getElementById("sp-agent-" + settingsAgent)?.querySelectorAll(".approval-mode")
    .forEach((line, i) => { line.outerHTML = settingsAsk(settingsAgent, i > 0); });
}

function renderSettingsPage() {
  const page = $("#settingsPage");
  if (!page || page.hidden || !settingsData) return;
  const nav = page.querySelector(".sp-nav");
  const body = page.querySelector(".sp-body");
  const sections = [
    ["sp-agents", "夥伴", ["sp-agents", "sp-custom", "sp-hermes"]],
    ["sp-policy", "對話與權限", ["sp-policy", "sp-behavior"]],
    ["sp-look", "外觀與語言", ["sp-look"]],
    ["sp-machines", "連線與系統", ["sp-machines", "sp-system"]],
  ];
  const [group, , panes] = sections.find(([, , ids]) => ids.includes(settingsPane)) || sections[0];
  if (!settingsData.agents[settingsAgent]) settingsAgent = "claude";
  nav.innerHTML = sections.map(([id, title]) =>
    `<button type="button" class="sp-nav-btn" aria-current="${id === group}" data-sp-jump="${id}">${esc(title)}</button>`).join("");
  const companions = group === "sp-agents";
  const agentNav = companions ? `<div class="sp-agent-nav">` +
    [["sp-agents", "內建夥伴"], ["sp-custom", "自己加的夥伴"], ["sp-hermes", "Hermes 的身分"]].map(([id, title]) =>
      `<button type="button" aria-current="${settingsPane === id}" aria-controls="${id}" ${id === "sp-agents" ? "" : `data-sp-jump="${id}"`}>${title}</button>`).join("") + "</div>" : "";

  // everyone stands in a row; pick one to see their settings
  const known = [...Object.keys(settingsData.agents), ...localHermes.map((x) => "hermes:" + x.id), ...agentOrder.filter((a) => allAgents[a].custom)];
  const nameOf = (a) => allAgents[a]?.name || AG[a]?.name || a;
  const castHTML = `<div class="cast" role="tablist" aria-label="夥伴">` + known.map((a) => {
    const on = settingsData.agents[a]?.enabled !== false;
    const pose = !on ? "missing" : {login: "sleep", error: "sleep", missing: "missing", cli_missing: "missing", off: "missing"}[(allAgents[a] || AG[a])?.state] || "ok";
    return `<button type="button" role="tab" aria-selected="${settingsPane === "sp-agents" && a === settingsAgent}" data-cast="${esc(a)}"><span class="hold">${portrait(a, pose)}</span><span class="nm">${anyName(a, nameOf(a))}</span></button>`;
  }).join("") + `<button type="button" role="tab" aria-selected="false" data-cast="+"><i class="plus"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></i><span class="nm">加一位</span></button></div>`;

  const agHTML = Object.keys(settingsData.agents).map((a) => {
    const cfgA = settingsData.agents[a] || { enabled: true, bin: a, default_bin: a };
    if (a !== settingsAgent) return "";
    const st = allAgents[a] || {};
    const activeState = cfgA.enabled ? (st.state || "checking") : "off";
    // Hermes on two machines: say each one's state (this card used to show only the host's, the sidebar only the laptop's)
    const dual = a === "hermes" && cfgA.enabled && HOST_SSH && !!st.local;
    const lights = dual ? [statusLight(st.state), statusLight(st.local.state)] : [statusLight(activeState)];
    const light = lights.includes("ok") ? "ok" : lights.includes("chk") ? "chk" : "bad";
    const stLab = STATE_LABELS[activeState] || "連不上";
    const stPills = dual
      ? `<span class="pop-st ${statusLight(st.state)}">${esc(HN)} ${esc(STATE_LABELS[st.state] || "連不上")}</span>` +
        `<span class="pop-st ${statusLight(st.local.state)}">${esc(LN)} ${esc(STATE_LABELS[st.local.state] || "連不上")}</span>`
      : `<span class="pop-st ${light}">${esc(stLab)}</span>`;
    let cfgRows = "";
    if (cfgA.enabled) {
      if (a === "hermes") {
        // An unlinked native profile has no card on the bench.
        if (!ORDER.includes("hermes") && hermesHostButton()) {
          cfgRows += `<div class="sp-subrow"><b class="no-i18n">${esc(cur.name)}</b>${hermesHostButton()}</div>`;
        }
        cfgRows += settingsAsk(a);
        if (dual) cfgRows += settingsAsk(a, true);
        const mod = st.model || st.local?.model || "由 Hermes 決定";
        if (dual && st.local.state !== "ok") {
          cfgRows += `<div class="sp-subrow">` +
            `<div class="sp-info"><b>${esc(LN)} 的 Hermes</b><p class="sp-desc">${esc(hermesLocalHint(st))}</p></div>` +
            `<div class="sp-ctrl"><span class="sp-badge">${esc(STATE_LABELS[st.local.state] || "連不上")}</span></div></div>`;
        }
        cfgRows += `<div class="sp-subrow">` +
          `<div class="sp-info"><b>${dual ? esc(HN) + " " : ""}目前模型</b><p class="sp-desc">要在 Hermes 自己的設定裡更換。換好後按左下角「重新檢查夥伴」。</p></div>` +
          `<div class="sp-ctrl"><span class="sp-badge">${esc(mod)}</span></div></div>`;
        const profs = st.profiles || [];
        if (profs.length > 1) {
          const curProf = cfgA.profile || "";
          cfgRows += `<div class="sp-subrow">` +
            `<div class="sp-info"><b>平常用哪個身分</b><p class="sp-desc">每個資料夾也可以單獨換，把滑鼠移到對話框上的 Hermes 就能選。</p></div>` +
            `<div class="sp-ctrl"><select class="sp-select" data-sp-hermes-profile>` +
            profs.map((p) => `<option class="no-i18n" value="${esc(p.id)}"${p.id === curProf ? " selected" : ""}>${esc(p.nickname || agentName(p.id, p.label))}${p.model ? ` (${p.model})` : ""}</option>`).join("") +
            `</select></div></div>`;
        }
      } else {
        cfgRows += settingsAsk(a);
        cfgRows += settingsModelBlock(a, HOST_SSH && (a === "claude" || a === "codex") ? `${LN} ` : "", st, "local");
        if (HOST_SSH && (a === "claude" || a === "codex") && st.host) {
          cfgRows += settingsModelBlock(a, `${HN} `, st.host, "host");
        }
      }
    }
    return `<div class="sp-card" id="sp-agent-${esc(a)}" style="--c:${color(a)}">` +
      `<div class="sp-card-head">` +
        `<div class="sp-agent-id"><div><h3 class="no-i18n">${esc(st.name || a)}</h3><p class="sp-desc">${esc(cfgA.enabled ? AGENT_DESC[a] || "" : "關閉中，不會出現在對話框上。")}</p></div></div>` +
        `<div class="sp-card-right">${stPills}` +
        (cfgA.enabled && activeState === "login" ? `<button type="button" class="btn main sm" data-sp-login="${esc(a)}">登入</button>` : "") +
        `<label class="sp-switch" title="開啟或關閉 ${esc(st.name || a)}"><input type="checkbox" data-sp-enable="${esc(a)}"${cfgA.enabled ? " checked" : ""}><span></span></label></div>` +
      `</div>` +
      (cfgA.enabled && st.hint && activeState !== "ok" ? `<div class="sp-warn">${esc(st.hint)}</div>` : "") +
      (cfgRows ? `<div class="sp-subrows">${cfgRows}</div>` : "") +
      (a === "hermes" ? `<button type="button" class="sp-btn" aria-controls="sp-hermes" data-edit-names>設定 Hermes 暱稱</button>` : "") +
      `<details class="face-more face-sec"><summary>更換角色外觀</summary><p class="sp-desc">選一個喜歡的樣子，同一個角色只能給一位。</p>${facePicker(a)}</details>` +
    `</div>`;
  }).join("");

  // Hermes instances, profiles & bindings
  const hermesItems = [];
  if (HOST_SSH && allAgents.hermes?.profiles?.length) {
    for (const p of allAgents.hermes.profiles) {
      hermesItems.push({ key: p.nickname_key, name: agentName(p.id, p.label), kind: `在${HN}上`, model: p.model, state: allAgents.hermes.state, nickname: p.nickname || "" });
    }
  }
  if (allAgents.hermes?.local?.nickname_key && !unavailableHermes.has("native")) {
    const loc = allAgents.hermes.local;
    hermesItems.push({ key: "native", name: "Hermes", kind: LN, model: loc.model, state: loc.state, nickname: loc.nickname || "" });
  }
  for (const item of localHermes) {
    hermesItems.push({ who: "hermes:" + item.id, key: "instance:" + item.id, name: "Hermes · " + item.name, kind: item.kind, model: item.model, state: item.state, nickname: item.nickname || "" });
  }
  const unboundList = Object.entries(unboundHermes);
  const hermesHTML = `<div class="sp-card">` +
    (hermesItems.length ? hermesItems.map((item) => `
      <div class="sp-subrow">
        <div class="sp-info">
          <div class="sp-hrow">${item.who ? `<span class="tiny">${portrait(item.who)}</span>` : ""}<b>${esc(item.name)}</b><span class="sp-tag">${esc(item.kind)}</span>${item.model ? `<span class="sp-tag">${esc(item.model)}</span>` : ""}</div>
          ${item.state === "ok" ? "" : `<p class="sp-desc">${esc(STATE_LABELS[item.state] || "連不上")}</p>`}
        </div>
        <div class="sp-ctrl sp-inline">
          <input class="sp-in sm" data-sp-nick="${esc(item.key)}" value="${esc(item.nickname)}" placeholder="暱稱（選填）" maxlength="32">${explain("取了暱稱後，在訊息開頭打 @暱稱 就能直接叫它。")}
          <button type="button" class="sp-btn" data-sp-nick-save="${esc(item.key)}">儲存</button>
          <button type="button" class="sp-btn ghost-danger" data-sp-unbind="${esc(item.key)}">請它離開</button>
        </div>
      </div>${item.who ? `<details class="face-more"><summary>換角色</summary>${facePicker(item.who)}</details>` : ""}`).join("")
      : `<div class="sp-empty">目前沒有 Hermes 在房間裡。</div>`) +
    (unboundList.length ? `<div class="sp-unbound"><h4>已經離開的 Hermes（${unboundList.length}）</h4>` +
      unboundList.map(([key, label]) => `
        <div class="sp-subrow">
          <div class="sp-info"><b class="no-i18n">${esc(label)}</b><p class="sp-desc">請它回來就能繼續用。永久移除只會讓它不再出現在這裡，Hermes 本身和檔案都還在。</p></div>
          <div class="sp-ctrl sp-inline">
            <button type="button" class="sp-btn" data-sp-rebind="${esc(key)}">請它回來</button>
            <button type="button" class="sp-btn ghost-danger" data-sp-del-hermes="${esc(key)}">永久移除</button>
          </div>
        </div>`).join("") + `</div>` : "") +
    `</div>`;

  const gen = settingsData.general;
  const names = settingsData.names;
  const pmRows = (gen.path_map || []).map(([lp, rp], i) => `
    <div class="sp-pm-row" data-pm-idx="${i}">
      <input class="sp-in mono" data-pm-local value="${esc(lp)}" placeholder="${esc(LN)} 資料夾路徑">
      <span class="sp-arrow">⇄</span>
      <input class="sp-in mono" data-pm-remote value="${esc(rp)}" placeholder="${esc(HN)} 對應路徑">
      <button type="button" class="sp-btn ghost-danger" data-pm-del="${i}" aria-label="移除這組對照">×</button>
    </div>`).join("");

  const machinesHTML = `<div class="sp-card">
    <div class="sp-subrow">
      <div class="sp-info"><b>怎麼稱呼這兩台電腦</b><p class="sp-desc">例如 MacBook、Mac mini。</p></div>
      <div class="sp-ctrl sp-inline">
        <label class="sp-field"><small>這台</small><input class="sp-in sm" id="spLaptopName" value="${esc(names.laptop)}" maxlength="20"></label>
        <label class="sp-field"><small>另一台</small><input class="sp-in sm" id="spHostName" value="${esc(names.host)}" maxlength="20"></label>
        <button type="button" class="sp-btn" id="spSaveNames">儲存</button>
      </div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>另一台電腦</b><p class="sp-desc">${HOST_SSH ? `已經連上 <code>${esc(HOST_SSH)}</code>。` : "讓夥伴在別台 Mac 上工作。只用這台就不必設定。"}</p></div>
      <div class="sp-ctrl sp-inline">
        <button type="button" class="sp-btn" id="spPairHost">${HOST_SSH ? "重新連線" : "連線"}</button>
        ${HOST_SSH ? `<button type="button" class="sp-btn ghost-danger" id="spUnpairHost">中斷連線</button>` : ""}
      </div>
    </div>
  </div>`;

  const behaviorHTML = `<div class="sp-card">
    <div class="sp-subrow">
      <div class="sp-info"><b>猜下一句</b>${explain("做完後，輸入框會用灰字猜你接下來想說什麼，按 Tab 就填進去。只有單獨跟 Claude 或 Codex 對話時才有，會多用一點額度。")}</div>
      <div class="sp-ctrl"><label class="sp-switch"><input type="checkbox" id="spGuess" aria-label="猜下一句"${gen.suggest_next ? " checked" : ""}><span></span></label></div>
    </div>
  </div>
  <div class="sp-card">
    <div class="sp-subrow">
      <div class="sp-info"><b>夥伴之間最多接力幾次</b>${explain("只適用於透過 API 明確授權的接力。交出去和交回來各算一次，設成 0 會停用。團隊協作另依會議設定。")}</div>
      <div class="sp-ctrl"><input type="number" class="sp-in num" id="spHandoffLimit" min="0" max="20" value="${gen.handoff_limit}"></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>多久沒反應就停下來（秒）</b>${explain("避免卡住還一直等。")}</div>
      <div class="sp-ctrl"><input type="number" class="sp-in num" id="spFirstOut" min="10" max="3600" value="${gen.first_output_seconds}"></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>最多等另一台電腦同步多久（秒）</b>${explain("請另一台電腦上的 Hermes 幫忙時，會先等檔案同步過去。設成 0 就不等。")}</div>
      <div class="sp-ctrl"><input type="number" class="sp-in num" id="spSyncWait" min="0" max="3600" value="${gen.sync_wait_seconds}"></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>接手時帶多少對話（字）</b>${explain("字數越多，接手的夥伴越清楚前面說過什麼。")}</div>
      <div class="sp-ctrl"><input type="number" class="sp-in num" id="spCtxChars" min="1000" max="200000" step="500" value="${gen.context_chars}"></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>單則訊息最多帶多少字</b>${explain("避免一則很長的回覆佔滿空間。")}</div>
      <div class="sp-ctrl"><input type="number" class="sp-in num" id="spPerMsg" min="500" max="100000" step="500" value="${gen.per_message_chars}"></div>
    </div>
    <div class="sp-card-foot"><button type="button" class="sp-btn primary-soft" id="spSaveBehavior">儲存</button></div>
  </div>`;

  const pvAutoOn = store.get("pvAuto", "1") === "1";
  const mode = (k, name) => `<button type="button" class="mode ${k}" role="radio" aria-checked="${Look.dark === (k === "dark")}" data-look="${k}">` +
    `<span class="pic" aria-hidden="true">${portrait("claude")}${portrait("codex")}</span><span class="cap">${name}</span></button>`;
  const lookHTML = `<div class="sp-card">
    <div class="sp-subrow">
      <div class="sp-info"><b>跟隨系統</b>
        <div class="theme-shortcut"><span>切換深淺色</span> <kbd>${/Mac/.test(navigator.platform) ? "⌘⇧L" : "Ctrl+Shift+L"}</kbd></div>
      </div>
      <div class="sp-ctrl"><label class="sp-switch"><input type="checkbox" id="spFollow" aria-label="跟隨系統外觀"${Look.follow ? " checked" : ""}><span></span></label></div>
    </div>
    <div class="modes" role="radiogroup" aria-label="外觀">${mode("light", "淺色")}${mode("dark", "深色")}</div>
    <div class="sp-subrow">
      <div class="sp-info"><b>語言</b>${explain("選擇英文介面時，內建夥伴預設用英文回覆。既有對話會保留原文。")}</div>
      <div class="sp-ctrl"><div class="sp-pills" role="group" aria-label="語言" id="settingsLanguages"></div></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>角色外觀</b></div>
      <div class="sp-ctrl"><button type="button" id="spCharacters" class="sp-btn">更換角色外觀</button></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>減少動畫</b>${explain("系統已開啟減少動態效果時，會自動減少動畫。")}</div>
      <div class="sp-ctrl"><label class="sp-switch"><input type="checkbox" id="spReduceMotion" aria-label="減少動畫"${document.documentElement.classList.contains("reduce-motion") ? " checked" : ""}><span></span></label></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>改完自動更新預覽</b>${explain("預覽打開時，夥伴每次做完就重新整理。")}</div>
      <div class="sp-ctrl"><label class="sp-switch"><input type="checkbox" id="spPvAuto" aria-label="改完自動更新預覽"${pvAutoOn ? " checked" : ""}><span></span></label></div>
    </div>
  </div>`;
  // Where each companion's program is. Only for someone who runs another version.
  const programs = Object.entries(settingsData.agents).filter(([, x]) => x.enabled).map(([a, x]) => `<div class="sp-inline sp-program">
      <label for="spBin-${esc(a)}" class="no-i18n">${esc(nameOf(a))}</label>
      <input class="sp-in mono" id="spBin-${esc(a)}" data-sp-bin="${esc(a)}" value="${esc(x.bin || "")}" placeholder="${esc(x.default_bin)}" ${settingsData.can_edit_cli ? "" : "readonly"}>
      <button type="button" class="sp-btn" data-sp-bin-save="${esc(a)}" ${settingsData.can_edit_cli ? "" : "disabled"}>套用</button></div>`).join("");
  const systemHTML = `<div class="sp-card">
    <div class="sp-subrow">
      <div class="sp-info"><b>保留原始輸出</b>${explain("會把每次執行的指令和輸出存進資料夾裡的 .agentroom/raw/。")}<p class="sp-desc">找問題時才需要打開。</p></div>
      <div class="sp-ctrl"><label class="sp-switch"><input type="checkbox" id="spDebugRaw"${gen.debug_raw ? " checked" : ""}><span></span></label></div>
    </div>
    <div class="sp-subrow col">
      <div class="sp-info"><b>資料夾對照</b>${explain("兩台電腦用 Resilio Sync 之類的工具同步同一份檔案時才需要。左邊填這台的位置，右邊填另一台的。")}</div>
      <div class="sp-pm-list" id="spPathMap">${pmRows || `<div class="sp-desc">還沒有對照</div>`}</div>
      <div class="sp-inline"><button type="button" class="sp-btn" id="spAddPathMap">＋ 加一組</button><button type="button" class="sp-btn primary-soft" id="spSavePathMap">儲存對照</button></div>
    </div>
    <div class="sp-subrow">
      <div class="sp-info"><b>允許連進來的網址</b>${explain("從手機或別台電腦打開 CoMons 時會用到，例如 Tailscale 給你的名稱。有好幾個就用逗號隔開。")}</div>
      <div class="sp-ctrl sp-inline">
        <input class="sp-in mono" id="spExtraHosts" value="${esc((gen.extra_hosts || []).join(", "))}" placeholder="例如 my-mac.tailnet.ts.net">
        <button type="button" class="sp-btn" id="spSaveExtraHosts">儲存</button>
      </div>
    </div>
    <div class="sp-subrow col">
      <div class="sp-info"><b>夥伴的程式放在哪裡</b>${explain(settingsData.can_edit_cli ? "想換成其他版本時才需要改。" : "只能在打開 CoMons 的那台 Mac 上改。")}</div>
      ${programs}
    </div>
  </div>`;

  const scroll = body.dataset.pane === settingsPane ? body.scrollTop : 0;
  const opened = [...body.querySelectorAll("details[open] [data-faces]")].map((x) => x.dataset.faces);
  const visible = id => companions ? id === settingsPane : panes.includes(id);
  const pane = (id, title, lead, html) => `<section class="sp-sec" id="${id}"${visible(id) ? "" : " hidden"}>${title ? `<h2>${title}</h2>` : ""}${lead ? `<p class="sp-lead">${lead}</p>` : ""}${html}</section>`;
  body.innerHTML =
    (companions ? castHTML + agentNav : "") +
    pane("sp-agents", "", "", agHTML) +
    pane("sp-custom", "", "", "") +
    pane("sp-hermes", "Hermes 的身分", "同一個 Hermes 可以有好幾個分身，各有自己的記憶和個性。", hermesHTML) +
    pane("sp-policy", "", "", "") +
    pane("sp-behavior", "對話習慣", "", behaviorHTML) +
    pane("sp-look", "外觀與語言", "", lookHTML) +
    pane("sp-machines", "電腦與連線", "", machinesHTML) +
    pane("sp-system", "系統設定", "", systemHTML);
  body.dataset.pane = settingsPane;

  customManager.render();
  policyManager.render();
  for (const a of opened) body.querySelector(`details [data-faces="${CSS.escape(a)}"]`)?.closest("details").setAttribute("open", "");
  body.scrollTop = scroll;
  body.querySelector("[data-hermes-host]")?.addEventListener("click", e => chooseHermesHost(e.currentTarget));
  wireFaces(body);
  if (settingsPane === "sp-agents") body.querySelector(".cast [aria-selected=true]")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  page.querySelectorAll(".sp-nav [data-sp-jump], .sp-agent-nav button, [data-edit-names]").forEach((b) => {
    b.onclick = () => {
      const sub = !b.closest(".sp-nav");
      settingsPane = b.dataset.spJump || b.getAttribute("aria-controls");
      renderSettingsPage();
      page.querySelector(`${sub ? ".sp-agent-nav" : ".sp-nav"} [aria-current=true]`)?.focus({ focusVisible: false });
    };
  });
  body.querySelector("#spCharacters").onclick = () => {
    settingsPane = "sp-agents";
    renderSettingsPage();
    const faces = body.querySelector(".face-sec");
    faces.open = true;
    faces.querySelector("summary").focus();
    faces.scrollIntoView({ block: "nearest" });
  };
  body.querySelector("#spReduceMotion").onchange = (e) => {
    document.documentElement.classList.toggle("reduce-motion", e.target.checked);
    store.set("reduceMotion", e.target.checked ? "1" : "0");
  };
  body.querySelectorAll("[data-cast]").forEach((b) => {
    b.onclick = () => {
      const a = b.dataset.cast;
      if (a === "+") { settingsPane = "sp-custom"; renderSettingsPage(); return $("#cliAdd")?.click(); }
      showSettingsFor(a);
      renderSettingsPage();
      const again = body.querySelector(`[data-cast="${CSS.escape(settingsAgent)}"]`);
      if (settingsPane === "sp-agents") { again.focus({ focusVisible: false }); cheer(again.querySelector(".ch")); }
    };
  });
  body.querySelector("#spFollow").onchange = (e) => Look.set({ follow: e.target.checked, manual: Look.dark ? "dark" : "light" });
  body.querySelectorAll("[data-look]").forEach((b) => (b.onclick = () => Look.set({ follow: false, manual: b.dataset.look })));

  // Wire Agent enable toggles, models, reasoning, bin, login
  body.querySelectorAll("[data-sp-enable]").forEach((cb) => {
    cb.onchange = () => patchSettings({ agents: { [cb.dataset.spEnable]: { enabled: cb.checked } } },
      `${aname(cb.dataset.spEnable)} ${cb.checked ? "回來了" : "先休息"}`);
  });
  body.querySelectorAll("[data-sp-login]").forEach((b) => {
    b.onclick = () => login(b.dataset.spLogin);
  });
  body.querySelectorAll("[data-sp-model]").forEach((sel) => {
    sel.onchange = () => {
      const lab = sel.options[sel.selectedIndex]?.textContent || sel.value;
      setAgentModel(sel.dataset.spModel, sel.value, lab, sel.dataset.spHost);
    };
  });
  body.querySelectorAll("[data-sp-effort]").forEach((b) => {
    b.onchange = () => {
      const a = b.dataset.spEffort, host = b.dataset.spHost;
      const sObj = host === "host" && allAgents[a]?.host ? allAgents[a].host : allAgents[a];
      setAgentReasoning(a, "effort", b.value, host, sObj);
    };
  });
  body.querySelectorAll("[data-sp-ultra]").forEach((b) => {
    b.onclick = () => {
      const a = b.dataset.spUltra, host = b.dataset.spHost;
      const sObj = host === "host" && allAgents[a]?.host ? allAgents[a].host : allAgents[a];
      setAgentReasoning(a, "ultracode", b.dataset.val, host, sObj);
    };
  });
  body.querySelector("[data-sp-hermes-profile]")?.addEventListener("change", (e) => {
    patchSettings({ agents: { hermes: { profile: e.target.value } } }, "平常用的身分已更新");
  });
  body.querySelectorAll("[data-sp-bin-save]").forEach((b) => {
    b.onclick = () => {
      const a = b.dataset.spBinSave;
      const val = body.querySelector(`[data-sp-bin="${a}"]`).value;
      patchSettings({ agents: { [a]: { bin: val } } }, `${aname(a)} 執行檔已儲存`);
    };
  });

  // Wire Hermes nicknames & bindings
  body.querySelectorAll("[data-sp-nick-save]").forEach((b) => {
    b.onclick = async () => {
      const key = b.dataset.spNickSave;
      const nickname = body.querySelector(`[data-sp-nick="${CSS.escape(key)}"]`).value;
      try {
        showAgentStatus(await api("/agents/hermes/nickname", { method: "POST", body: { key, nickname } }));
        renderSettingsPage();
        toast("暱稱已儲存");
      } catch (e) { toast(e.message); }
    };
  });
  body.querySelectorAll("[data-sp-unbind], [data-sp-rebind]").forEach((b) => {
    b.onclick = async () => {
      const bound = b.hasAttribute("data-sp-rebind");
      const key = b.dataset.spRebind || b.dataset.spUnbind;
      b.disabled = true;
      try {
        showAgentStatus(await api("/agents/hermes/binding", { method: "POST", body: { key, bound } }));
        sk.places = null;
        toast(bound ? "Hermes 回來了" : "Hermes 離開了");
        if (bound) await loadAgents(true);
        renderSettingsPage();
      } catch (e) { toast(e.message); }
      finally { b.disabled = false; }
    };
  });
  body.querySelectorAll("[data-sp-del-hermes]").forEach((b) => {
    b.onclick = async () => {
      const key = b.dataset.spDelHermes;
      if (!confirm(`永久移除「${unboundHermes[key]}」？\n之後重新檢查也不會再出現。Hermes 本身、Docker 資料和對話都會保留。`)) return;
      b.disabled = true;
      try {
        showAgentStatus(await api("/agents/hermes/binding", { method: "DELETE", body: { key } }));
        renderSettingsPage();
        toast("已永久移除");
      } catch (e) { toast(e.message); }
      finally { b.disabled = false; }
    };
  });

  // Wire Machine names, SSH, Path Map, Extra Hosts
  body.querySelector("#spSaveNames").onclick = () => {
    patchSettings({ names: { laptop: body.querySelector("#spLaptopName").value, host: body.querySelector("#spHostName").value } }, "名稱已更新");
  };
  body.querySelector("#spPairHost").onclick = () => { closeSettings(); askFolder(); pairHost(false); };
  body.querySelector("#spUnpairHost")?.addEventListener("click", () => { $("#disconnectHost").click(); });
  const pmList = body.querySelector("#spPathMap");
  pmList.querySelectorAll("[data-pm-del]").forEach((b) => b.onclick = () => b.closest(".sp-pm-row").remove());
  body.querySelector("#spAddPathMap").onclick = () => {
    if (pmList.querySelector(".sp-desc")) pmList.innerHTML = "";
    const row = document.createElement("div");
    row.className = "sp-pm-row";
    row.innerHTML = `<input class="sp-in mono" data-pm-local placeholder="${esc(LN)} 資料夾路徑"><span class="sp-arrow">⇄</span>` +
      `<input class="sp-in mono" data-pm-remote placeholder="${esc(HN)} 對應路徑">` +
      `<button type="button" class="sp-btn ghost-danger" aria-label="移除這組對照">×</button>`;
    row.querySelector("button").onclick = () => row.remove();
    pmList.appendChild(row);
  };
  body.querySelector("#spSavePathMap").onclick = () => {
    const pairs = Array.from(pmList.querySelectorAll(".sp-pm-row"))
      .map((r) => [r.querySelector("[data-pm-local]").value.trim(), r.querySelector("[data-pm-remote]").value.trim()])
      .filter(([a, b]) => a || b);
    patchSettings({ general: { path_map: pairs } }, "資料夾對照已儲存");
  };
  body.querySelector("#spSaveExtraHosts").onclick = () => {
    const list = body.querySelector("#spExtraHosts").value.split(",").map((x) => x.trim()).filter(Boolean);
    patchSettings({ general: { extra_hosts: list } }, "允許的網址已儲存");
  };

  // Wire Behavior numbers
  body.querySelector("#spSaveBehavior").onclick = () => {
    patchSettings({
      general: {
        handoff_limit: Number(body.querySelector("#spHandoffLimit").value),
        first_output_seconds: Number(body.querySelector("#spFirstOut").value),
        sync_wait_seconds: Number(body.querySelector("#spSyncWait").value),
        context_chars: Number(body.querySelector("#spCtxChars").value),
        per_message_chars: Number(body.querySelector("#spPerMsg").value),
      },
    }, "對話習慣已儲存");
  };

  // Wire System toggles
  I18N.languageButtons(body.querySelector("#settingsLanguages"));
  body.querySelector("#spPvAuto").onchange = (e) => {
    const on = e.target.checked;
    store.set("pvAuto", on ? "1" : "");
    pvEl(".pv-auto").checked = on;
    toast(on ? "已開啟預覽自動重整" : "已關閉預覽自動重整");
  };
  body.querySelector("#spGuess").onchange = (e) => {
    patchSettings({ general: { suggest_next: e.target.checked } }, e.target.checked ? "會猜下一句了" : "不再猜下一句");
  };
  body.querySelector("#spDebugRaw").onchange = (e) => {
    patchSettings({ general: { debug_raw: e.target.checked } }, e.target.checked ? "已開啟原始輸出紀錄" : "已關閉原始輸出紀錄");
  };
}

$("#settingsPage").addEventListener("mousedown", (e) => { if (e.target.id === "settingsPage") closeSettings(); });
$("#settingsPage .sp-skills").onclick = openSkills;
$("#settingsPage .sp-guide").onclick = () => { closeSettings(); Setup.start(true); };
$("#settingsPage .sp-x").onclick = closeSettings;
$("#settingsPage .sp-recheck").onclick = async () => {
  toast("檢查中…");
  customManager.refresh();
  const ok = await loadAgents(true);
  if (ok) {
    try { settingsData = await api("/settings"); } catch (e) {}
    policyManager.refresh();
    renderSettingsPage();
    toast("都檢查過了");
  } else toast("狀態檢查失敗，請再試一次。");
};

/* The folder itself is one hover away. Only another computer is worth a word in the header. */
function renderPath() {
  $("#ppath").textContent = hostOffline(cur) ? `${at(cur.ssh_target || HN)}，還沒連線` : onHost() ? at(HN) : "";
  $("#pname").title = tilde(cur.path) + (onHost() ? (cur.local ? `，點一下在 Finder 打開這台電腦上的副本` : `，只在${HN}上`) : "，點一下在 Finder 打開");
}

/* the two machines' names, shown everywhere instead of fixed words */
function applyNames() {
  $("#pkTitle").textContent = pk.where === "host" ? `選${HN}上的資料夾` : "選一個資料夾";
  const m = document.querySelector(".pk-mac"); if (m) m.textContent = "改選這台電腦的資料夾";
}

/* ------------------------------------------------------------ actions */
let agentStatusRevision = 0;
function showAgentStatus(j) {
  if (j.project_id !== (cur?.id || null)) return;
  agentStatusRevision++;
  const previousEditors = eligible("worktree").join();
  operations = j.operations;
  blocked = j.blocked || {};
  groupRevision = j.group_revision || null;
  hostUpdating = !!j.host_updating;
  customAgentErrors = j.custom_agent_errors || [];
  agentOrder = j.order; allAgents = j.agents; localHermes = j.hermes_instances || [];
  unboundHermes = j.unbound_hermes || {};
  unavailableHermes = new Set([...Object.keys(unboundHermes), ...(j.deleted_hermes || [])]);
  wearFaces(j.faces);
  if (cur) {
    if (cur.hermes_ssh_target !== j.hermes_ssh_target || hermesProfile !== j.hermes_profile) {
      sl.cache = {};
      sk.places = null;
    }
    cur.hermes_ssh_target = j.hermes_ssh_target;
    hermesProfile = j.hermes_profile || "";
  }
  HOST_SSH = j.host || "";
  if (cur && j.policy && (j.policy.ssh || chatPolicy?.ssh) && j.policy.revision !== chatPolicy?.revision) {
    chatPolicy = j.policy;
    policyManager.sync(cur.id, chatPolicy);
  }
  if (j.names) { HN = j.names.host || HN; LN = j.names.laptop || LN; applyNames(); }
  selectAgentStatuses();
  renderAgentStatus();
  if (!$("#settingsPage").hidden && settingsData) {
    renderSettingsPage();
    policyManager.refresh();
  }
  if (cur && previousEditors !== eligible("worktree").join() && $("#msgs .review")) render();
  else if (cur) renderComposer();
}

async function loadAgents(refresh) {
  const revision = agentStatusRevision;
  try {
    const j = refresh ? await api("/agents/refresh", { method: "POST" }) : await api("/agents");
    if (refresh || revision === agentStatusRevision) showAgentStatus(j);
    return true;
  } catch (e) { return false; }
}

let hermesRefresh;
function refreshHermes() {
  if (document.hidden) return;
  if (!hermesRefresh) {
    const revision = agentStatusRevision;
    hermesRefresh = api("/agents/hermes/refresh", { method: "POST" })
      .then(j => revision === agentStatusRevision ? showAgentStatus(j) : loadAgents(false))
      .catch(() => {}).finally(() => { hermesRefresh = null; });
  }
  return hermesRefresh;
}
window.refreshHermes = refreshHermes;
window.addEventListener("focus", refreshHermes);
let claudeCheck;
function checkLocalClaude() {
  if (!claudeCheck) {
    claudeCheck = api("/agents/claude/refresh", { method: "POST" })
      .then(j => { showAgentStatus(j); return j.agents.claude; })
      .finally(() => { claudeCheck = null; });
  }
  return claudeCheck;
}

function refreshClaudeOnReturn() {
  if (!document.hidden && ["checking", "login", "error"].includes(allAgents.claude?.state)) {
    checkLocalClaude().catch(() => {});
  }
}
window.refreshClaudeOnReturn = refreshClaudeOnReturn;
window.addEventListener("focus", refreshClaudeOnReturn);

let openingClaudeLogin = false;
async function login(a, host) {
  const cmd = AG[a].cmd || (a === "gemini" ? "agy" : a);
  if (a === "claude" && !host) {
    if (openingClaudeLogin) return;
    openingClaudeLogin = true;
    try {
      const status = await checkLocalClaude();
      if (status.state === "ok") return toast("Claude 已登入，可以開始對話。");
      if (status.state !== "login" || !NATIVE) return toast(status.hint || "請重新檢查 Claude 的狀態。");
      bridge.postMessage({ action: "openTerminal", cmd: "claude" });
    } catch (e) { toast(e.message); }
    finally { openingClaudeLogin = false; }
    return;
  }
  if (a === "codex") {
    if (NATIVE) bridge.postMessage({ action: "openTerminal", cmd: "codex", host: host ? HOST_SSH : "" });
    else toast(host ? `請在 ${HN} 執行 codex login，完成後按「重新檢查」。` : AG[a].hint || "請在終端機執行 codex login");
    return;
  }
  if (host) return hostLogin(a);
  if (NATIVE) bridge.postMessage({ action: "openTerminal", cmd });
  else toast(`在終端機執行：${cmd}`);
}

let firstRun = false;
async function loadProjects() {
  const j = await api("/projects");
  projects = j.projects;
  firstRun = !!j.first_run;
  if (cur) cur = projects.find((p) => p.id === cur.id) || cur;
  renderProjects();
}

async function addProject(path, host, name) {
  if (!path) return false;
  try {
    const body = { path, host: host || "local" };
    if (name) body.name = name;
    const j = await api("/projects", { method: "POST", body });
    await loadProjects();
    if (host !== "host" && !j.project.host && HOST_SSH) toast("這個資料夾已經在清單裡了");
    await openProject(j.project.id);
    Setup.folderChosen(j.project);
    return true;
  } catch (e) { toast(e.message); return false; }
}

function askMacFolder() {
  if (NATIVE) bridge.postMessage({ action: "pickFolder" });
  else openPicker("local");
}

const locationBox = $("#locationBox");
let setupRequest = 0;
let repairProject = "";

function askFolder() {
  repairProject = "";
  $("#sshSetup").hidden = true;
  $("#disconnectHost").hidden = !HOST_SSH;
  $("#hostChoiceHint").textContent = HOST_SSH || "讓夥伴在別台 Mac 上工作";
  $("#setupStatus").textContent = "";
  locationBox.showModal();
}
function repairHost() {
  closeModes();
  closeAgentPopover();
  askFolder();
  repairProject = cur.id;
  pairHost(false);
}
$("#disconnectHost").onclick = async () => {
  const target = HOST_SSH;
  if (!target || !confirm(`中斷和 ${target} 的連線？\n對話、那台電腦的授權和夥伴的登入狀態都會保留。`)) return;
  const button = $("#disconnectHost");
  button.disabled = true;
  try {
    const status = await api("/host/setup/disconnect", { method: "POST", body: { target } });
    ++setupRequest;
    store.set("hostDir", "~");
    sk.places = null;
    await loadProjects();
    showAgentStatus(status);
    if (cur) renderPath();
    locationBox.close();
    toast("已中斷連線");
  } catch (e) { toast(e.message); }
  finally { button.disabled = false; }
};
locationBox.querySelector(".pk-x").onclick = () => locationBox.close();
locationBox.addEventListener("close", () => { ++setupRequest; });
$("#chooseLocal").onclick = () => { locationBox.close(); askMacFolder(); };
$("#chooseHost").onclick = () => {
  if (HOST_SSH) { locationBox.close(); openPicker("host"); }
  else pairHost(false);
};
$("#connectHost").onsubmit = (e) => { e.preventDefault(); pairHost(true); };

async function pairHost(submit) {
  const request = ++setupRequest;
  const active = () => request === setupRequest && locationBox.open;
  const input = $("#sshTarget"), button = $("#connectHost button"), status = $("#setupStatus");
  const target = submit ? input.value.trim() : HOST_SSH;
  $("#sshSetup").hidden = false;
  input.disabled = button.disabled = true;
  status.textContent = submit ? "正在開啟 SSH 登入…" : "";
  try {
    const endpoint = "/host/setup/pair";
    let job = await api(endpoint, submit ? { method: "POST", body: { target } } : {});
    if (!active()) return;
    input.value = target || job.target || "";
    if (!submit && job.state !== "working" && (HOST_SSH || job.state !== "ready")) {
      status.textContent = job.error || "";
      return;
    }
    const id = job.id;
    while (job.state === "working") {
      status.textContent = job.silent ? "正在更新遠端電腦，請稍候。" : "請在剛打開的終端機照著登入。連上之後，這裡會列出另一台電腦的資料夾。";
      await new Promise(resolve => setTimeout(resolve, 700));
      if (!active()) return;
      job = await api(endpoint);
      if (!active()) return;
      if (job.id !== id) throw new Error("配對狀態已變更，請重新設定連線。");
    }
    if (job.state !== "ready") throw new Error(job.error || "連線中斷，請再試一次。");
    HOST_SSH = job.target;
    locationBox.close();
    loadAgents(false);
    if (repairProject !== cur?.id) openPicker("host");
  } catch (err) {
    if (active()) status.textContent = err.message;
  } finally {
    if (active()) {
      input.disabled = button.disabled = false;
      input.focus();
    }
  }
}

/* ------------------------------------------------------------ the host folder picker */
const FOLDER_SVG = `<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h3.6l1.8 2h6.6a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5H4a1.5 1.5 0 0 1-1.5-1.5z"/></svg>`;
const pk = { where: "local", info: null, seq: 0 };
const pkEl = (s) => document.querySelector("#picker " + s);

function openPicker(where) {
  pk.where = where;
  pk.info = null;
  applyNames();
  pkEl(".pk-places").replaceChildren();
  pkEl(".pk-crumbs").replaceChildren();
  pkEl(".pk-why").textContent = "";
  pkEl(".pk-ok").disabled = true;
  pkEl(".pk-up").disabled = true;
  pkEl(".pk-mk").hidden = where !== "host";
  pkEl(".pk-mac").hidden = where !== "host";
  pkEl(".pk-pair").hidden = where !== "host";
  $("#picker").hidden = false;
  pkEl(".pk-new").hidden = true;
  pkBrowse(store.get(where + "Dir", "~"));
}
function closePicker() { ++pk.seq; $("#picker").hidden = true; }

async function pkBrowse(path) {
  const seq = ++pk.seq;
  const list = pkEl(".pk-list");
  if (!pk.info) list.innerHTML = `<div class="pk-msg">讀取資料夾中…</div>`;
  list.style.opacity = ".55";
  let info;
  try { info = await api("/" + pk.where + "/browse?path=" + encodeURIComponent(path)); }
  catch (e) {
    if (seq !== pk.seq) return;
    list.style.opacity = "";
    if (!pk.info && path !== "~" && (pk.where === "local" || e.message.includes("資料夾"))) return pkBrowse("~");
    if (pk.info && path !== "~") { toast(e.message); return; }
    list.innerHTML = `<div class="pk-msg err">${esc(e.message)}</div>`;
    pkEl(".pk-ok").disabled = true;
    return;
  }
  if (seq !== pk.seq) return;
  list.style.opacity = "";
  pk.info = info;
  store.set(pk.where + "Dir", info.path);
  pkRender();
}

function pkRender() {
  const info = pk.info;
  pkEl(".pk-places").innerHTML = info.places.map((x) =>
    `<button data-path="${esc(x.path)}" class="${info.path === x.path ? "on" : ""}">${esc(x.name)}</button>`).join("");
  // breadcrumb from the home folder down
  const home = (info.places.find((x) => x.name === "家目錄") || {}).path || info.path.replace(/^(\/Users\/[^/]+).*/, "$1");
  const rel = info.path === home ? [] : info.path.slice(home.length + 1).split("/");
  let acc = home;
  const crumbs = [`<button data-path="${esc(home)}">~</button>`].concat(rel.map((seg) => {
    acc += "/" + seg;
    return `<span>/</span><button class="no-i18n" data-path="${esc(acc)}">${esc(seg)}</button>`;
  }));
  pkEl(".pk-crumbs").innerHTML = crumbs.join("");
  pkEl(".pk-crumbs").scrollLeft = 1e6;
  pkEl(".pk-up").disabled = !info.parent;
  pkEl(".pk-list").innerHTML = info.dirs.length ? info.dirs.map((d) =>
    `<button class="pk-row" data-name="${esc(d.name)}">${FOLDER_SVG}<span class="nm no-i18n">${esc(d.name)}</span>` +
    (d.git ? `<span class="tag">Git</span>` : "") +
    (d.synced && !info.synced ? `<span class="tag sync">同步</span>` : "") +
    `<span class="chev">›</span></button>`).join("")
    : `<div class="pk-msg">這裡沒有子資料夾</div>`;
  pkEl(".pk-list").scrollTop = 0;
  const name = info.path.split("/").pop();
  const ok = pkEl(".pk-ok");
  ok.disabled = !info.ok;
  ok.textContent = info.ok ? `選「${name.length > 18 ? name.slice(0, 17) + "…" : name}」` : "選這個資料夾";
  pkEl(".pk-why").textContent = info.why || "";
  if (info.ok && pk.where === "host") pkEl(".pk-why").textContent = `夥伴會在${HN}上的這個資料夾工作。`;
  pkEl(".pk-mk").disabled = false;
}

pkEl(".pk-x").onclick = closePicker;
pkEl(".pk-pair").onclick = () => { closePicker(); askFolder(); pairHost(false); };
$("#picker").addEventListener("mousedown", (e) => { if (e.target.id === "picker") closePicker(); });
pkEl(".pk-places").onclick = (e) => { const b = e.target.closest("button[data-path]"); if (b) pkBrowse(b.dataset.path); };
pkEl(".pk-crumbs").onclick = (e) => { const b = e.target.closest("button[data-path]"); if (b) pkBrowse(b.dataset.path); };
pkEl(".pk-up").onclick = () => { if (pk.info && pk.info.parent) pkBrowse(pk.info.parent); };
pkEl(".pk-list").onclick = (e) => {
  const r = e.target.closest(".pk-row");
  if (r && pk.info) pkBrowse(pk.info.path + "/" + r.dataset.name);
};
pkEl(".pk-mac").onclick = () => { closePicker(); askMacFolder(); };
pkEl(".pk-ok").onclick = async () => {
  if (!pk.info || !pk.info.ok) return;
  const btn = pkEl(".pk-ok");
  btn.disabled = true;
  if (await addProject(pk.info.path, pk.where, pk.info.label)) closePicker();
  else btn.disabled = false;
};
pkEl(".pk-mk").onclick = () => {
  const f = pkEl(".pk-new");
  f.hidden = false;
  const inp = f.querySelector("input");
  inp.value = ""; inp.focus();
};
pkEl(".pk-cancel").onclick = () => { pkEl(".pk-new").hidden = true; };
pkEl(".pk-new").onsubmit = async (e) => {
  e.preventDefault();
  const name = pkEl(".pk-new input").value.trim();
  if (!name || !pk.info) return;
  try {
    const j = await api("/host/mkdir", { method: "POST", body: { path: pk.info.path, name } });
    pkEl(".pk-new").hidden = true;
    await pkBrowse(j.path);
  } catch (err) { toast(err.message); }
};
window.onNativeFolder = (path) => addProject(path);
// a click on a notification or a menu item in the Mac app
window.nativeOpenProject = async (id) => {
  try { await loadProjects(); } catch (e) {}
  if (projects.find((p) => p.id === id)) openProject(id);
};

/* ------------------------------------------------------------ sign in on the host (no terminal, no host password) */
const lg = { agent: null, done: false };
const lgEl = (s) => document.querySelector("#loginBox " + s);
function lgMsg(t, kind) { const m = lgEl(".lg-msg"); m.textContent = t || ""; m.className = "lg-msg" + (kind ? " " + kind : ""); }

async function hostLogin(a) {
  lg.agent = a; lg.done = false;
  const who = a === "claude" ? "Claude 訂閱帳號" : "Google 帳號";
  lgEl("#lgTitle").textContent = `在 ${HN} 上登入 ${aname(a)}`;
  lgEl(".lg-steps").innerHTML = `<li>按<b>「打開登入網頁」</b>，用你的 ${who}登入並同意授權</li>` +
    `<li>網頁最後會顯示一串<b>授權碼</b>，整串複製</li><li>貼在下面，按<b>「完成登入」</b></li>`;
  lgEl(".lg-open").hidden = true; lgEl(".lg-form").hidden = true;
  lgEl(".lg-form input").value = ""; lgEl(".lg-form button").disabled = false;
  lgMsg(`正在 ${HN} 上準備登入…`);
  $("#loginBox").hidden = false;
  let j;
  try { j = await api(`/host/login/${a}/start`, { method: "POST" }); }
  catch (e) { lgMsg(e.message, "err"); return; }
  if (lg.agent !== a || $("#loginBox").hidden) return;
  if (!j.url) { lgMsg(j.error || `${HN} 上的登入沒有開始`, "err"); return; }
  const open = lgEl(".lg-open");
  open.href = j.url; open.hidden = false;
  lgEl(".lg-form").hidden = false;
  if (j.resumed) { lgMsg("剛剛那次登入還在等：已經拿到授權碼的話，直接貼上就好。"); return; }
  lgMsg("瀏覽器沒有自己打開的話，按上面的按鈕。十分鐘內完成就好。");
  openLoginPage(j.url);
}

/* the app opens it in the default browser (window.open after a network wait is blocked in the app's web view) */
function openLoginPage(url) {
  if (NATIVE) bridge.postMessage({ action: "openLogin", url });
  else { try { window.open(url, "_blank"); } catch (e) {} }
}

async function lgSubmit(e) {
  e.preventDefault();
  const a = lg.agent, code = lgEl(".lg-form input").value.trim();
  if (!a || !code) return;
  lgEl(".lg-form button").disabled = true;
  lgMsg("確認中，大約要半分鐘…");
  try {
    const j = await api(`/host/login/${a}/code`, { method: "POST", body: { code } });
    if (j.ok) {
      lg.done = true;
      lgMsg(`好了！${HN} 上的 ${aname(a)} 可以用了。`, "ok");
      lgEl(".lg-form").hidden = true; lgEl(".lg-open").hidden = true;
      await loadAgents(false);
      setTimeout(() => { if (lg.done) closeLogin(); }, 1800);
    } else {
      const why = j.error || "沒有成功";
      lgMsg(why.includes(`${HN} 登入`) ? why : why + `。可以關掉視窗，再按一次「${HN} 登入」重來。`, "err");
    }
  } catch (err) { lgMsg(err.message, "err"); lgEl(".lg-form button").disabled = false; }
}

function closeLogin() {
  const a = lg.agent;
  $("#loginBox").hidden = true;
  if (a && !lg.done) api(`/host/login/${a}/cancel`, { method: "POST" }).catch(() => {});
  lg.agent = null;
}
lgEl(".lg-x").onclick = closeLogin;
lgEl(".lg-open").onclick = (e) => { e.preventDefault(); openLoginPage(lgEl(".lg-open").href); };
lgEl(".lg-form").onsubmit = lgSubmit;

/* ------------------------------------------------------------ skills: install for Claude / Antigravity / Hermes */
const sk = { tab: "add", staged: null, places: null, busy: false, picked: new Set(), targets: new Set(JSON.parse(store.get("skTargets", "[]"))) };
const skEl = (s) => document.querySelector("#skillsBox " + s);

let skillsReturn;
function openSkills() {
  skillsReturn = document.activeElement;
  $("#skillsBox").hidden = false;
  skTab(sk.tab);
  setTimeout(() => skEl(sk.tab === "add" ? ".sk-in" : ".sk-tabs .on").focus(), 0);
}
function closeSkills() {
  if (sk.busy) return;
  $("#skillsBox").hidden = true;
  skillsReturn?.focus({preventScroll: true});
}

function skTab(tab) {
  sk.tab = tab;
  document.querySelectorAll("#skillsBox .sk-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  document.querySelectorAll("#skillsBox .sk-pane").forEach((p) => (p.hidden = p.dataset.pane !== tab));
  skEl(".sk-foot").hidden = tab !== "add";
  if (tab === "list") skLoadList();
  else if (!sk.places) skLoadPlaces();
}

async function skLoadPlaces() {
  try { sk.places = (await api("/skills?pid=" + encodeURIComponent(cur?.id || ""))).places; } catch (e) { sk.places = null; }
  if (sk.staged) skRenderFound();
}

async function skRead(src, file) {
  if (sk.busy) return;
  sk.busy = true; sk.staged = null;
  skEl(".sk-result").innerHTML = "";
  skEl(".sk-to").hidden = true;
  skEl(".sk-found").innerHTML = `<div class="pk-msg">${file ? "讀取檔案…" : /^(https?:|github\.com)/.test(src) ? "下載中…" : "讀取中…"}</div>`;
  skUpdateGo();
  try {
    if (file) {
      const r = await fetch("/api/skills/upload", { method: "POST", body: file,
        headers: { "X-AgentRoom-Token": TOKEN, "X-File-Name": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" } });
      let j = {};
      try { j = await r.json(); } catch (e) {}
      if (!r.ok) throw new Error(j.error || r.statusText);
      sk.staged = j;
    } else {
      sk.staged = await api("/skills/read", { method: "POST", body: { source: src, pid: cur ? cur.id : "" } });
    }
    sk.picked = new Set(sk.staged.skills.map((x, i) => (x.name ? i : -1)).filter((i) => i >= 0 && sk.staged.skills.length <= 6));
    if (!sk.places) await skLoadPlaces();
    skRenderFound();
  } catch (e) {
    skEl(".sk-found").innerHTML = `<div class="pk-msg err">${esc(e.message)}</div>`;
  }
  sk.busy = false;
  skUpdateGo();
}

function skRenderFound() {
  const st = sk.staged;
  if (!st) return;
  const many = st.skills.length > 1;
  skEl(".sk-found").innerHTML =
    `<div class="sk-from">來源：${esc(st.source)}${many ? ` · 找到 ${st.skills.length} 份技能，勾要裝的` : ""}</div>` +
    st.skills.map((x, i) => {
      const warn = x.warn.slice();
      if (x.scripts.length) warn.push(`內含 ${x.scripts.length} 個程式檔（${x.scripts.slice(0, 3).map(esc).join("、")}${x.scripts.length > 3 ? "…" : ""}），夥伴可能會執行它們，來源要可信`);
      return `<label class="sk-item${x.name ? "" : " off"}"><input type="checkbox" data-i="${i}" ${sk.picked.has(i) ? "checked" : ""} ${x.name ? "" : "disabled"}>` +
        `<span class="sk-body"><b${x.name ? ' class="no-i18n"' : ""}>${esc(x.name || "（沒有名稱）")}</b><small>${x.files} 個檔案 · ${kb(x.bytes)}${x.root ? " · " + esc(x.root) : ""}</small>` +
        `<span class="sk-desc">${esc(x.description || "")}</span>` +
        warn.map((w) => `<span class="sk-warn">${esc(w)}</span>`).join("") +
        `<span class="sk-warn hermes" data-chars="${x.chars}" hidden>SKILL.md 有 ${x.chars} 字，超過 ${st.hermes_limit}：Hermes 整理上下文時可能把它略掉</span>` +
        `</span></label>`;
    }).join("");
  skEl(".sk-found").querySelectorAll("input[data-i]").forEach((c) => (c.onchange = () => {
    const i = Number(c.dataset.i);
    c.checked ? sk.picked.add(i) : sk.picked.delete(i);
    skUpdateGo();
  }));
  const places = sk.places || [];
  if (!sk.targets.size) places.filter((p) => p.where === "laptop" && p.agent === "claude").forEach((p) => sk.targets.add(p.id));
  skEl(".sk-targets").innerHTML = places.length ? places.map((p) =>
    `<label class="sk-tg${sk.targets.has(p.id) ? " on" : ""}" style="--c:${color(p.agent)}" title="${esc(p.dir || "")}">` +
    `<input type="checkbox" data-t="${esc(p.id)}" ${sk.targets.has(p.id) ? "checked" : ""}><i></i>${esc(p.label)}</label>`).join("")
    : `<span class="sk-warn">讀不到安裝位置，請關掉再打開一次</span>`;
  skEl(".sk-targets").querySelectorAll("input[data-t]").forEach((c) => (c.onchange = () => {
    c.checked ? sk.targets.add(c.dataset.t) : sk.targets.delete(c.dataset.t);
    c.parentElement.classList.toggle("on", c.checked);
    store.set("skTargets", JSON.stringify([...sk.targets]));
    skUpdateGo();
  }));
  const cats = [...new Set(places.filter((p) => p.agent === "hermes").flatMap((p) => p.categories || []))].sort();
  skEl("#skCats").innerHTML = cats.map((c) => `<option value="${esc(c)}">`).join("");
  const suggested = st.skills.map((x) => x.category).find(Boolean);
  const catIn = skEl(".sk-cat input");
  catIn.placeholder = suggested || "comons";
  skEl(".sk-to").hidden = false;
  skUpdateGo();
}

function skUpdateGo() {
  const hermes = [...sk.targets].some((t) => t.endsWith(":hermes") && (sk.places || []).some((p) => p.id === t));
  skEl(".sk-cat").hidden = !hermes || !sk.staged;
  document.querySelectorAll("#skillsBox .sk-warn.hermes").forEach((w) => {
    w.hidden = !(hermes && Number(w.dataset.chars) > ((sk.staged || {}).hermes_limit || 5000));
  });
  const n = sk.picked.size, t = [...sk.targets].filter((x) => (sk.places || []).some((p) => p.id === x)).length;
  const go = skEl(".sk-go");
  go.disabled = sk.busy || !sk.staged || !n || !t;
  go.textContent = sk.busy && sk.staged ? "安裝中…" : n > 1 ? `安裝 ${n} 個` : "安裝";
}

async function skInstall() {
  if (!sk.staged || sk.busy) return;
  sk.busy = true; skUpdateGo();
  const targets = [...sk.targets].filter((x) => (sk.places || []).some((p) => p.id === x));
  skEl(".sk-result").innerHTML = `<div class="pk-msg">安裝中…${targets.some((t) => t.startsWith("host:")) ? `（${HN} 的部分要稍等）` : ""}</div>`;
  try {
    const j = await api("/skills/install", { method: "POST", body: {
      id: sk.staged.id, skills: [...sk.picked].sort((a, b) => a - b), targets, category: skEl(".sk-cat input").value.trim() } });
    const ok = j.results.filter((r) => r.ok).length;
    skEl(".sk-result").innerHTML = j.results.map((r) =>
      `<div class="sk-row ${r.ok ? "ok" : "err"}"><b>${esc(r.skill)}</b> → ${esc(r.label)}：` +
      (r.ok ? `${r.replaced ? "已更新（舊版已備份）" : "裝好了"} <small>${esc(tilde(r.path))}</small>` : esc(r.error)) + `</div>`).join("");
    if (ok) { toast(ok === j.results.length ? "技能裝好了" : `裝好 ${ok} 個，有些失敗`); sk.places = null; sl.cache = {}; skLoadPlaces(); }
  } catch (e) {
    skEl(".sk-result").innerHTML = `<div class="sk-row err">${esc(e.message)}</div>`;
  }
  sk.busy = false; skUpdateGo();
}

async function skLoadList() {
  const el = skEl(".sk-list");
  if (!sk.places) el.innerHTML = `<div class="pk-msg">讀取中…</div>`;
  try { sk.places = (await api("/skills?pid=" + encodeURIComponent(cur?.id || ""))).places; }
  catch (e) { el.innerHTML = `<div class="pk-msg err">${esc(e.message)}</div>`; return; }
  if (sk.tab !== "list") return;
  el.innerHTML = sk.places.map((p) => {
    const rows = p.error ? `<div class="sk-row err">${esc(p.error)}</div>`
      : p.skills.length ? p.skills.map((x) =>
        `<div class="sk-inst" title="${esc(x.source ? "來源：" + x.source : "")}"><div class="sk-body"><b class="no-i18n">${esc(x.category ? x.category + " / " : "")}${esc(x.name)}</b>` +
        (x.link ? `<small>連結</small>` : "") + (x.source ? `<small>CoMons 裝的</small>` : "") +
        (x.synced ? `<small>Claude App 從 claude.ai 同步（到 claude.ai 管理）</small>` : "") +
        `<span class="sk-desc">${esc(x.description || "")}</span></div>` +
        (x.synced ? "" : `<button class="sk-rm" data-t="${esc(p.id)}" data-n="${esc(x.name)}" data-c="${esc(x.category || "")}">移除</button>`) + `</div>`).join("")
      : `<div class="sk-none">還沒有技能</div>`;
    return `<div class="sk-group"><div class="sk-gh" style="--c:${color(p.agent)}"><i></i>${esc(p.label)}<small>${esc(tilde(p.dir || ""))}</small><span>${p.error ? "" : p.skills.length}</span></div>${rows}</div>`;
  }).join("");
  el.querySelectorAll(".sk-rm").forEach((b) => (b.onclick = () => skRemove(b)));
}

async function skRemove(b) {
  const place = (sk.places || []).find((p) => p.id === b.dataset.t);
  if (!place || !confirm(`從「${place.label}」移除技能「${b.dataset.n}」？\n不會真的刪掉，會移到備份資料夾。`)) return;
  b.disabled = true; b.textContent = "移除中…";
  try {
    await api("/skills/remove", { method: "POST", body: { target: b.dataset.t, name: b.dataset.n, category: b.dataset.c } });
    toast(`已移除「${b.dataset.n}」（有備份）`);
    sl.cache = {};
    skLoadList();
  } catch (e) { toast(e.message); b.disabled = false; b.textContent = "移除"; }
}

skEl(".sk-x").onclick = closeSkills;
$("#skillsBox").addEventListener("mousedown", (e) => { if (e.target.id === "skillsBox") closeSkills(); });
skEl(".sk-tabs").onclick = (e) => { const b = e.target.closest("button[data-tab]"); if (b) skTab(b.dataset.tab); };
skEl(".sk-src").onsubmit = (e) => { e.preventDefault(); const v = skEl(".sk-in").value.trim(); if (v) skRead(v); };
skEl(".sk-file").onclick = () => skEl(".sk-fi").click();
skEl(".sk-fi").onchange = () => { const f = skEl(".sk-fi").files[0]; skEl(".sk-fi").value = ""; if (f) skRead("", f); };
skEl(".sk-go").onclick = skInstall;
// a .zip / .skill dropped on the Skills window goes there, not into the message being written
$("#skillsBox").addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
$("#skillsBox").addEventListener("drop", (e) => {
  e.preventDefault(); e.stopPropagation();
  dragDepth = 0; document.body.classList.remove("dropping");
  const f = e.dataTransfer && e.dataTransfer.files[0];
  if (f) { skTab("add"); skRead("", f); }
});

/* ------------------------------------------------------------ "/" in the composer: pick a skill */
const sl = { mention: null, open: false, items: [], idx: 0, seq: 0, cache: {}, dismissed: null, data: null, q: "" };

function slashSkills() {
  if (AG[selected]?.instance) return Promise.resolve({ skills: [] });
  const key = selected + "|" + (cur ? cur.id : "") + (selected === "hermes" ? "|" + hermesProfile : "");
  const c = sl.cache[key];
  if (c && Date.now() - c.t < 60000) return c.p;
  const p = api(`/skills/menu?agent=${encodeURIComponent(selected)}&pid=${encodeURIComponent(cur ? cur.id : "")}`)
    .catch((e) => ({ skills: [], error: e.message === "not found"
      ? "CoMons 的服務還是舊版：⌘Q 結束 CoMons 再打開，就會有 skill 清單" : e.message }));
  sl.cache[key] = { t: Date.now(), p };
  p.then((d) => { if (d.error && sl.cache[key] && sl.cache[key].p === p) delete sl.cache[key]; });  // retry next time
  return p;
}

function slashQuery() {
  const inp = $("#input");
  if (inp.selectionStart !== inp.selectionEnd) return null;
  const m = /^\/([\w.-]*)$/.exec(inp.value.slice(0, inp.selectionStart));
  return m ? m[1] : null;
}

/* ------------------------------------------------------------ "@" in the composer: call someone by name */
function mentionItems() {
  const items = [];
  const names = handleNames();
  const callable = (name) => names.some(n => n.name === name);
  for (const a of ORDER) {
    const insert = [AG[a].nickname, allAgents[a]?.name, a].find(n => n && callable(n));
    if (insert) items.push({agent: a, insert, also: [a, allAgents[a]?.name || "", participantType(a)], about: issueOf(a) || (AG[a].nickname ? "Hermes" : "")});
  }
  if (ORDER.includes("hermes")) for (const p of AG.hermes.profiles || []) {
    if (p.nickname && !items.some(x => x.insert === p.nickname)) items.push({agent: "hermes", insert: p.nickname, also: ["hermes", p.id], about: "Hermes · " + p.label});
  }
  return items;
}
function updateMentions() {
  const inp = $("#input");
  const at = cur && !runs.length && !hostOffline(cur) && inp.selectionStart === inp.selectionEnd && Assign.typing(inp.value, inp.selectionStart);
  // A custom companion reads a single @name as plain text, so don't offer one.
  if (!at || (!paired && !plan && AG[selected]?.custom && !Assign.scan(inp.value, handleNames()).some(x => x.name))) return false;
  const q = at.query.toLowerCase();
  const score = (x) => x.insert.toLowerCase().startsWith(q) ? 0 : x.also.some(n => n.toLowerCase().startsWith(q)) ? 1 : 2;
  const items = mentionItems().filter(x => score(x) < 2).sort((a, b) => score(a) - score(b));
  if (!items.length || (items.length === 1 && [items[0].insert, ...items[0].also].some(n => n.toLowerCase() === q))) return false;
  if (sl.dismissed === inp.value) return true;
  const prev = sl.mention?.query === at.query ? sl.items[sl.idx]?.insert : null;
  ++sl.seq;
  Object.assign(sl, {dismissed: null, mention: at, items, idx: Math.max(0, items.findIndex(x => x.insert === prev))});
  renderSlash();
  return true;
}
function renderMentions(el) {
  el.setAttribute("aria-label", "點名");
  el.innerHTML = `<div class="sl-head">要交給誰？<span>↑↓ 選擇 · Enter 插入 · Esc 關閉</span></div><div class="sl-list">` + sl.items.map((x, i) =>
    `<div class="sl-opt who-opt${i === sl.idx ? " on" : ""}" role="option" aria-selected="${i === sl.idx}" data-i="${i}" style="--c:${color(x.agent)}">` +
    `<span class="tiny">${portrait(x.agent)}</span><b class="no-i18n">@${esc(x.insert)}</b>${awayOf(x.agent)}<span class="d">${esc(x.about)}</span></div>`).join("") + `</div>`;
}
function chooseMention(x) {
  const inp = $("#input"), {at} = sl.mention;
  const after = inp.value.slice(inp.selectionStart).replace(/^[^\S\n]+/, "");
  const head = inp.value.slice(0, at) + "@" + x.insert + " ";
  inp.value = head + after;
  inp.setSelectionRange(head.length, head.length);
  closeSlash();
  if (assign.off) { assign = newAssign(); draftApproval = null; }
  autosize(); inp.focus();
}

async function updateSlash() {
  if (updateMentions()) return;
  if (sl.mention) closeSlash();
  const q = slashQuery();
  if (q === null || paired || AG[selected]?.custom || runs.length || !cur) { sl.dismissed = null; return closeSlash(); }
  if (sl.dismissed === $("#input").value) return;
  sl.dismissed = null;
  const seq = ++sl.seq;
  if (!sl.open) { sl.data = null; sl.items = []; sl.q = q; renderSlash(); }
  const d = await slashSkills();
  if (seq !== sl.seq || slashQuery() === null) return;
  const ql = q.toLowerCase();
  const score = (x) => { const n = x.name.toLowerCase(); return n.startsWith(ql) ? 0 : n.includes(ql) ? 1 : 2; };
  const items = d.skills.filter((x) => !ql || score(x) < 2 || (ql.length > 1 && (x.description || "").toLowerCase().includes(ql)));
  items.sort((a, b) => score(a) - score(b));
  // new text typed: the best match is selected; same text (e.g. the list reloaded): keep the choice
  const prev = q === sl.q && sl.data && sl.items[sl.idx] ? sl.items[sl.idx].name : null;
  sl.data = d; sl.items = items; sl.q = q;
  sl.idx = prev ? Math.max(0, items.findIndex((x) => x.name === prev)) : 0;
  renderSlash();
}

function renderSlash() {
  const el = $("#slashMenu");
  if (sl.mention) renderMentions(el);
  else renderSkills(el);
  el.hidden = false; sl.open = true;
  const on = el.querySelector(".sl-opt.on");
  if (on) on.scrollIntoView({ block: "nearest" });
  el.querySelectorAll(".sl-opt").forEach((o) => {
    // mousemove, not mouseenter: rows redrawn under a resting pointer must not steal the keyboard's choice
    o.onmousemove = () => { if (sl.idx === Number(o.dataset.i)) return; sl.idx = Number(o.dataset.i); el.querySelectorAll(".sl-opt").forEach((x) => x.classList.toggle("on", x === o)); };
    o.onclick = () => chooseSlash(sl.items[Number(o.dataset.i)]);
  });
  const add = el.querySelector("[data-add]");
  if (add) add.onclick = () => { closeSlash(); openSkills(); };
}

function renderSkills(el) {
  const d = sl.data;
  const who = aname(selected);
  el.setAttribute("aria-label", "技能");
  let body;
  if (!d) body = `<div class="sl-msg">正在看 ${esc(who)} 會什麼…</div>`;
  else if (d.error && !d.skills.length) body = `<div class="sl-msg err">${esc(d.error)}</div>`;
  else if (!d.skills.length) body = `<div class="sl-msg">${esc(who)} 還沒有技能</div><button class="sl-add" data-add>＋ 加入技能…</button>`;
  else if (!sl.items.length) body = `<div class="sl-msg">找不到「${esc(sl.q)}」這份技能，按 Enter 會照原樣送出</div>`;
  else body = sl.items.map((x, i) =>
    `<div class="sl-opt${i === sl.idx ? " on" : ""}" role="option" aria-selected="${i === sl.idx}" data-i="${i}">` +
    `<b>/${esc(x.name)}</b>${x.scope === "個人" ? "" : `<span class="tag">${esc(x.scope)}</span>`}` +
    `<span class="d">${esc(x.description || "")}</span></div>`).join("");
  const where = d && d.place ? (d.place.startsWith("host:") ? HN : LN) : "";
  el.innerHTML = `<div class="sl-head">${esc(who)} 會的技能${where ? ` · ${where}` : ""}<span>↑↓ 選擇 · Enter 插入 · Esc 關閉</span></div><div class="sl-list">${body}</div>`;
  el.style.setProperty("--c", color(selected));
}

function closeSlash() {
  sl.seq++;
  if (!sl.open) return;
  sl.open = false;
  sl.mention = null;
  $("#slashMenu").hidden = true;
}

function chooseSlash(x) {
  if (!x) return;
  if (sl.mention) return chooseMention(x);
  const inp = $("#input");
  const after = inp.value.slice(inp.selectionStart).replace(/^[\w.-]*/, "").replace(/^\s*/, "");
  inp.value = `/${x.name} ` + after;
  const pos = x.name.length + 2;
  inp.setSelectionRange(pos, pos);
  closeSlash();
  autosize(); inp.focus();
}

function slashKey(e) {
  if (!sl.open || e.isComposing || e.keyCode === 229) return false;
  const n = sl.items.length;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    if (!n) return false;
    e.preventDefault();
    sl.idx = (sl.idx + (e.key === "ArrowDown" ? 1 : -1) + n) % n;
    renderSlash();
    return true;
  }
  if ((e.key === "Enter" || e.key === "Tab") && !e.shiftKey && n) {
    e.preventDefault();
    chooseSlash(sl.items[sl.idx]);
    return true;
  }
  if (e.key === "Escape") {
    e.preventDefault();
    sl.dismissed = $("#input").value;
    closeSlash();
    return true;
  }
  return false;
}
$("#slashMenu").addEventListener("mousedown", (e) => e.preventDefault());  // keep the caret in the box

/* show a file of the project in Finder; for a host project only its synced copy on the laptop can be shown */
function reveal(path) {
  if (onHost()) {
    if (cur.local && (path === cur.path || path.startsWith(cur.path + "/"))) path = cur.local + path.slice(cur.path.length);
    else { toast(`在 ${HN} 上：${tilde(path)}（${LN} 上沒有副本）`); return; }
  }
  if (NATIVE) bridge.postMessage({ action: "reveal", path }); else toast(path);
}

async function removeProject(id) {
  const p = projects.find((x) => x.id === id);
  if (!p || !confirm(`把「${p.name}」從清單移除？\n資料夾和對話都會保留。`)) return;
  try {
    await api("/projects/" + id, { method: "DELETE" });
    const files = projectDrafts.get(id)?.files || [];
    for (const file of files) if (file.url) URL.revokeObjectURL(file.url);
    projectDrafts.delete(id);
    if (cur?.id === id) {
      clearPending();
      $("#input").value = "";
      draftApproval = null;
      assign = newAssign();
      cur = null;
      showEmpty();
    }
    loadProjects();
  } catch (e) { toast(e.message); }
}

function showEmpty() {
  closeComposerMenu();
  ++projectRequest;
  Teams.set(null,true);
  $("#journalBtn").hidden = true;
  $("#msgs").hidden = true; $("#empty").hidden = false; $("#composer").hidden = true; $("#resetBtn").hidden = $("#pastBtn").hidden = true;
  $("#previewBtn").hidden = true; $("#preview").hidden = true; document.body.classList.remove("previewing", "pv-wide");
  $("#msgs").innerHTML = ""; $("#pname").textContent = ""; $("#ppath").textContent = ""; document.body.classList.remove("fresh");
  selectAgentStatuses();
  sk.places = null;
  hermesProfile = ""; renderAgentStatus();  // no project: the Hermes agent picker shows the default one
}

// Keep drafts in this window only. Retain each upload object so completion while
// another project is open updates the right attachment, without re-uploading it.
const projectDrafts = new Map();
const returningMode = mode => ["checking", "nogit", "worktree", "direct"].includes(mode) ? "checking" : mode;
function switchComposer(id) {
  const input = $("#input");
  if (cur) {
    const team = Teams.leaveDraft();
    if (input.value || pending.length || team || paired) {
      // Preserve literal @names and intended recipients, never a previous write grant.
      const resume = assign.resume && {...assign.resume, paired: returningMode(assign.resume.paired), access: new Map()};
      projectDrafts.set(cur.id, {
        text: input.value, files: pending, selected, participants, paired, team, approval: draftApproval,
        assign: {...assign, access: new Map(), resume}
      });
    }
  }
  ++repositoryCheck;
  const saved = projectDrafts.get(id);
  projectDrafts.delete(id);
  closeSlash();
  input.value = saved?.text || "";
  pending = saved?.files || [];
  renderPending();
  assign = saved?.assign || newAssign();
  draftApproval = saved?.approval || null;
  if (saved) selected = saved.selected;
  participants = saved?.participants || [];
  directWriter = repoHint = "";
  // Recheck Git and ask again before allowing any direct edit in a non-Git folder.
  paired = returningMode(saved?.paired) || false;
  if (draftApproval?.group === "direct") draftApproval = {...draftApproval, group:"worktree", writer:undefined};
  if (draftApproval?.group === "steps") draftApproval.recheckSteps = true;
  return saved;
}

let projectRequest = 0;
async function openProject(id) {
  const request = ++projectRequest;
  closeComposerMenu();
  closeModes();
  closeAgentPopover();
  document.body.classList.remove("drawer");
  let j, catalog;
  try { [j, catalog] = await Promise.all([api(`/projects/${id}/messages`), api("/agents", {}, id)]); }
  catch (e) { toast(e.message); return; }
  if (request !== projectRequest) return;
  if (es) { es.close(); es = null; }
  const changed = cur?.id !== id;
  const saved = changed && switchComposer(id);
  reviewCache.clear();
  cur = j.project; msgs = j.messages; runs = j.runs; anyPast = j.past;
  LiveTask.setPaused(j.paused);
  nextPrompt = j.next_prompt;
  Teams.set(j.teams, changed, saved?.team);
  chatPolicy = j.policy;
  hermesProfile = j.hermes_profile || "";
  sk.places = null;
  showAgentStatus(catalog);
  store.set("project", id);
  if (NATIVE) bridge.postMessage({ action: "viewing", pid: id });  // no notification for the project on screen
  $("#msgs").hidden = false; $("#empty").hidden = true; $("#composer").hidden = false;
  $("#previewBtn").hidden = false;
  pv.info = null; pv.url = "";
  if (store.get("pvOpen", "") && window.innerWidth > 760) openPreview();
  else { setPreviewOpen(false); pvEl(".pv-frame").removeAttribute("src"); pvEl(".pv-stage").classList.remove("loaded"); }
  $("#pname").textContent = cur.name;
  renderPath();
  renderProjects();
  render();
  connect(id);
  if (changed && paired === "checking") {
    if (hasGroup("worktree")) selectWorktrees(false, participants.filter(a => eligible("worktree").includes(a)), true);
    else { paired = false; renderComposer(); }
  }
  fitInput();
  $("#input").focus();
  loadProjects().catch(() => {});  // the folder just left may be busy, or waiting
}

// Events only cover the folder on screen. Look in on the others while someone works or waits there.
setInterval(() => {
  if (!document.hidden && projects.some(p => p.id !== cur?.id && (p.running || p.waiting))) loadProjects().catch(() => {});
}, 3000);

function connect(id) {
  es = new EventSource(`/api/projects/${id}/events?t=${encodeURIComponent(TOKEN)}`);
  es.onmessage = (e) => {
    if (!cur || cur.id !== id) return;
    const ev = JSON.parse(e.data);
    if ("next_prompt" in ev) nextPrompt = ev.next_prompt;
    if (ev.type === "next_prompt") renderComposer();
    else if (ev.type === "team" || ev.type === "task") {
      LiveTask.setPaused(ev.paused);
      msgs = ev.messages; runs = liveRuns(ev.runs);
      Teams.set(ev.teams);
      render();
      loadProjects();
    } else if (ev.type === "sync") {
      LiveTask.setPaused(ev.paused);
      Teams.set(ev.teams);
      chatPolicy = ev.policy;
      policyManager.sync(id, ev.policy);
      reviewCache.clear();
      msgs = ev.messages; runs = liveRuns(ev.runs); render();
      refreshAgentPopover();
      refreshSettingsAsk();
    } else if (ev.type === "policy_changed") {
      agentStatusRevision++;
      chatPolicy = ev.policy;
      policyManager.sync(id, ev.policy);
      renderComposer();
      refreshAgentPopover();
      refreshSettingsAsk();
    } else if (ev.type === "agents_changed") {
      loadAgents(false);
      if (!$("#settingsPage").hidden) customManager.refresh();
    } else if (ev.type === "review") {
      reviewCache.set(ev.review.id, {review: ev.review});
      render();
    } else if (ev.type === "turn_start") {
      LiveTask.setPaused(null);
      nextPrompt = null;
      if (!msgs.find((m) => m.id === ev.message.id)) msgs.push(ev.message);
      runs = liveRuns(ev.runs);
      render(); loadProjects();
    } else if (ev.type === "delta" || ev.type === "tool") {
      const r = runs.find(r => r.run_id === ev.run_id);
      if (!r) return;
      takeStep(r, ev);
      queueLive();
    } else if (ev.type === "stuck") {
      const r = runs.find(r => r.run_id === ev.run_id);
      if (!r) return;
      r.stuck = ev.times;
      queueLive();
    } else if (["approval_requested", "approval_responding", "approval_resolved", "approval_cancelled"].includes(ev.type)) {
      const run = runs.find(r => r.run_id === ev.run_id);
      if (!run) return;
      const a = ev.approval;
      takeApproval(run, ev);
      renderSwitch(); renderRunStatus();
      if (LiveTask.lead()) LiveTask.render(addressedDraft($("#input").value.trim()));
      const list = document.getElementById("live-" + run.run_id)?.querySelector(".live-approvals");
      if (list) {
        const box = $("#msgs");
        const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
        const answered = !!list.querySelector(`.approval[data-approval="${CSS.escape(a.approval_id)}"]`) && a.status !== "pending";
        fillApprovals(list, run, a.approval_id);
        if (answered) holdOthers();
        if (nearBottom) box.scrollTop = box.scrollHeight;
      }
      queueLive();
    } else if (ev.type === "turn_end") {
      runs = runs.filter(r => r.run_id !== ev.run_id);
      if (ev.next) runs.push(ev.next);
      if (!msgs.find((m) => m.id === ev.message.id)) msgs.push(ev.message);
      render(); loadProjects();
      if (!ev.message.error && !ev.message.stopped) cheer(document.querySelector(`#switch [data-a="${CSS.escape(speakerId(ev.message))}"] .ch`));
      if (ev.message.error && /登入/.test(ev.message.error)) loadAgents(true);
      if (!$("#preview").hidden) {  // the agent may have changed the page: show the new version
        loadPreviewInfo();
        if (pvEl(".pv-auto").checked) reloadPreview();
      }
    } else if (ev.type === "reset") {
      LiveTask.setPaused(null);
      Teams.set(null, true);
      paired = false;
      if (msgs.length) anyPast = true;
      msgs = []; runs = []; render();
    }
  };
  // EventSource reconnects automatically. Each subscription starts with a fresh sync.
}

async function stopRun(runId) {
  try { await api(`/projects/${cur.id}/stop`, { method: "POST", body: { run_id: runId } }); }
  catch (e) { toast(e.message); }
}

$("#msgs").addEventListener("click", e => {
  const decision = e.target.closest(".approval button[data-decision]");
  if (decision) return submitApproval(decision);
  const clip = e.target.closest("[data-unclip]");
  if (clip) {
    const all = clip.parentElement.classList.toggle("all");
    clip.textContent = all ? "收起" : unclipText(+clip.dataset.lines);
    return;
  }
  const help = e.target.closest("[data-help]");
  if (help) return helpWith(help);
  const card = e.target.closest("[data-fold], .folded .said")?.closest("[data-reply]");
  if (card && (e.target.closest("[data-fold]") || (!e.target.closest("a, button, summary, .err-box") && !String(getSelection())))) return foldReply(card);
  if (e.target.closest("[data-relieve]")) return $("#taskChange").click();
  const button = e.target.closest("[data-stop]");
  if (button) stopRun(button.dataset.stop);
});

/* Everyone who can be called with @: built-in names, Hermes nicknames, and companions you added. */
function handleNames() {
  const aliases = agentOrder.filter(a => !allAgents[a].custom).flatMap(agent => [agent, allAgents[agent].name].map(name => ({name, agent})));
  for (const agent of ORDER) {
    const name = AG[agent].nickname;
    if (name) aliases.push({name, agent, nickname: name, nicknameKey: AG[agent].nickname_key});
  }
  for (const profile of AG.hermes.profiles || []) {
    if (profile.nickname) aliases.push({name: profile.nickname, agent: "hermes", nickname: profile.nickname,
      nicknameKey: profile.nickname_key});
  }
  const custom = ORDER.filter(a => AG[a].custom).flatMap(agent => [...new Set([agent, AG[agent].name])].map(name => ({name, agent, custom: true})));
  // A display name can repeat. Its ID still works.
  const taken = (n) => aliases.some(x => x.name.toLowerCase() === n.name.toLowerCase())
    || custom.some(x => x.agent !== n.agent && x.name.toLowerCase() === n.name.toLowerCase());
  return [...aliases, ...custom.filter(n => !taken(n))];
}

/* Different work for different companions. Every step runs like a message to that companion alone. */
function planDraft({context, steps, unknown}, text) {
  return {text, context, unknown, steps: steps.map(({name, text: task}, i) => {
    const agent = (name.agent === "hermes" && !name.nickname && paired && participants.find(a => participantType(a) === "hermes")) || draftAgent(name);
    const key = name.nicknameKey || AG[agent]?.nickname_key || agent;
    // A grant belongs to this job, not to whichever job becomes e.g. Claude's first.
    const slot = JSON.stringify([cur?.id, i, agent, key, context, task]);
    const access = assign.access.get(slot) || "read";
    const info = recipientApproval(agent, key), read = access === "read";
    // An older Hermes that takes over from someone asks once before it starts.
    const mode = read ? "readonly" : i && info?.mode === "legacy_hermes" ? "legacy_handoff" : info?.mode;
    const state = stateOf(agent);
    const error = !agent ? "有好幾個 Hermes，請用它的暱稱。"
      : allAgents[participantType(agent)]?.enabled === false ? "目前關閉，請先到設定打開。"
      : !ORDER.includes(agent) ? "這位夥伴不能在這個資料夾工作。"
      : state && !["ok", "checking"].includes(state) ? (issueText[state] || "連不上") + "，請先處理或換一位。"
      : !task ? "還沒寫要做什麼。"
      : read && AG[agent].custom ? "自己加的夥伴沒辦法限制成只看。"
      : read && !eligible("analysis").includes(agent) ? "這位現在沒辦法限制成只看。"
      : mode === "ssh_unavailable" ? "現在連不上，請檢查那台電腦的連線後再試。" : "";
    return {agent, key, slot, access, mode, error, text: task, called: name.name, nickname: name.nickname,
      name: name.nickname || aname(agent) || name.name, revision: read ? (onHost() ? groupRevision : undefined) : info?.remote_revision};
  })};
}
function planIssue(draft) {
  if (draft.steps?.length > MAX_STEPS) return `一次最多分派 ${MAX_STEPS} 段。`;
  if (draft.unknown?.length) return "有 @ 對不到夥伴，請先選一位或當成一般文字。";
  const bad = draft.steps?.find(s => s.error);
  return bad ? `${bad.name}：${bad.error}` : "";
}

function addressedDraft(text) {
  if (Teams.current() || paired === "team") return {mode:"team", agents:Teams.members(), text};
  const hermesAgent = participants.find(a => participantType(a) === "hermes");
  const manual = paired ? {mode: paired, agents: participants, mentionKey: AG[hermesAgent]?.nickname_key, text} : {text};
  if (assign.off) return {...manual, literal: true};
  const parsed = Assign.parse(text, handleNames(), assign.plain);
  if (parsed.steps) return planDraft(parsed, text);
  if (!paired && AG[selected]?.custom) return {text};

  const {known, unknown} = parsed;
  // Don't silently send a partly addressed message to one agent or the previous group.
  if (unknown.length && known.length + unknown.length > 1) return {...manual, unknown, known};
  if (known.length > 1) {
    const agents = known.map(x => x.name.agent);
    const index = agents.findIndex(a => participantType(a) === "hermes");
    const hermes = known[index]?.name;
    if (hermes?.agent === "hermes" && !hermes.nickname) {
      const operation = ["checking", "nogit", "worktree"].includes(paired) ? "worktree" : "analysis";
      const available = eligible(operation).filter(a => participantType(a) === "hermes");
      const chosen = paired ? participants.find(a => available.includes(a)) : available.includes(selected) && selected;
      agents[index] = chosen || (available.length === 1 ? available[0] : "hermes");
    }
    const address = known.map(x => x.name.name.toLowerCase()).join("\n");
    return {mode: paired || "analysis", agents, mention: hermes?.nickname,
      mentionKey: hermes && (hermes.nicknameKey || AG[agents[index]]?.nickname_key), address,
      text: text.slice(known.at(-1).end).replace(/^[\s,:：，、]+/, "")};
  }
  if (paired) return {...manual, note: known.length === 1 && "現在是多人模式，選到的每一位都會收到這句話。"};
  if (known.length) {
    const {at, end, name} = known[0];
    const rest = text.slice(end);
    if (!at && (!rest || /^[\s,:：，、]/.test(rest))) {
      return {handle: name, text: rest.replace(/^[\s,:：，、]+/, "")};
    }
    return {handle: name, text: at ? text : rest.trim(), canUndo: true,
      note: `這句話會交給 ${esc(name.nickname || aname(draftAgent(name)) || name.name)}。`};
  }
  const lost = unknown.find(x => x.word && !x.at);
  return {text, note: lost && `沒有夥伴叫「${esc(lost.word.slice(0, 24))}」，整句會交給 ${esc(aname(selected))}。`};
}

// A slow reply belongs to the submitted draft, never to the next message.
// Keep displaced drafts in this tab, scoped to their original project.
const failedDrafts = [];
let lastSubmission = 0;
const composerEmpty = () => !$("#input").value && !pending.length;

function restoreDraft(saved) {
  if (saved.recipient) pick(saved.agent);
  $("#input").value = saved.raw;
  pending = saved.attachments;
  draftApproval = saved.approval;
  assign = saved.assign;
  renderPending();
  autosize();
  if (saved.recipient && draftApproval) {
    draftApproval.key = saved.recipient;
    draftApproval.agent = saved.agent;
  }
}

$("#restoreDraft").onclick = () => {
  const index = failedDrafts.findIndex(d => d.pid === cur?.id);
  if (index < 0 || !composerEmpty()) return;
  restoreDraft(failedDrafts.splice(index, 1)[0]);
  $("#input").focus();
};

async function send(reviewed = null) {
  if (!cur) return;
  // A different run can start in another window while the review is open.
  const approvedDraft = reviewed && addressedDraft($("#input").value.trim());
  if (reviewed && reviewed !== reviewKey(approvedDraft)) {
    return toast("分工已變更，請確認新的步驟再送出。");
  }
  if (Teams.current()) return runs.length ? notYet() : Teams.show(Teams.current().id);
  if (runs.length) {
    if (!runs[0].analysis) {
      try { await api(`/projects/${cur.id}/stop`, {method: "POST", body: {request_id: runs[0].request_id}}); }
      catch (e) { toast(e.message); }
    }
    return;
  }
  const input = $("#input");
  let text = !paired && AG[selected]?.custom ? input.value : input.value.trim();
  if (pending.some((p) => p.status === "up")) { toast("檔案還在上傳，好了再送"); return; }
  const files = pending.filter((p) => p.status === "ok").map((p) => ({ name: p.name, path: p.path }));
  if (!text.trim() && !files.length) return;
  if (!LiveTask.canSend()) return;
  if (hostOffline(cur)) { toast("先重新連上這個資料夾所在的電腦。"); return; }
  if (paired === "team") return Teams.submit(text, files);
  const draft = approvedDraft || addressedDraft(text);
  if (!draft.steps && ["checking", "nogit"].includes(paired)) return;
  const destination = draftTarget(draft);
  if (changedRecipient(destination)) return toast(recipientChanged);
  if (draftApproval && draftApproval.revision !== chatPolicy?.revision) {
    draftApproval.revision = chatPolicy?.revision;
    renderComposer();
    return toast(policyChanged);
  }
  let target;
  const issue = planIssue(draft);
  if (issue) return toast(issue);
  if (draft.steps) {
    if (draftApproval?.pid === cur.id && (draftApproval.mode !== destination.mode || draftApproval.remoteRevision !== destination.remoteRevision)) {
      draftApproval.mode = destination.mode;
      draftApproval.remoteRevision = destination.remoteRevision;
      return toast(modeChanged);
    }
    if (!reviewed) return reviewPlan();
    target = {context: draft.context, steps: draft.steps.map(s => ({
      agent: AG[s.agent].instance ? "hermes" : s.agent, instance: AG[s.agent].instance, mention: s.nickname, text: s.text,
      readonly: s.access === "read", expected_recipient: s.key, expected_approval: s.mode, expected_remote_revision: s.revision}))};
    text = draft.text;
  } else if (draft.mode) {
    if (!validGroup(draft.mode, draft.agents, directWriter)) return toast("要選兩到四位準備好的夥伴。");
    if (onHost() && (!groupRevision || (draftApproval?.pid === cur.id && draftApproval.remoteRevision !== groupRevision))) {
      await loadAgents(true);
      if (draftApproval?.pid === cur?.id) draftApproval.remoteRevision = groupRevision;
      return toast("另一台電腦的狀態變了，看一下旁邊的提示再送出。");
    }
    if (!paired && !confirm(I18N.t("這次請點名的夥伴一起看？取消會保留草稿。"))) return;
    target = { agents: draft.agents, mode: draft.mode, writer: directWriter, mention: draft.mention,
      expected_recipient: draft.mentionKey, expected_remote_revision: destination.remoteRevision };
    text = draft.text;
  } else {
    const handle = draft.handle;
    const {agent, key, mode} = destination;
    if (!agent) return toast("有好幾個 Hermes，請選一個或用它的暱稱。");
    if (!ORDER.includes(agent)) return toast("這位夥伴不能在這個資料夾工作。");
    if (mode === "ssh_unavailable") {
      await loadAgents(true);
      return toast("另一台電腦的狀態變了，看一下旁邊的提示再送出。");
    }
    if (draftApproval?.pid === cur.id && (draftApproval.mode !== mode || draftApproval.remoteRevision !== destination.remoteRevision)) {
      draftApproval.mode = mode;
      draftApproval.remoteRevision = destination.remoteRevision;
      return toast(modeChanged);
    }
    if (handle) {
      pick(agent);
      text = draft.text;
    }
    target = { agent: AG[agent]?.instance ? "hermes" : agent, instance: AG[agent]?.instance,
      mention: handle?.nickname, literal: draft.literal, expected_recipient: key, expected_approval: mode,
      expected_remote_revision: destination.remoteRevision };
  }
  if (!text.trim() && !files.length) return;
  toLatest();
  const submission = ++lastSubmission;
  const project = projectRequest;
  const saved = {pid: cur.id, raw: input.value, approval: draftApproval, assign, liveFallback: LivePlan.backup(),
    attachments: pending.map(p => ({...p, url: null}))};
  // Uploaded images can be displayed from their project path on recovery.
  clearPending();
  input.value = ""; autosize();
  try {
    await api(`/projects/${saved.pid}/send`, { method: "POST", body: {
      ...target, text, files, ui_language: I18N.lang, expected_policy_revision: chatPolicy?.revision,
      live_fallback: saved.liveFallback
    } });
  } catch (e) {
    if (cur?.id === saved.pid && project === projectRequest && submission === lastSubmission && composerEmpty()) {
      restoreDraft(saved);
    } else {
      failedDrafts.push(saved);
      if (cur?.id !== saved.pid) return;
      renderComposer();
    }
    toast(e.message);
    if (e.status === 409) {
      if (e.message === policyChanged && cur?.id === saved.pid) {
        const current = await api(`/projects/${saved.pid}/approval-policy`).catch(() => null);
        if (!current || project !== projectRequest) return;
        chatPolicy = current;
        if (saved.approval && draftApproval === saved.approval) saved.approval.revision = current.revision;
        renderComposer();
      }
      await loadAgents(false);
      if ((e.message === modeChanged || e.recheck) && saved.approval && draftApproval === saved.approval && input.value === saved.raw) {
        const current = draftTarget(addressedDraft(saved.raw.trim()));
        if (!changedRecipient(current)) {
          saved.approval.mode = current.mode;
          saved.approval.remoteRevision = current.remoteRevision;
          // A new pairing changes both revisions. The retry already asks for a second look.
          if (e.recheck && onHost() && chatPolicy?.mode === "manual") saved.approval.revision = chatPolicy.revision;
        }
      }
    }
  }
}

// Parallel work can't take in a message halfway. It stays in the box, and this says what to do.
function notYet() {
  if (composerEmpty()) return;
  const waiting = runs.filter(awaitingApproval);
  toast(waiting.length ? `還沒送出。${waiting.map(speaker).join("、")} 在等你決定，請先按卡片上的按鈕。`
    : `還沒送出。${runs.map(speaker).join("、")} 做完後再按一次 Enter，或先按停止。`, 5000);
}

async function resetChat() {
  if (!cur || runs.length) return;
  if (!confirm("開始新對話？\n目前的對話會收進「以前的對話」，夥伴都從頭開始。")) return;
  try { await api(`/projects/${cur.id}/reset`, { method: "POST" }); msgs = []; render(); } catch (e) { toast(e.message); }
}

function fitInput() {
  const t = $("#input");
  t.style.height = "auto";
  if (t.value) t.style.height = Math.min(t.scrollHeight, 220) + "px";  // empty: one line, however long the placeholder is
}
window.addEventListener("resize", fitInput);
function autosize() {
  renderComposer();
  fitInput();
}

/* ------------------------------------------------------------ browser preview
   Project pages come from the service's preview port (a separate origin: the page can't reach the
   CoMons token or API); dev servers and other sites load by their own URL. */
const pv = { info: null, url: "" };
const pvEl = (s) => $("#preview").querySelector(s);
const isDevURL = (u) => {
  try {
    const x = new URL(u);
    return /^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])$/.test(x.hostname) && x.port !== location.port;
  } catch (e) { return false; }
};

async function loadPreviewInfo() {
  if (!cur) return;
  const id = cur.id;
  try {
    const j = await api(`/projects/${id}/preview`);
    if (!cur || cur.id !== id) return;
    pv.info = j;
    const dl = $("#pvPages");
    dl.innerHTML = j.pages.map((p) => `<option value="${esc(p)}">`).join("");
    // dev-server URLs the agents mentioned, newest first
    const seen = new Set();
    for (const m of msgs.slice().reverse()) {
      for (const u of String(m.text || "").match(/https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?[^\s)<>"'`]*/g) || []) {
        if (isDevURL(u) && !seen.has(u) && seen.size < 8) { seen.add(u); dl.insertAdjacentHTML("afterbegin", `<option value="${esc(u)}">`); }
      }
    }
  } catch (e) { pv.info = { port: null, pages: [], why: e.message }; }
}

/* what the address box says → the URL to load */
function previewURL(addr) {
  let a = String(addr || "").trim();
  if (!a) return "";
  if (/^https?:\/\//i.test(a)) return a;
  if (/^file:\/\//i.test(a)) a = decodeURIComponent(a.slice(7));
  if (/^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(:\d+)?(\/|$)/i.test(a) || /^[\w.-]+:\d+(\/|$)/.test(a)) return "http://" + a;
  const looksFile = /\.(html?|svg|png|jpe?g|gif|webp|pdf|txt|json|md)([?#].*)?$/i.test(a) || a.startsWith("/") || a.startsWith("./") || !a.includes(".");
  if (!looksFile && /^[\w-]+(\.[\w-]+)+(\/|$)/.test(a)) return "https://" + a;
  // a file of the project: absolute paths inside the project (or its synced copy) become relative
  for (const root of [cur && cur.path, cur && cur.local].filter(Boolean)) {
    if (a === root) a = "";
    else if (a.startsWith(root + "/")) a = a.slice(root.length + 1);
  }
  a = a.replace(/^\.?\//, "");
  if (!pv.info || !pv.info.port) return "";
  const [path, rest] = a.split(/(?=[?#])/);
  return `http://${location.hostname}:${pv.info.port}/${cur.id}/${encodeURI(path || "").replace(/#/g, "%23")}${rest || ""}`;
}

function setPreviewOpen(on) {
  $("#preview").hidden = !on;
  $("#previewBtn").classList.toggle("on", on);
  document.body.classList.toggle("previewing", on);
  store.set("pvOpen", on ? "1" : "");
  if (!on) document.body.classList.remove("pv-wide");
}

async function openPreview(addr) {
  if (!cur) return;
  setPreviewOpen(true);
  if (!pv.info) await loadPreviewInfo();
  if (addr == null) addr = store.get("pv." + cur.id, "") || (pv.info && pv.info.pages[0]) || "";
  pvEl(".pv-addr").value = addr;
  navPreview();
}

function navPreview() {
  const addr = pvEl(".pv-addr").value.trim();
  const url = previewURL(addr);
  const why = pvEl(".pv-why");
  why.textContent = "";
  if (cur) store.set("pv." + cur.id, addr);
  if (!url) {
    pv.url = "";
    pvEl(".pv-frame").removeAttribute("src");
    pvEl(".pv-stage").classList.remove("loaded");
    if (addr && pv.info && pv.info.why) why.textContent = pv.info.why;
    return;
  }
  pv.url = url;
  pvEl(".pv-frame").src = url;
  pvEl(".pv-stage").classList.add("loaded");
  if (!isDevURL(url) && !(pv.info && pv.info.port && url.includes(`:${pv.info.port}/`)))
    why.textContent = "一片空白？有些網站不讓別人內嵌，按「外開」";
}

function reloadPreview() {
  if (!pv.url) return;
  const f = pvEl(".pv-frame");
  f.src = "about:blank";
  setTimeout(() => { f.src = pv.url; }, 30);
}

function externalPreview() {
  const url = pv.url || previewURL(pvEl(".pv-addr").value);
  if (!url) return toast("先輸入要預覽的網頁");
  window.open(url, "_blank", "noopener");  // in the Mac app this goes to the default browser
}

$("#previewBtn").onclick = () => ($("#preview").hidden ? openPreview() : setPreviewOpen(false));
pvEl(".pv-bar").onsubmit = (e) => { e.preventDefault(); navPreview(); pvEl(".pv-addr").blur(); };
pvEl(".pv-addr").addEventListener("change", () => {  // picked from the suggestions
  if (previewURL(pvEl(".pv-addr").value) !== pv.url) navPreview();
});
pvEl(".pv-reload").onclick = reloadPreview;
pvEl(".pv-ext").onclick = externalPreview;
pvEl(".pv-x").onclick = () => setPreviewOpen(false);
pvEl(".pv-wide").onclick = () => document.body.classList.toggle("pv-wide");
pvEl(".pv-size").onclick = () => {
  const phone = pvEl(".pv-stage").classList.toggle("phone");
  pvEl(".pv-size").textContent = phone ? "手機" : "桌面";
  store.set("pvPhone", phone ? "1" : "");
};
pvEl(".pv-auto").checked = store.get("pvAuto", "1") === "1";
pvEl(".pv-auto").onchange = (e) => store.set("pvAuto", e.target.checked ? "1" : "");
if (store.get("pvPhone", "")) { pvEl(".pv-stage").classList.add("phone"); pvEl(".pv-size").textContent = "手機"; }
(function grip() {
  const w = Number(store.get("pvW", 0));
  if (w) $("#preview").style.setProperty("--pv-w", w + "px");
  pvEl(".pv-grip").addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const g = e.target; g.setPointerCapture(e.pointerId);
    document.body.classList.add("pv-drag");  // the iframe would swallow the pointer otherwise
    const move = (ev) => {
      const px = Math.min(Math.max(320, window.innerWidth - ev.clientX), window.innerWidth - 360);
      $("#preview").style.setProperty("--pv-w", px + "px");
      store.set("pvW", String(Math.round(px)));
    };
    const up = () => { document.body.classList.remove("pv-drag"); g.removeEventListener("pointermove", move); g.removeEventListener("pointerup", up); };
    g.addEventListener("pointermove", move); g.addEventListener("pointerup", up);
  });
})();

/* ------------------------------------------------------------ wiring */
$("#addProject").onclick = askFolder;
$("#emptyAdd").onclick = askFolder;
$("#resetBtn").onclick = resetChat;
LiveTask.wire();
$("#sendBtn").onclick = () => LiveTask.lead() ? LiveTask.control("pause") : send();
$("#sendBtn").addEventListener("keydown", e => {
  // A button dispatches another native click for every repeated Enter.
  if (e.key === "Enter" && e.repeat) e.preventDefault();
});
$("#menuBtn").onclick = () => document.body.classList.toggle("drawer");
$("#scrim").onclick = () => document.body.classList.remove("drawer");
$("#pname").onclick = () => { if (cur) reveal(cur.path); };
$("#msgs").addEventListener("click", (e) => {
  const unsent = e.target.closest("[data-unsent]");
  if (unsent) return LiveTask.recover(msgs.find(m => m.id === unsent.dataset.unsent)?.unsent);
  const img = e.target.closest("img.zoom");
  if (img) return zoom(img.src);
  const af = e.target.closest(".att-file");
  if (af && cur) return reveal(cur.path + "/" + af.dataset.path);
  const pc = e.target.closest("code.pvlink");
  if (pc) return openPreview(pc.textContent);
  const web = e.target.closest("a[target=_blank]");
  if (web && isDevURL(web.href) && !(e.metaKey || e.ctrlKey)) {  // ⌘-click: open in the browser instead
    e.preventDefault();
    return openPreview(web.href);
  }
  const a = e.target.closest("a.file");
  if (!a) return;
  e.preventDefault();
  const path = decodeURIComponent(a.dataset.path);
  if (/\.html?$/i.test(path) && !(e.metaKey || e.ctrlKey)) return openPreview(path);
  reveal(path);
});
// Keep secondary actions in one menu. Focus the trigger before opening a
// dialog so cancelling it returns to the same place in the composer.
const composerMenu = $("#composerMenu"), composerMore = $("#composerMore");
function closeComposerMenu(refocus = false) {
  if (composerMenu.hidden) return;
  composerMenu.hidden = true;
  composerMore.setAttribute("aria-expanded", "false");
  if (refocus) composerMore.focus({preventScroll: true});
}
function openComposerMenu() {
  closeAgentPopover();
  closeModes();
  closeSlash();
  composerMenu.hidden = false;
  composerMore.setAttribute("aria-expanded", "true");
  floatBy(composerMenu, composerMore);
  $("#attachBtn").focus({preventScroll: true});
}
composerMore.onclick = () => composerMenu.hidden ? openComposerMenu() : closeComposerMenu();
composerMenu.addEventListener("focusout", e => {
  if (e.relatedTarget && !composerMenu.contains(e.relatedTarget) && e.relatedTarget !== composerMore) closeComposerMenu();
});
composerMenu.addEventListener("click", e => {
  if (e.target.closest("button")) closeComposerMenu(true);
}, true);
composerMenu.onkeydown = e => {
  if (e.key === "Escape") {
    e.preventDefault(); e.stopPropagation(); closeComposerMenu(true);
  } else if (e.key === "Tab") {
    closeComposerMenu(true);
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const items = [...composerMenu.querySelectorAll("button:not([hidden])")];
    const next = items.indexOf(document.activeElement) + (e.key === "ArrowDown" ? 1 : -1);
    items[(next + items.length) % items.length].focus();
  }
};
$("#skillsBtn").onclick = openSkills;
$("#attachBtn").onclick = () => $("#fileInput").click();
$("#fileInput").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; $("#input").focus(); };
$("#pending").addEventListener("click", (e) => {
  const tile = e.target.closest(".pend");
  if (!tile) return;
  const p = pending.find((x) => x.id === tile.dataset.id);
  if (!p) return;
  if (e.target.closest(".rm")) {
    if (p.url) URL.revokeObjectURL(p.url);
    pending = pending.filter((x) => x !== p);
    renderPending(); renderComposer();
  } else if (p.kind === "image" && p.status === "ok") {
    zoom(p.url || fileURL(p.path, p.pid));
  }
});
$("#input").addEventListener("paste", (e) => {
  const files = Array.from((e.clipboardData && e.clipboardData.files) || []);
  if (!files.length) return;
  addFiles(files);
  if (!e.clipboardData.getData("text/plain")) e.preventDefault();
});
$("#lightbox").onclick = () => { $("#lightbox").hidden = true; };
const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
let dragDepth = 0;
document.addEventListener("dragenter", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth++;
  if (cur && $("#skillsBox").hidden) document.body.classList.add("dropping");
});
document.addEventListener("dragover", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); e.dataTransfer.dropEffect = cur ? "copy" : "none";
});
document.addEventListener("dragleave", (e) => {
  if (!hasFiles(e)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) document.body.classList.remove("dropping");
});
document.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth = 0; document.body.classList.remove("dropping");
  if (cur) { addFiles(e.dataTransfer.files); $("#input").focus(); }
});
$("#input").addEventListener("input", closeAgentPopover);  // a resting pointer must not cover what is being typed
// Select-all + paste replaces a draft without an intermediate empty input.
let replacingLiteral = false;
$("#input").addEventListener("beforeinput", e => {
  const t = e.target;
  replacingLiteral = assign.off && t.selectionStart === 0 && t.selectionEnd === t.value.length;
});
$("#input").addEventListener("input", e => {
  if (assign.off && (replacingLiteral || (draftApproval && addressEdited(e.target.value.trim())))) {
    assign = newAssign();
    draftApproval = null;
  }
  replacingLiteral = false;
  autosize(); updateSlash();
});
$("#input").addEventListener("click", () => updateSlash());
$("#input").addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== $("#input")) closeSlash(); }, 120));
$("#input").addEventListener("keydown", (e) => {
  if (slashKey(e)) return;
  if (guessShown() && !e.isComposing && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey && ["Tab", "Escape"].includes(e.key)) {
    e.preventDefault();
    if (e.key === "Tab") return takeGuess();
    nextPrompt = null;
    return renderComposer();
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    if (e.repeat) return;
    if (LiveTask.lead()) return LiveTask.submit();
    // Parallel copies and teams have their own controls.
    if (runs.length) return notYet();
    send();
  }
});
document.addEventListener("pointerdown", (e) => {
  if (popState.agent && !$("#agentPopover").contains(e.target) && !popState.at?.contains(e.target)) closeAgentPopover();
  if (!e.target.closest("#modeMenu, #modeBtn")) closeModes();
  if (!e.target.closest("#composerMenu, #composerMore")) closeComposerMenu();
});
window.addEventListener("resize", () => { closeModes(); closeComposerMenu(); closeAgentPopover(); });
document.addEventListener("keydown", (e) => {
  if (e.repeat && (e.key === "Enter" || e.key === " ") && e.target.closest(".approval button")) {
    e.preventDefault();
    return;
  }
  if (assignBox.open || $("#teamBox").open || locationBox.open || $("#cliEditor").open || $("#policyConfirm").open || Past.isOpen || Notes.isOpen) return;
  if (e.key === "Escape" && popState.agent) { e.preventDefault(); const at = popState.at; closeAgentPopover(); at?.focus(); return; }
  if (e.key === "Escape" && document.body.classList.contains("drawer")) { document.body.classList.remove("drawer"); return; }
  if (e.key === "Escape" && !$("#lightbox").hidden) { $("#lightbox").hidden = true; return; }
  if (!$("#loginBox").hidden) {
    if (e.key === "Escape") { e.preventDefault(); closeLogin(); }
    return;
  }
  if (!$("#skillsBox").hidden) {
    if (e.key === "Escape") { e.preventDefault(); closeSkills(); }
    return;  // no agent shortcuts behind the dialog
  }
  if (!$("#picker").hidden) {
    if (e.key === "Escape") { e.preventDefault(); if (!pkEl(".pk-new").hidden) pkEl(".pk-new").hidden = true; else closePicker(); }
    return;  // no agent shortcuts behind the dialog
  }
  if ((e.metaKey || e.ctrlKey) && e.shiftKey && !e.altKey && e.key.toLowerCase() === "l" &&
      !e.isComposing && $("#setup").hidden && !document.querySelector("dialog[open]")) {
    e.preventDefault();
    if (!e.repeat) {
      const followed = Look.follow;
      Look.set({follow:false, manual:Look.dark ? "light" : "dark"});
      if (followed) toast("改成手動切換了，想跟著系統可以到設定打開");
    }
    return;
  }
  if (!$("#settingsPage").hidden) {
    if (e.key === "Escape") { e.preventDefault(); closeSettings(); }
    return;
  }
  if (!$("#setup").hidden) return;
  if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "p" && cur) {
    e.preventDefault();
    return $("#preview").hidden ? openPreview() : setPreviewOpen(false);
  }
  if ((e.metaKey || e.ctrlKey) && /^[1-9]$/.test(e.key) && cur) {
    const a = ORDER[Number(e.key) - 1];
    if (a) {
      e.preventDefault();
      // Keep the same selection and access rules as clicking a companion.
      if (plan || groupDraft) document.querySelector(`#switch [data-a="${CSS.escape(a)}"]`)?.click();
      else pick(a);
    }
  }
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) { refreshClaudeOnReturn(); refreshHermes(); loadProjects(); } });

(async function init() {
  await loadAgents(false);
  refreshClaudeOnReturn();
  if (!AG[selected]?.instance && AG[selected] && AG[selected].state && !["ok", "checking"].includes(AG[selected].state)) {
    const ok = ORDER.find((a) => AG[a].state === "ok");
    if (ok) selected = ok;
  }
  function pollAgents() {
    setTimeout(async () => {
      if (stateOf("codex") === "checking") await loadAgents(false);
      else await refreshHermes();
      pollAgents();
    }, stateOf("codex") === "checking" ? 1500 : 60000);
  }
  pollAgents();
  try { await loadProjects(); } catch (e) { toast("連不到 CoMons，請重新打開 App"); }
  const last = store.get("project", null);
  if (last && projects.find((p) => p.id === last)) openProject(last);
  else if (projects.length) openProject(projects[0].id);
  else showEmpty();
  if (firstRun) Setup.start();
  else if (NATIVE) bridge.postMessage({ action: "setupWindow", small: false });
})();
