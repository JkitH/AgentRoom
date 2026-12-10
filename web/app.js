"use strict";
const TOKEN = window.AGENTROOM_TOKEN;
const bridge = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.agentroom;
const NATIVE = !!bridge;
if (NATIVE) document.body.classList.add("native");

const $ = (s) => document.querySelector(s);
const store = {
  get(k, d) { try { const v = localStorage.getItem("ar." + k); return v === null ? d : v; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("ar." + k, v); } catch (e) {} },
};

let ORDER = ["claude", "hermes", "gemini", "codex"];
let AG = {
  claude: { name: "Claude", color: "#E08262" },
  hermes: { name: "Hermes", color: "#9B82F3" },
  gemini: { name: "Antigravity", color: "#E5A23C" },
  codex: { name: "Codex", color: "#71C9B2" },
};
let allAgents = AG;
let agentOrder = ORDER;
let localHermes = [];
let unboundHermes = {};
let unavailableHermes = new Set();
function selectAgentStatuses() {
  AG = cur?.host === "local" && allAgents.hermes.local ? { ...allAgents, hermes: allAgents.hermes.local } : allAgents;
  ORDER = agentOrder.slice();
  if (localHermes.length && !onHost()) {
    AG = { ...AG };
    if (cur?.host === "local" || !HOST_SSH) AG.hermes = { ...AG.hermes, name: "Hermes · 原生" };
    const keys = [];
    for (const item of localHermes) {
      const key = "hermes:" + item.id;
      AG[key] = { ...item, name: item.nickname || "Hermes · " + item.name, color: AG.hermes.color, where: item.kind, instance: item.id };
      keys.push(key);
    }
    ORDER.splice(ORDER.indexOf("hermes") + 1, 0, ...keys);
  }
  const hermes = AG.hermes;
  const profile = hermes.profiles?.find(p => p.id === hermesProfile) || hermes.profiles?.[0];
  const nickname = profile?.nickname ?? hermes.nickname;
  AG = { ...AG, hermes: { ...hermes, nickname, nickname_key: profile?.nickname_key || hermes.nickname_key,
    model: profile ? profile.model : hermes.model, name: nickname || hermes.name } };
  const wrongHost = cur?.ssh_target && cur.ssh_target !== HOST_SSH;
  if (unavailableHermes.has(AG.hermes.nickname_key) || wrongHost || (onHost() && !HOST_SSH)) {
    ORDER = ORDER.filter(a => a !== "hermes");
  }
  if ((selected === "hermes" && !ORDER.includes("hermes")) ||
      (selected.startsWith("hermes:") && unavailableHermes.has("instance:" + selected.slice(7)))) {
    selected = ORDER.find(a => AG[a]?.instance && AG[a].state === "ok") || "claude";
    store.set("agent", selected);
  }
  if (!AG[selected] && selected.startsWith("hermes:")) {
    if (onHost()) selected = ORDER.includes("hermes") ? "hermes" : "claude";
    else {
      const missing = selected.slice(7);
      AG = { ...AG, [selected]: { instance: missing, name: store.get("hermesName", "Hermes · " + missing),
        color: AG.hermes.color, state: "off", hint: "請重新檢查這個 Hermes 是否可用" } };
      ORDER = [...ORDER, selected];
    }
  }
  if (onHost()) {
    AG = { ...AG };
    for (const a of ["claude", "codex"]) {
      if (allAgents[a]?.host) AG[a] = { ...allAgents[a], ...allAgents[a].host };
    }
  }
}
let projects = [];
let cur = null;        // current project
let msgs = [];
let running = null;    // live turn {agent, text, tools, started}
let es = null;
let hermesFiles = true;  // false: Hermes runs on the host and this folder isn't synced there
let hermesProfile = "";  // the Hermes profile (agent with its own memories) this project uses; "" = the host's default
let HN = "主機", LN = "筆電";  // what the user calls the host and the laptop (renamable)
let HOST_SSH = "";           // ssh target of the host ("" = no host connection set up)
const onHost = () => !!(cur && cur.host === "host");
const hostOffline = (p) => p?.host === "host" && (!HOST_SSH || (p.ssh_target && p.ssh_target !== HOST_SSH));
// in a project on the host, Claude and Antigravity run on the host's own logins
const stateOf = (a) => (onHost() && a !== "hermes" ? ((AG[a] || {}).host || {}).state || "checking" : (AG[a] || {}).state);
const tilde = (p) => String(p || "").replace(/^\/Users\/[^/]+/, "~");
let selected = store.get("agent", "claude");
let pending = [];      // files attached to the message being written
const MAX_FILE = 40 * 1024 * 1024;

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    method: opts.method || "GET",
    headers: { "X-AgentRoom-Token": TOKEN, "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let j = {};
  try { j = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

function toast(t) {
  const el = $("#toast");
  el.textContent = t; el.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (el.hidden = true), 3500);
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
const color = (a) => (AG[a] || {}).color || "#888";
const aname = (a) => (AG[a] || {}).name || a;
const speaker = (m) => m.instance_name || aname(m.agent);
const hhmm = (ts) => new Date(ts).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
const dur = (ms) => (ms < 60000 ? Math.round(ms / 1000) + " 秒" : Math.floor(ms / 60000) + " 分 " + Math.round((ms % 60000) / 1000) + " 秒");

function toolsHTML(tools, open) {
  if (!tools || !tools.length) return "";
  const shown = open ? tools.slice(-6) : tools;
  const short = (d) => (cur && d ? d.split(cur.path + "/").join("./").split(cur.path).join(".") : d || "");
  const rows = shown.map((t) =>
    `<div class="tool${t.error ? " err" : ""}"><b>${esc(t.name)}</b><span>${esc(short(t.detail))}</span></div>`).join("");
  const blocked = tools.filter((t) => t.error).length;
  const label = `用了 ${tools.length} 個工具` + (blocked ? ` · ${blocked} 個被擋下` : "");
  return `<details class="tools"${open ? " open" : ""}><summary>${label}</summary>${rows}</details>`;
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

const handoffPhase = {nickname_call: "已點名交接", nickname_work: "接手工作", nickname_review: "檢查交接結果", delegate: "已委派給 Codex", execute: "執行 Claude 的委派", review: "驗收 Codex 的結果"};

function agentMsgHTML(m) {
  const meta = [handoffPhase[m.phase], m.profile ? profileName(m.profile) : "", prettyModel(m.model), hhmm(m.ts), m.ms ? dur(m.ms) : ""].filter(Boolean).join(" · ");
  return `<div class="m agent" style="--c:${color(m.agent)}">
    <div class="who"><i></i><b>${esc(speaker(m))}</b><span>${esc(meta)}</span></div>
    ${toolsHTML(m.tools, false)}
    ${m.assignment ? `<details class="assignment"><summary>委派內容</summary><div class="body">${esc(m.assignment)}</div></details>` : ""}
    <div class="body">${md(m.text)}</div>
    ${m.error ? `<div class="err-box">${esc(m.error)}</div>` : ""}
    ${m.stopped ? `<div class="stopped">已中止</div>` : ""}
  </div>`;
}

function render() {
  const box = $("#msgs");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  let h = "";
  let lastTo = null;
  for (const m of msgs) {
    if (m.role === "user") {
      // one relay marker per hand-over: the message that brings in another agent (or another Hermes agent) says so
      const who = speaker(m) + (m.profile ? ` · ${profileName(m.profile)}` : "");
      const to = m.agent + "|" + (m.instance || "") + "|" + (m.profile || "");
      const label = lastTo === null ? `→ ${esc(who)}` : lastTo !== to ? `改由 <b>${esc(who)}</b> 接手` : "";
      lastTo = to;
      h += `<div class="m user${label ? " turn" : ""}" style="--c:${color(m.agent)}">${label ? `<div class="to">${label}</div>` : ""}${filesHTML(m.files)}${m.text ? `<div class="bubble">${bubbleText(m.text)}</div>` : ""}</div>`;
    } else {
      h += agentMsgHTML(m);
    }
  }
  if (running) h += `<div id="live"></div>`;
  box.innerHTML = h;
  if (running) renderLive();
  if (nearBottom || running) box.scrollTop = box.scrollHeight;
  renderComposer();
}

/* a message that starts with /<skill>: show the skill as a tag */
function bubbleText(t) {
  const m = /^\/([A-Za-z0-9][\w.-]{0,63})(?=\s|$)/.exec(t);
  return m ? `<span class="slash">/${esc(m[1])}</span>${esc(t.slice(m[0].length))}` : esc(t);
}

function renderLive() {
  const el = document.getElementById("live");
  if (!el || !running) return;
  const box = $("#msgs");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
  const secs = Math.max(0, Math.round((Date.now() - running.started) / 1000));
  el.innerHTML = `<div class="m agent live" style="--c:${color(running.agent)}">
    <div class="who"><i></i><b>${esc(speaker(running))}</b><span>${running.profile ? esc(profileName(running.profile)) + " · " : ""}${handoffPhase[running.phase] || "工作中"} ${secs} 秒</span></div>
    ${toolsHTML(running.tools, true)}
    <div class="body">${md(running.text)}<span class="cursor"></span></div>
  </div>`;
  if (nearBottom) box.scrollTop = box.scrollHeight;
}
let liveQueued = false;
function queueLive() {
  if (liveQueued) return;
  liveQueued = true;
  requestAnimationFrame(() => { liveQueued = false; renderLive(); });
}
setInterval(() => running && renderLive(), 1000);

function renderSwitch() {
  const sw = $("#switch");
  if (hostOffline(cur)) {
    sw.innerHTML = '<button type="button" class="pill">重新配對遠端主機</button>';
    sw.firstElementChild.onclick = askFolder;
    $("#input").placeholder = "重新配對這個專案的主機後即可繼續對話";
    return;
  }
  sw.innerHTML = ORDER.map((a, i) => {
    const st = stateOf(a);
    const issue = {login: "未登入", missing: "未安裝", cli_missing: "缺少 CLI", off: "關閉", error: "連不上"}[st];
    let note = issue ? `<small>${issue}</small>` : "";
    let tip = AG[a].hint || "";
    if (onHost() && a !== "hermes" && note) {
      note = note.replace("<small>", `<small>${HN} `);
      tip = st === "login" ? `${HN} 上的 ${aname(a)} 還沒登入：點左下角的「${HN} 登入」` : AG[a].host?.hint || `${HN} 上的 ${aname(a)} 現在不能用`;
    }
    if (!note && a === "hermes" && !hermesFiles) {
      note = "<small>只聊天</small>";
      tip = `這個資料夾不在 GitHub 同步資料夾裡，${HN} 上的 Hermes 看不到檔案`;
    }
    if (AG[a].instance) tip = [AG[a].where, tip].filter(Boolean).join(" · ");
    if (i < 9) tip = (tip ? tip + "\n" : "") + `⌘${i + 1}`;
    const on = a === selected;
    return `<button type="button" class="pill${on ? " on" : ""}${note ? " warn" : ""}" role="radio" aria-checked="${on}" data-a="${a}" style="--c:${color(a)}" title="${esc(tip)}"><i></i>${esc(aname(a))}${note}</button>`;
  }).join("");
  sw.querySelectorAll(".pill").forEach((b) => (b.onclick = () => pick(b.dataset.a)));
  $("#composer").style.setProperty("--c", color(selected));
  $("#input").placeholder = running ? `${speaker(running)} 正在工作…`
    : selected === "claude" ? "跟 Claude 說，或請它派工給 Codex…" : `跟 ${aname(selected)} 說…`;
}

function renderComposer() {
  renderSwitch();
  const btn = $("#sendBtn");
  if (running) { btn.innerHTML = `停止<span class="who"> ${esc(speaker(running))}</span>`; btn.classList.add("stop"); btn.disabled = false; btn.style.setProperty("--c", color(running.agent)); }
  else { btn.textContent = "送出"; btn.classList.remove("stop"); btn.style.removeProperty("--c"); btn.disabled = hostOffline(cur) || (!$("#input").value.trim() && !pending.some((p) => p.status === "ok")); }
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
    toast(`${p.name} 沒有附上：${p.err}`);
  }
  if (pending.includes(p)) { renderPending(); renderComposer(); }
}

function zoom(src) {
  const lb = $("#lightbox");
  lb.querySelector("img").src = src;
  lb.hidden = false;
}

function pick(a) {
  if (!ORDER.includes(a)) return;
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
  nav.innerHTML = projects.map((p) => `
    <div class="proj${cur && cur.id === p.id ? " on" : ""}${p.exists === false ? " missing" : ""}" data-id="${p.id}">
      <div class="n"><b>${esc(p.name)}</b><span class="pl"><em class="host">${esc(p.host === "host" ? HN : LN)}</em><span>&lrm;${esc(tilde(p.path))}&lrm;</span></span></div>
      ${p.running ? `<i class="live" style="--c:${color(p.running)}"></i>` : ""}
      <button class="x" title="從清單移除（不會刪資料夾）">×</button>
    </div>`).join("");
  nav.querySelectorAll(".proj").forEach((el) => {
    el.onclick = (e) => {
      if (e.target.classList.contains("x")) return removeProject(el.dataset.id);
      openProject(el.dataset.id);
    };
  });
}

const CHEV_SVG = `<svg viewBox="0 0 12 12" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 4.5 6 2l2.5 2.5M3.5 7.5 6 10l2.5-2.5"/></svg>`;
const CHK_SVG = `<svg viewBox="0 0 12 12" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.2 6.4 4.8 9l5-5.8"/></svg>`;
let menuState = null;

function closeModelMenu(refocus = false) {
  const menu = $("#modelMenu");
  if (!menuState) return;
  const { btn } = menuState;
  menu.hidden = true;
  menu.innerHTML = "";
  if (btn) { btn.classList.remove("open"); btn.setAttribute("aria-expanded", "false"); if (refocus) btn.focus(); }
  menuState = null;
}

function modelOptionsOf(a) {
  const s = AG[a];
  if (!s || !s.models) return [];
  const curId = s.model || "";
  return s.models.some(([id]) => id === curId) ? s.models : s.models.concat([[curId, curId]]);
}

function setMenuActive(idx) {
  if (!menuState) return;
  const items = Array.from($("#modelMenu").querySelectorAll(".mopt"));
  if (!items.length) return;
  const n = (idx + items.length) % items.length;
  menuState.idx = n;
  items.forEach((el, i) => el.classList.toggle("act", i === n));
  items[n].scrollIntoView({ block: "nearest" });
}

async function chooseModel(a, val, lab) {
  const curId = (AG[a] && AG[a].model) || "";
  closeModelMenu(true);
  if (val === curId) return;
  try {
    const j = await api(`/agents/${a}/model`, { method: "POST", body: { model: val, host: onHost() ? "host" : "local" } });
    showAgentStatus(j);
    toast(`${aname(a)} 改用 ${lab}`);
  } catch (e) { toast(e.message); renderAgentStatus(); }
}

function openModelMenu(a, btn) {
  openMenu(a, btn, modelOptionsOf(a), (AG[a] && AG[a].model) || "", (id, lab) => chooseModel(a, id, lab), color(a));
}

const effortNames = { none: "None", minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra High", max: "Max", ultra: "Ultra" };
const ultraOptions = [["", "跟隨 CLI"], ["on", "開啟"], ["off", "關閉"]];
function reasoningOption(s, setting) {
  if (setting === "ultracode") return s.ultracode == null ? "" : s.ultracode ? "on" : "off";
  return s.effort || "";
}
function reasoningOptions(s, setting) {
  if (setting === "ultracode") return ultraOptions;
  return [["", "跟隨 CLI"], ...s.efforts.map(id => [id, id === "xhigh" && s.name === "Claude" ? "Extra" : effortNames[id] || id])];
}
function reasoningButton(a, s, setting, label) {
  const id = reasoningOption(s, setting);
  const value = reasoningOptions(s, setting).find(item => item[0] === id)?.[1] || id;
  return `<button type="button" class="model model-btn" data-agent="${a}" data-reasoning="${setting}" aria-label="${esc(s.name)} ${label} · ${esc(value)}" aria-haspopup="listbox" aria-expanded="false"><span class="mlab">${label} · ${esc(value)}</span>${CHEV_SVG}</button>`;
}
function openReasoningMenu(btn) {
  const { agent, reasoning } = btn.dataset;
  const s = AG[agent], host = onHost() ? "host" : "local";
  const current = reasoningOption(s, reasoning);
  openMenu(agent + reasoning, btn, reasoningOptions(s, reasoning), current, async (id) => {
    closeModelMenu(true);
    if (id === current) return;
    const value = reasoning === "ultracode" ? (id === "" ? null : id === "on") : id;
    try {
      showAgentStatus(await api(`/agents/${agent}/${reasoning}`, { method: "POST", body: { host, model: s.model, [reasoning]: value } }));
    } catch (e) { toast(e.message); loadAgents(false); }
  }, color(agent));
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
    return [x.id, x.nickname || agentName(x.id, x.label), x.description || ""];
  });
}

function profileName(id) { return agentName(id, ((AG.hermes && AG.hermes.profiles) || []).find((p) => p.id === id)?.label); }

async function chooseProfile(id, lab) {
  closeModelMenu(true);
  if (!cur) { toast("先選一個專案；agent 是記在各個專案上的"); return; }
  if (id === hermesProfile) return;
  try {
    const j = await api(`/projects/${cur.id}/hermes-profile`, { method: "POST", body: { profile: id } });
    hermesProfile = j.hermes_profile || "";
    sl.cache = {};
    selectAgentStatuses(); renderAgentStatus(); renderSwitch();
    toast(`這個專案的 Hermes 改用 ${lab}，下一則訊息起由它接手（會把前面的對話交接過去）`);
  } catch (e) { toast(e.message); renderAgentStatus(); }
}

/* opts: [id, label, optional second line]; onPick(id, label) */
function openMenu(key, btn, opts, curId, onPick, c) {
  if (menuState && menuState.key === key) { closeModelMenu(true); return; }
  closeModelMenu();
  if (!opts.length) return;
  const menu = $("#modelMenu");
  menu.style.setProperty("--c", c);
  menu.innerHTML = opts.map(([id, lab, sub], i) => {
    const on = id === curId;
    const two = sub ? `<span class="txt two"><span>${esc(lab)}</span><small>${esc(sub)}</small></span>` : `<span class="txt">${esc(lab)}</span>`;
    return `<button type="button" class="mopt${on ? " on" : ""}${sub ? " tall" : ""}" role="option" aria-selected="${on}" data-i="${i}" title="${esc(sub ? lab + "：" + sub : lab)}"><span class="chk">${on ? CHK_SVG : ""}</span>${two}</button>`;
  }).join("");
  menu.hidden = false;
  btn.classList.add("open");
  btn.setAttribute("aria-expanded", "true");

  const r = btn.getBoundingClientRect();
  const mw = Math.max(menu.offsetWidth, Math.min(260, r.width + 24));
  menu.style.minWidth = `${Math.round(Math.max(196, r.width))}px`;
  const mh = menu.offsetHeight;
  const spaceBelow = window.innerHeight - r.bottom - 10;
  const top = spaceBelow >= mh ? r.bottom + 5 : Math.max(8, r.top - mh - 5);
  const left = Math.max(8, Math.min(r.left, window.innerWidth - Math.max(mw, menu.offsetWidth) - 8));
  menu.style.top = `${Math.round(top)}px`;
  menu.style.left = `${Math.round(left)}px`;

  const initIdx = Math.max(0, opts.findIndex(([id]) => id === curId));
  menuState = { key, btn, opts, idx: initIdx, onPick };
  setMenuActive(initIdx);

  menu.querySelectorAll(".mopt").forEach((el) => {
    const i = Number(el.dataset.i);
    el.onmouseenter = () => setMenuActive(i);
    el.onclick = () => onPick(opts[i][0], opts[i][1]);
  });
}

function renderAgentStatus() {
  const focusedDisclosure = document.activeElement?.dataset.disclosure;
  const restoreOpen = $("#hermesRestore")?.open;
  const removed = Object.entries(unboundHermes).filter(([key]) => key.startsWith("host:")
    ? cur?.host !== "local" && HOST_SSH && key.startsWith("host:" + HOST_SSH + "/") : !onHost());
  closeModelMenu();
  $("#agentStatus").innerHTML = (hostOffline(cur) ? [] : ORDER).map((a) => {
    const hostAgent = onHost() && a !== "hermes";
    const s = hostAgent ? { ...AG[a], state: stateOf(a), hint: AG[a].host?.hint || "", where: HN } : AG[a];
    const bad = s.state && s.state !== "ok";
    const label = { ok: (a === "claude" && !hostAgent) || a === "codex" ? "已登入" : "", login: "未登入", missing: "未安裝", cli_missing: "缺少 CLI", off: "關閉", checking: "檢查中", error: "連不上" }[s.state] || "";
    const act = s.state === "login" ? `<button class="ag-act" ${hostAgent ? "data-host-login" : "data-login"}="${a}">登入</button>` : "";
    const where = s.where ? `<span class="where">${esc(s.where)}</span>` : "";
    let pickModel = "";
    if (a === "hermes" || s.instance) {
      if (s.state === "ok") {
        pickModel = `<span class="model fixed" title="Hermes 目前設定的模型">${esc(s.model || "讀不到模型設定")}</span>`;
        const profs = a === "hermes" ? profileOpts() : [];
        if (profs.length > 1) {
          const current = profs.find(([id]) => id === hermesProfile) || profs[0];
          pickModel += `<button type="button" class="model model-btn" data-persona aria-label="選擇 Hermes 身分" aria-haspopup="listbox"><span class="mlab">${esc(current[1])}</span>${CHEV_SVG}</button>`;
        }
      }
    } else if (s.models && (s.models.length > 1 || (a === "codex" && s.model)) && s.state === "ok") {
      const opts = modelOptionsOf(a);
      const curId = s.model || "";
      const curLab = (opts.find(([id]) => id === curId) || opts[0])[1];
      pickModel = `<button type="button" class="model model-btn" data-model="${a}" aria-haspopup="listbox" aria-expanded="false" title="${esc(s.name)}：${esc(curLab)}"><span class="mlab">${esc(curLab)}</span>${CHEV_SVG}</button>`;
    } else if (a === "codex" && s.state === "ok") {
      pickModel = `<div class="ag-sub">${esc(s.hint || "使用 CLI 預設。讀不到模型清單，可按「重新檢查」。")}</div>`;
    }
    // Antigravity exposes its reasoning variants through its model picker.
    let settings = a === "gemini" ? pickModel : "";
    if (s.state === "ok" && s.efforts?.length) settings += reasoningButton(a, s, "effort", "推理強度");
    if (s.state === "ok" && s.supports_ultracode) settings += reasoningButton(a, s, "ultracode", "Ultracode");
    let hostLine = "";
    if (hostAgent && a === "claude" && s.state === "ok" && s.host?.can_delegate === false) {
      hostLine = '<div class="ag-sub">要自動派工，請在遠端資料夾選擇器按「重新配對」。</div>';
    }
    if (!hostAgent && cur?.host !== "local" && HOST_SSH && a !== "hermes" && s.host && s.host.state !== "ok") {  // the host's copy only shows up when it needs you
      const ns = s.host.state;
      const nl = { login: "未登入", missing: "未安裝", cli_missing: "已安裝桌面版，缺少 CLI", error: "查不到" }[ns] || "檢查中";
      const nact = ns === "login" ? `<button class="ag-act" data-host-login="${a}">登入</button>` : "";
      hostLine = `<div class="ag-sub" title="${HN} 上的專案用這個">${HN} 上${nl}${nact}</div>`;
    }
    const name = `<i></i><b>${esc(s.name)}</b>${where}<span class="ag-st">${label}</span>`;
    let row = `<div class="ag-row" title="${esc(s.hint || "")}">${name}${act}</div>`;
    if (cur && (a === "hermes" || s.instance)) {
      row = `<button type="button" class="ag-row ag-select" data-pick-hermes="${a}" aria-pressed="${a === selected}" title="${esc(s.hint || "選擇這個 Hermes 回覆")}">${name}</button>`;
    }
    if (s.nickname_key) {
      row = `<div class="ag-heading">${row}<button type="button" class="ag-rename" data-rename-hermes="${esc(a)}" aria-label="${esc(s.name)} 編輯暱稱" title="編輯暱稱">暱稱</button>` +
        `<button type="button" class="ag-rename" data-unbind="${esc(s.nickname_key)}" aria-label="${esc(s.name)} 解除綁定">解除綁定</button></div>`;
    }
    if (settings) {
      const expanded = store.get("settingsCollapsed." + a, "0") !== "1";
      const title = a === "gemini" ? "模型設定" : "推理設定";
      row = `<button type="button" class="ag-row ag-toggle" data-disclosure="${a}" aria-label="${esc(s.name)} ${title}" title="${title}" aria-expanded="${expanded}" aria-controls="settings-${a}">${name}</button>`;
      settings = `<div class="ag-settings" id="settings-${a}"${expanded ? "" : " hidden"}>${settings}</div>`;
    }
    const cliHint = s.state === "cli_missing" ? `<div class="ag-sub">${esc(s.hint)}</div>` : "";
    return `<div class="ag${bad ? " bad" : ""}" style="--c:${s.color}">${row}${cliHint}${hostLine}${a === "gemini" ? "" : pickModel}${settings}</div>`;
  }).join("") + (removed.length ? `<details id="hermesRestore"${restoreOpen ? " open" : ""}><summary>已解除綁定的 Hermes（${removed.length}）</summary>` +
    removed.map(([key, label]) => `<div class="unbound-entry"><span class="no-i18n">${esc(label)}</span>` +
      `<button type="button" class="ag-act" data-rebind="${esc(key)}" aria-label="重新綁定 ${esc(label)}">重新綁定</button>` +
      `<button type="button" class="ag-act" data-delete-hermes="${esc(key)}" aria-label="永久刪除 ${esc(label)}">永久刪除</button></div>`).join("") + "</details>" : "") +
    `<div class="ag-foot"><button id="recheck" title="重新檢查 agent 的狀態">重新檢查</button>` +
    `<button id="skillsBtn" title="幫 agent 安裝 skill">Skills</button>` +
    `<button id="namesBtn" title="幫兩台機器取名字">機器名稱</button></div>`;
  document.querySelectorAll("[data-login]").forEach((b) => (b.onclick = () => login(b.dataset.login)));
  document.querySelectorAll("[data-host-login]").forEach((b) => (b.onclick = () => login(b.dataset.hostLogin, true)));
  document.querySelectorAll("button[data-model]").forEach((btn) => {
    btn.onclick = (e) => { e.stopPropagation(); openModelMenu(btn.dataset.model, btn); };
  });
  document.querySelectorAll("[data-pick-hermes]").forEach(btn => { btn.onclick = () => pick(btn.dataset.pickHermes); });
  document.querySelectorAll("[data-delete-hermes]").forEach(btn => {
    btn.onclick = async () => {
      const key = btn.dataset.deleteHermes;
      if (!confirm(`從 AgentRoom 永久刪除「${unboundHermes[key]}」？\n這個實例將無法重新綁定，重新檢查也會略過它。Hermes 安裝、Docker 資料和專案對話都會保留。`)) return;
      btn.disabled = true;
      try {
        showAgentStatus(await api("/agents/hermes/binding", { method: "DELETE", body: { key } }));
        toast("已從 AgentRoom 永久刪除 Hermes");
      } catch (e) { toast(e.message); }
      finally { btn.disabled = false; }
    };
  });
  document.querySelectorAll("[data-unbind], [data-rebind]").forEach(btn => {
    btn.onclick = async () => {
      const bound = btn.hasAttribute("data-rebind");
      const key = btn.dataset.rebind || btn.dataset.unbind;
      btn.disabled = true;
      try {
        showAgentStatus(await api("/agents/hermes/binding", { method: "POST", body: { key, bound } }));
        sk.places = null;
        toast(bound ? "已重新綁定 Hermes" : "已解除 Hermes 綁定");
        if (bound) await loadAgents(true);
      } catch (e) { toast(e.message); }
      finally { btn.disabled = false; }
    };
  });
  document.querySelectorAll("[data-rename-hermes]").forEach(btn => {
    btn.onclick = async () => {
      const target = AG[btn.dataset.renameHermes];
      const nickname = prompt("Hermes 暱稱（可用 @暱稱 呼叫，留白會還原名稱）", target.nickname || "");
      if (nickname === null) return;
      try {
        showAgentStatus(await api("/agents/hermes/nickname", { method: "POST", body: { key: target.nickname_key, nickname } }));
        toast("暱稱已儲存");
      } catch (e) { toast(e.message); }
    };
  });
  document.querySelectorAll("[data-persona]").forEach((btn) => {
    btn.onclick = (e) => { e.stopPropagation(); openMenu("persona", btn, profileOpts(), hermesProfile, chooseProfile, color("hermes")); };
  });
  document.querySelectorAll("[data-reasoning]").forEach(btn => { btn.onclick = () => openReasoningMenu(btn); });
  document.querySelectorAll("[data-disclosure]").forEach(btn => {
    if (btn.dataset.disclosure === focusedDisclosure) btn.focus({ preventScroll: true });
    btn.onclick = () => {
      closeModelMenu();
      const panel = document.getElementById(btn.getAttribute("aria-controls"));
      panel.hidden = !panel.hidden;
      btn.setAttribute("aria-expanded", String(!panel.hidden));
      store.set("settingsCollapsed." + btn.dataset.disclosure, panel.hidden ? "1" : "0");
    };
  });
  $("#recheck").onclick = async () => { toast("檢查中…"); toast(await loadAgents(true) ? "已更新" : "狀態檢查失敗，請再試一次。"); };
  $("#skillsBtn").onclick = openSkills;
  $("#namesBtn").onclick = renameMachines;
}

/* the project's folder under its name, with the machine it lives on */
function renderPath() {
  const where = hostOffline(cur) ? `${cur.ssh_target || HN}（未連線）` : onHost() ? HN : LN;
  $("#ppath").textContent = `${where} · ${tilde(cur.path)}`;
  $("#ppath").title = onHost() ? (cur.local ? `在 Finder 顯示 ${LN} 上的同步副本` : `這個資料夾只在 ${HN} 上`) : "在 Finder 顯示";
}

/* the two machines' names, shown everywhere instead of fixed words */
function applyNames() {
  $("#pkTitle").textContent = pk.where === "host" ? `選${HN}上的專案資料夾` : "選這台 Mac 上的專案資料夾";
  const m = document.querySelector(".pk-mac"); if (m) m.textContent = `改選${LN}的資料夾`;
}

async function renameMachines() {
  const host = prompt("跑 agent 的那台主機要叫什麼？", HN);
  if (host === null) return;
  const laptop = prompt("你手上這台筆電要叫什麼？", LN);
  if (laptop === null) return;
  try {
    const j = await api("/names", { method: "POST", body: { host, laptop } });
    HN = j.host; LN = j.laptop; applyNames();
    await loadAgents();
    renderProjects();
    if (cur) renderPath();
    toast("已改名");
  } catch (e) { toast("改名失敗"); }
}

/* ------------------------------------------------------------ actions */
let agentStatusRevision = 0;
function showAgentStatus(j) {
  agentStatusRevision++;
  agentOrder = j.order; allAgents = j.agents; localHermes = j.hermes_instances || [];
  unboundHermes = j.unbound_hermes || {};
  unavailableHermes = new Set([...Object.keys(unboundHermes), ...(j.deleted_hermes || [])]);
  HOST_SSH = j.host || ""; selectAgentStatuses();
  if (j.names) { HN = j.names.host || HN; LN = j.names.laptop || LN; applyNames(); }
  renderAgentStatus();
  if (cur) renderComposer();
}

async function loadAgents(refresh) {
  const revision = agentStatusRevision;
  try {
    const j = refresh ? await api("/agents/refresh?pid=" + encodeURIComponent(cur?.id || ""), { method: "POST" }) : await api("/agents");
    if (refresh || revision === agentStatusRevision) showAgentStatus(j);
    return true;
  } catch (e) { return false; }
}

let hermesRefresh;
function refreshHermes() {
  if (document.hidden || !$("#modelMenu").hidden) return;
  if (!hermesRefresh) {
    const revision = agentStatusRevision;
    hermesRefresh = api("/agents/hermes/refresh?pid=" + encodeURIComponent(cur?.id || ""), { method: "POST" })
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

async function loadProjects() {
  const j = await api("/projects");
  projects = j.projects;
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
    if (host !== "host" && !j.project.host && HOST_SSH) toast("已開啟原有專案，沿用原本的 Hermes 連線");
    openProject(j.project.id);
    return true;
  } catch (e) { toast(e.message); return false; }
}

function askMacFolder() {
  if (NATIVE) bridge.postMessage({ action: "pickFolder" });
  else openPicker("local");
}

const locationBox = $("#locationBox");
let setupRequest = 0;

function askFolder() {
  $("#sshSetup").hidden = true;
  $("#disconnectHost").hidden = !HOST_SSH;
  $("#hostChoiceHint").textContent = HOST_SSH || "設定連線並選擇遠端資料夾";
  $("#setupStatus").textContent = "";
  locationBox.showModal();
}
$("#disconnectHost").onclick = async () => {
  const target = HOST_SSH;
  if (!target || !confirm(`解除與 ${target} 的 AgentRoom 綁定？\n專案對話、遠端 SSH 金鑰授權與 CLI 登入狀態都會保留。`)) return;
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
    toast("已解除遠端主機綁定");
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
      status.textContent = "請在筆電的終端機依提示登入。連線驗證完成後，這裡會顯示 Mac mini 的資料夾。";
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
    openPicker("host");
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
    return `<span>/</span><button data-path="${esc(acc)}">${esc(seg)}</button>`;
  }));
  pkEl(".pk-crumbs").innerHTML = crumbs.join("");
  pkEl(".pk-crumbs").scrollLeft = 1e6;
  pkEl(".pk-up").disabled = !info.parent;
  pkEl(".pk-list").innerHTML = info.dirs.length ? info.dirs.map((d) =>
    `<button class="pk-row" data-name="${esc(d.name)}">${FOLDER_SVG}<span class="nm">${esc(d.name)}</span>` +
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
  if (info.ok && pk.where === "host") pkEl(".pk-why").textContent = `agent 會在 ${HN} 上的這個資料夾執行。`;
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

function openSkills() {
  $("#skillsBox").hidden = false;
  skTab(sk.tab);
  if (sk.tab === "add") setTimeout(() => skEl(".sk-in").focus(), 0);
}
function closeSkills() { if (!sk.busy) $("#skillsBox").hidden = true; }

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
    `<div class="sk-from">來源：${esc(st.source)}${many ? ` · 找到 ${st.skills.length} 個 skill，勾要裝的` : ""}</div>` +
    st.skills.map((x, i) => {
      const warn = x.warn.slice();
      if (x.scripts.length) warn.push(`內含 ${x.scripts.length} 個程式檔（${x.scripts.slice(0, 3).map(esc).join("、")}${x.scripts.length > 3 ? "…" : ""}），agent 可能會執行它們，來源要可信`);
      return `<label class="sk-item${x.name ? "" : " off"}"><input type="checkbox" data-i="${i}" ${sk.picked.has(i) ? "checked" : ""} ${x.name ? "" : "disabled"}>` +
        `<span class="sk-body"><b>${esc(x.name || "（沒有名稱）")}</b><small>${x.files} 個檔案 · ${kb(x.bytes)}${x.root ? " · " + esc(x.root) : ""}</small>` +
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
  catIn.placeholder = suggested || "agentroom";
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
  skEl(".sk-result").innerHTML = `<div class="pk-msg">安裝中…${targets.some((t) => t.startsWith("host:")) ? `（${HN} 的部分要經門衛，稍等）` : ""}</div>`;
  try {
    const j = await api("/skills/install", { method: "POST", body: {
      id: sk.staged.id, skills: [...sk.picked].sort((a, b) => a - b), targets, category: skEl(".sk-cat input").value.trim() } });
    const ok = j.results.filter((r) => r.ok).length;
    skEl(".sk-result").innerHTML = j.results.map((r) =>
      `<div class="sk-row ${r.ok ? "ok" : "err"}"><b>${esc(r.skill)}</b> → ${esc(r.label)}：` +
      (r.ok ? `${r.replaced ? "已更新（舊版已備份）" : "裝好了"} <small>${esc(tilde(r.path))}</small>` : esc(r.error)) + `</div>`).join("");
    if (ok) { toast(ok === j.results.length ? "Skill 裝好了" : `裝好 ${ok} 個，有些失敗`); sk.places = null; sl.cache = {}; skLoadPlaces(); }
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
        `<div class="sk-inst" title="${esc(x.source ? "來源：" + x.source : "")}"><div class="sk-body"><b>${esc(x.category ? x.category + " / " : "")}${esc(x.name)}</b>` +
        (x.link ? `<small>連結</small>` : "") + (x.source ? `<small>AgentRoom 裝的</small>` : "") +
        (x.synced ? `<small>Claude App 從 claude.ai 同步（到 claude.ai 管理）</small>` : "") +
        `<span class="sk-desc">${esc(x.description || "")}</span></div>` +
        (x.synced ? "" : `<button class="sk-rm" data-t="${esc(p.id)}" data-n="${esc(x.name)}" data-c="${esc(x.category || "")}">移除</button>`) + `</div>`).join("")
      : `<div class="sk-none">還沒有 skill</div>`;
    return `<div class="sk-group"><div class="sk-gh" style="--c:${color(p.agent)}"><i></i>${esc(p.label)}<small>${esc(tilde(p.dir || ""))}</small><span>${p.error ? "" : p.skills.length}</span></div>${rows}</div>`;
  }).join("");
  el.querySelectorAll(".sk-rm").forEach((b) => (b.onclick = () => skRemove(b)));
}

