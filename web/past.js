"use strict";

/* Conversations put away in this folder: look for one, read it, take it back up. */
const Past = (() => {
  const box = document.querySelector("#pastBox"), find = document.querySelector("#pastFind"), body = document.querySelector("#pastBody");
  const back = box.querySelector("[data-back]"), foot = box.querySelector("footer"), go = document.querySelector("#pastGo");
  let chats = [], chat = null, asked = 0, timer = 0, pid = "";

  const day = (ts) => {
    const at = new Date(ts), days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(ts).setHours(0, 0, 0, 0)) / 864e5);
    return days <= 0 ? "今天 " + hhmm(ts) : days === 1 ? "昨天 " + hhmm(ts) :
      (at.getFullYear() === new Date().getFullYear() ? "" : at.getFullYear() + "/") + `${at.getMonth() + 1}/${at.getDate()}`;
  };
  const words = () => find.value.toLowerCase().split(/\s+/).filter(Boolean);
  function marked(text) {
    const found = words();
    if (!found.length) return esc(text);
    const parts = text.split(new RegExp(`(${found.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "i"));
    return parts.map((p, i) => i % 2 ? `<mark>${esc(p)}</mark>` : esc(p)).join("");
  }

  function list() {
    chat = null;
    back.hidden = foot.hidden = true;
    find.parentElement.hidden = false;
    document.querySelector("#pastTitle").textContent = "以前的對話";
    body.innerHTML = chats.length ? `<ul>${chats.map((c) => `<li><button type="button" data-chat="${esc(c.id)}">
      <b class="no-i18n">${c.first ? marked(c.first) : ""}</b>${c.first ? "" : "<b>只有附件</b>"}
      ${c.match && c.match.text !== c.first ? `<span class="hit no-i18n">${marked(c.match.text)}</span>` : ""}
      <small><time>${day(c.ts)}</time>${c.who.length ? ` · <span class="no-i18n">${c.who.map((w) => esc(speaker(w))).join("、")}</span>` : ""}</small>
    </button></li>`).join("")}</ul>` : `<p class="none">${find.value.trim() ? "找不到，換個字試試。" : "還沒有。按「新對話」之後，前一段會收在這裡。"}</p>`;
    body.scrollTop = 0;
  }
  async function load() {
    const mine = ++asked;
    try {
      const got = await api(`/projects/${pid}/past?q=${encodeURIComponent(find.value.trim())}`);
      if (mine !== asked || !box.open) return;
      chats = got.chats;
      list();
    } catch (e) { if (mine === asked && box.open) body.innerHTML = `<p class="none">${esc(e.message)}</p>`; }
  }
  async function read(id) {
    const mine = ++asked, from = chats.find((c) => c.id === id);
    let got;
    try { got = await api(`/projects/${pid}/past/${id}`); } catch (e) { return toast(e.message); }
    if (mine !== asked || !box.open) return;
    chat = id;
    find.parentElement.hidden = true;
    back.hidden = foot.hidden = false;
    document.querySelector("#pastTitle").textContent = from ? day(from.ts) : "以前的對話";
    body.innerHTML = got.messages.map((m) => {
      if (m.role === "user") return !m.text && !m.files?.length ? "" :
        `<div class="m user">${filesHTML(m.files)}${m.text ? `<div class="bubble">${bubbleText(m.text)}</div>` : ""}</div>`;
      const text = (m.text || "").slice(m.thought_end > 0 ? charsEnd(m.text, m.thought_end) : 0).trim();
      return text || m.error ? `<div class="m agent" style="--c:${color(speakerId(m))}"><div class="av">${portrait(speakerId(m))}</div><div class="said">
        <div class="who"><b class="no-i18n">${esc(speaker(m))}</b><span class="meta">${hhmm(m.ts)}</span></div>
        <div class="body">${text ? md(text) : `<p>${esc(m.error)}</p>`}</div></div></div>` : "";
    }).join("");
    const word = words()[0], hit = word && [...body.querySelectorAll(".bubble, .said > .body")].find((el) => el.textContent.toLowerCase().includes(word));
    if (hit) hit.scrollIntoView({block: "center"});
    else body.scrollTop = 0;
    go.disabled = false;
    back.focus({preventScroll: true});
  }

  function open() {
    if (!cur) return;
    pid = cur.id;
    chats = []; find.value = ""; body.innerHTML = "";
    find.parentElement.hidden = false;
    back.hidden = foot.hidden = true;
    box.showModal();
    find.focus();
    load();
  }
  find.addEventListener("input", (e) => {
    clearTimeout(timer);
    timer = setTimeout(load, e.isComposing ? 500 : 200);
  });
  body.addEventListener("click", (e) => {
    const pick = e.target.closest("[data-chat]");
    if (pick) return read(pick.dataset.chat);
    const image = e.target.closest("img.zoom");
    if (image) window.open(image.src);
  });
  back.onclick = () => { const id = chat; list(); body.querySelector(`[data-chat="${CSS.escape(id)}"]`)?.focus(); };
  box.querySelector("[data-close]").onclick = () => box.close();
  box.addEventListener("cancel", (e) => { if (chat) { e.preventDefault(); back.click(); } });
  go.onclick = async () => {
    go.disabled = true;
    const kept = msgs.length > 0;
    try {
      await api(`/projects/${pid}/past/${chat}`, {method: "POST"});
      box.close();
      toast(kept ? "換回來了。剛才那段也收進「以前的對話」。" : "換回來了，可以接著聊。");
      if (cur?.id === pid) $("#input").focus();
    } catch (e) { toast(e.message, 5000); go.disabled = false; }
  };
  document.querySelector("#pastBtn").onclick = open;
  return {open, show: (any) => { document.querySelector("#pastBtn").hidden = !cur || !any; }, get isOpen() { return box.open; }, close: () => box.close()};
})();

/* What everyone should remember in this folder. One line, one thing. */
const Notes = (() => {
  const box = document.querySelector("#notesBox"), text = document.querySelector("#notesText"), save = document.querySelector("#notesSave");
  const why = document.querySelector("#notesWhy");
  let pid = "", revision = "", before = "";

  const say = (words = "") => { why.textContent = words; why.hidden = !words; };
  async function open() {
    if (!cur) return;
    pid = cur.id;
    try {
      const got = await api(`/projects/${pid}/notes`);
      if (cur?.id !== pid) return;
      revision = got.revision;
      text.value = before = got.notes.join("\n");
    } catch (e) { return toast(e.message); }
    say();
    save.disabled = false;
    box.showModal();
    text.focus();
    text.setSelectionRange(text.value.length, text.value.length);
  }
  async function keep() {
    save.disabled = true;
    say();
    try {
      const got = await api(`/projects/${pid}/notes`, {method: "POST", body: {notes: text.value.split("\n"), revision}});
      box.close();
      toast(got.notes.length ? "記住了，下次說話就會照做。" : "都清掉了。");
    } catch (e) {
      say(e.message);
      if (e.status === 409) {  // changed elsewhere: keep these words, and add what is new there
        const got = await api(`/projects/${pid}/notes`).catch(() => null);
        if (got) {
          const mine = text.value.split("\n").map((l) => l.trim());
          text.value = [...text.value.split("\n").filter((l) => l.trim()), ...got.notes.filter((n) => !mine.includes(n))].join("\n");
          revision = got.revision;
        }
      }
    }
    save.disabled = false;
  }
  save.onclick = keep;
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !save.disabled) { e.preventDefault(); keep(); } });
  box.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => box.close()));
  box.addEventListener("cancel", (e) => { if (text.value !== before && !confirm("還沒存，要直接關掉嗎？")) e.preventDefault(); });
  document.querySelector("#notesBtn").onclick = open;
  return {get isOpen() { return box.open; }, close: () => box.close()};
})();