async function skRemove(b) {
  const place = (sk.places || []).find((p) => p.id === b.dataset.t);
  if (!place || !confirm(`從「${place.label}」移除 skill「${b.dataset.n}」？\n不會真的刪掉，會移到備份資料夾。`)) return;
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
const sl = { open: false, items: [], idx: 0, seq: 0, cache: {}, dismissed: null, data: null, q: "" };

function slashSkills() {
  if (AG[selected]?.instance) return Promise.resolve({ skills: [] });
  const key = selected + "|" + (cur ? cur.id : "") + (selected === "hermes" ? "|" + hermesProfile : "");
  const c = sl.cache[key];
  if (c && Date.now() - c.t < 60000) return c.p;
  const p = api(`/skills/menu?agent=${encodeURIComponent(selected)}&pid=${encodeURIComponent(cur ? cur.id : "")}`)
    .catch((e) => ({ skills: [], error: e.message === "not found"
      ? "AgentRoom 的服務還是舊版：⌘Q 結束 AgentRoom 再打開，就會有 skill 清單" : e.message }));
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

async function updateSlash() {
  const q = slashQuery();
  if (q === null || running || !cur) { sl.dismissed = null; return closeSlash(); }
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
  const d = sl.data;
  const who = aname(selected);
  let body;
  if (!d) body = `<div class="sl-msg">讀取 ${esc(who)} 的 skill…</div>`;
  else if (d.error && !d.skills.length) body = `<div class="sl-msg err">${esc(d.error)}</div>`;
  else if (!d.skills.length) body = `<div class="sl-msg">${esc(who)} 這裡還沒有 skill</div><button class="sl-add" data-add>＋ 安裝 skill…</button>`;
  else if (!sl.items.length) body = `<div class="sl-msg">沒有符合「${esc(sl.q)}」的 skill（Enter 會照原樣送出）</div>`;
  else body = sl.items.map((x, i) =>
    `<div class="sl-opt${i === sl.idx ? " on" : ""}" role="option" aria-selected="${i === sl.idx}" data-i="${i}">` +
    `<b>/${esc(x.name)}</b>${x.scope === "個人" ? "" : `<span class="tag">${esc(x.scope)}</span>`}` +
    `<span class="d">${esc(x.description || "")}</span></div>`).join("");
  const where = d && d.place ? (d.place.startsWith("host:") ? HN : LN) : "";
  el.innerHTML = `<div class="sl-head">給 ${esc(who)} 的 skill${where ? ` · ${where}` : ""}<span>↑↓ 選擇 · Enter 插入 · Esc 關閉</span></div><div class="sl-list">${body}</div>`;
  el.style.setProperty("--c", color(selected));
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

function closeSlash() {
  sl.seq++;
  if (!sl.open) return;
  sl.open = false;
  $("#slashMenu").hidden = true;
}

function chooseSlash(x) {
  if (!x) return;
  const inp = $("#input");
  const after = inp.value.slice(inp.selectionStart).replace(/^[\w.-]*/, "").replace(/^\s*/, "");
  inp.value = `/${x.name} ` + after;
  const pos = x.name.length + 2;
  inp.setSelectionRange(pos, pos);
  closeSlash();
  autosize(); renderComposer(); inp.focus();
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
  if (!p || !confirm(`把「${p.name}」從清單移除？\n資料夾和對話紀錄都不會被刪。`)) return;
  try {
    await api("/projects/" + id, { method: "DELETE" });
    if (cur && cur.id === id) { cur = null; showEmpty(); }
    loadProjects();
  } catch (e) { toast(e.message); }
}

function showEmpty() {
  ++projectRequest;
  $("#msgs").hidden = true; $("#empty").hidden = false; $("#composer").hidden = true; $("#resetBtn").hidden = true;
  $("#previewBtn").hidden = true; $("#preview").hidden = true; document.body.classList.remove("previewing", "pv-wide");
  $("#msgs").innerHTML = ""; $("#pname").textContent = ""; $("#ppath").textContent = "";
  selectAgentStatuses();
  sk.places = null;
  hermesProfile = ""; renderAgentStatus();  // no project: the Hermes agent picker shows the default one
}

let projectRequest = 0;
async function openProject(id) {
  const request = ++projectRequest;
  document.body.classList.remove("drawer");
  if (!cur || cur.id !== id) clearPending();
  if (es) { es.close(); es = null; }
  let j;
  try { j = await api(`/projects/${id}/messages`); } catch (e) { toast(e.message); return; }
  if (request !== projectRequest) return;
  cur = j.project; msgs = j.messages; running = j.running; hermesFiles = j.hermes_files !== false;
  hermesProfile = j.hermes_profile || "";
  sk.places = null;
  selectAgentStatuses();
  renderAgentStatus();  // the agent picker under Hermes is per project
  store.set("project", id);
  if (NATIVE) bridge.postMessage({ action: "viewing", pid: id });  // no notification for the project on screen
  $("#msgs").hidden = false; $("#empty").hidden = true; $("#composer").hidden = false; $("#resetBtn").hidden = false;
  $("#previewBtn").hidden = false;
  pv.info = null; pv.url = "";
  if (store.get("pvOpen", "") && window.innerWidth > 760) openPreview();
  else { setPreviewOpen(false); pvEl(".pv-frame").removeAttribute("src"); pvEl(".pv-stage").classList.remove("loaded"); }
  $("#pname").textContent = cur.name;
  renderPath();
  renderProjects();
  render();
  connect(id);
  $("#input").focus();
}

function connect(id) {
  es = new EventSource(`/api/projects/${id}/events?t=${encodeURIComponent(TOKEN)}`);
  es.onmessage = (e) => {
    if (!cur || cur.id !== id) return;
    const ev = JSON.parse(e.data);
    if (ev.type === "sync") {
      msgs = ev.messages; running = ev.running; render();
    } else if (ev.type === "turn_start") {
      if (!msgs.find((m) => m.id === ev.message.id)) msgs.push(ev.message);
      running = { agent: ev.agent, instance_name: ev.message.instance_name, profile: ev.message.profile || "", text: "", tools: [], started: ev.started };
      render(); loadProjects();
    } else if (ev.type === "delta" && running) {
      running.text += ev.text; queueLive();
    } else if (ev.type === "tool" && running) {
      running.tools.push(ev.tool); queueLive();
    } else if (ev.type === "turn_end") {
      running = ev.next || null;
      if (!msgs.find((m) => m.id === ev.message.id)) msgs.push(ev.message);
      render(); loadProjects();
      if (ev.message.error && /登入/.test(ev.message.error)) loadAgents(true);
      if (!$("#preview").hidden) {  // the agent may have changed the page: show the new version
        loadPreviewInfo();
        if (pvEl(".pv-auto").checked) reloadPreview();
      }
    } else if (ev.type === "reset") {
      msgs = []; running = null; render();
    }
  };
  // EventSource reconnects automatically. Each subscription starts with a fresh sync.
}

async function send() {
  if (!cur) return;
  if (running) {
    try { await api(`/projects/${cur.id}/stop`, { method: "POST" }); } catch (e) { toast(e.message); }
    return;
  }
  const input = $("#input");
  let text = input.value.trim();
  if (pending.some((p) => p.status === "up")) { toast("檔案還在上傳，好了再送"); return; }
  const files = pending.filter((p) => p.status === "ok").map((p) => ({ name: p.name, path: p.path }));
  if (!text && !files.length) return;
  if (hostOffline(cur)) { toast("請先重新配對這個專案的遠端主機。"); return; }
  const aliases = ORDER.filter(a => AG[a].nickname).map(a => [AG[a].nickname, a]);
  for (const p of AG.hermes.profiles || []) if (p.nickname) aliases.push([p.nickname, "hermes"]);
  let mention;
  if (text.startsWith("@")) {
    const match = aliases.sort((a, b) => b[0].length - a[0].length).find(([name]) =>
      text.slice(1, 1 + name.length).toLowerCase() === name.toLowerCase() &&
      (!text[1 + name.length] || /[\s,:：，]/.test(text[1 + name.length])));
    if (match) {
      mention = match[0]; pick(match[1]);
      text = text.slice(1 + mention.length).replace(/^[\s,:：，]+/, "");
      if (!text && !files.length) return;
    }
  }
  const m = text.match(/^@(claude|hermes|antigravity|gemini|codex)\b[\s,:：，]*/i);
  if (!mention && m) {
    const handle = m[1].toLowerCase();
    const target = handle === "antigravity" ? "gemini" : handle;
    if (target === "hermes" && !AG[selected]?.instance && !ORDER.includes("hermes")) {
      const available = ORDER.filter(a => AG[a]?.instance && AG[a].state === "ok");
      if (available.length !== 1) return toast("請選擇要呼叫的 Hermes，或使用它的暱稱。");
      pick(available[0]);
    } else if (target !== "hermes" || !AG[selected]?.instance) pick(target);
    text = text.slice(m[0].length).trim();
    if (!text && !files.length) return;
  }
  const raw = input.value;
  input.value = ""; autosize();
  try {
    await api(`/projects/${cur.id}/send`, { method: "POST", body: { agent: AG[selected]?.instance ? "hermes" : selected, instance: AG[selected]?.instance, mention, text, files } });
    clearPending(); renderComposer();
  } catch (e) {
    toast(e.message); input.value = raw; autosize();
  }
}

async function resetChat() {
  if (!cur || running) return;
  if (!confirm("開始新對話？\n目前的對話會封存起來，所有 agent 都從頭開始。")) return;
  try { await api(`/projects/${cur.id}/reset`, { method: "POST" }); msgs = []; render(); } catch (e) { toast(e.message); }
}

function autosize() {
  const t = $("#input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, 220) + "px";
  renderComposer();
}

/* ------------------------------------------------------------ browser preview
   Project pages come from the service's preview port (a separate origin: the page can't reach the
   AgentRoom token or API); dev servers and other sites load by their own URL. */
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
$("#sendBtn").onclick = send;
$("#menuBtn").onclick = () => document.body.classList.toggle("drawer");
$("#scrim").onclick = () => document.body.classList.remove("drawer");
$("#ppath").onclick = () => { if (cur) reveal(cur.path); };
$("#msgs").addEventListener("click", (e) => {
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
$("#input").addEventListener("input", () => { autosize(); updateSlash(); });
$("#input").addEventListener("click", () => updateSlash());
$("#input").addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== $("#input")) closeSlash(); }, 120));
$("#input").addEventListener("keydown", (e) => {
  if (slashKey(e)) return;
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); send(); }
});
document.addEventListener("pointerdown", (e) => {
  if (!menuState) return;
  if (e.target.closest("#modelMenu, button[data-model], [data-reasoning], [data-persona]")) return;
  closeModelMenu();
});
window.addEventListener("resize", () => closeModelMenu());
document.addEventListener("keydown", (e) => {
  if (locationBox.open) return;
  if (menuState) {
    if (e.key === "Escape") { e.preventDefault(); closeModelMenu(true); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); setMenuActive(menuState.idx + 1); return; }
    if (e.key === "ArrowUp") { e.preventDefault(); setMenuActive(menuState.idx - 1); return; }
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const [id, lab] = menuState.opts[menuState.idx];
      menuState.onPick(id, lab);
      return;
    }
  }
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
  if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "p" && cur) {
    e.preventDefault();
    return $("#preview").hidden ? openPreview() : setPreviewOpen(false);
  }
  if ((e.metaKey || e.ctrlKey) && /^[1-9]$/.test(e.key) && cur) {
    const a = ORDER[Number(e.key) - 1];
    if (a) { e.preventDefault(); pick(a); }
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
  try { await loadProjects(); } catch (e) { toast("連不到 AgentRoom 服務"); }
  const last = store.get("project", null);
  if (last && projects.find((p) => p.id === last)) openProject(last);
  else if (projects.length) openProject(projects[0].id);
  else showEmpty();
})();
