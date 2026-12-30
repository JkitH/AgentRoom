"use strict";
/* The first launch: check the agents, then choose a folder. Replay also offers a guided first message. */
const Setup = (function setup() {
  // loaded before app.js, so nothing here may use its helpers until start()
  const byId = (id) => document.getElementById(id);
  const box = byId("setup"), room = byId("room"), list = byId("steps");
  let guided, later, scanning, waiting, folder, who, poll, leaving, draft, token = 0;

  // the four built-in companions; ones switched off in settings stay out of it
  const crew = () => agentOrder.filter((a) => !allAgents[a].custom && allAgents[a].state !== "off");
  const stateNow = (a) => stateOf(a) || "checking";
  const here = () => crew().filter((a) => !["missing", "cli_missing", "checking"].includes(stateNow(a)));
  const ready = () => ORDER.filter((a) => stateOf(a) === "ok");
  const asleep = () => crew().filter((a) => stateNow(a) === "login");
  const names = (ids) => ids.map(aname).join("、");
  const direct = (a) => ["legacy_hermes", "ssh", "custom_cli"].includes(AG[a]?.approval?.mode);

  async function start(replay) {
    const me = ++token;
    clearInterval(poll);
    guided = !!replay;
    later = leaving = false;
    scanning = true;
    waiting = draft = "";
    folder = guided && cur ? cur.name : "";
    who = selected;
    box.hidden = false;
    $("#app").inert = true;
    shell(true);
    list.innerHTML = '<li class="step"></li><li class="step now"></li>';
    room.innerHTML = "";
    draw();
    await loadAgents(true);
    if (me !== token) return;
    scanning = false;
    draw();
  }

  /* the Mac window shrinks to the size of this card while it is up */
  function shell(small) { if (NATIVE) bridge.postMessage({ action: "setupWindow", small }); }

  function close() {
    ++token;
    clearInterval(poll);
    box.hidden = true;
    $("#app").inert = false;
    shell(false);
    firstRun = false;
    api("/settings", { method: "POST", body: { onboarded: true } }).catch((e) => toast(e.message));
  }

  function drawRoom(picking) {
    crew().forEach((a, i) => {
      const st = stateNow(a), ok = st === "ok", can = picking && ok;
      let seat = room.querySelector(`[data-seat="${a}"]`);
      if (!seat) {
        seat = document.createElement("button");
        seat.type = "button"; seat.className = "seat in"; seat.dataset.seat = a;
        seat.style.setProperty("--wait", i * 220 + "ms");
        seat.innerHTML = `<span class="clip"></span><span class="nm">${esc(aname(a))}</span>`;
        seat.onclick = () => { who = a; draw(); cheer(seat.querySelector(".ch")); };
        room.append(seat);
      }
      const pose = leaving && ok ? "happy" : scanning || st === "checking" ? "ok" : { ok: "ok", login: "sleep", error: "sleep" }[st] || "missing";
      const key = faceOf(a) + pose;
      if (seat.dataset.key !== key) {
        if (seat.dataset.pose === "sleep" && pose === "ok") seat.classList.add("woke");
        seat.dataset.key = key; seat.dataset.pose = pose;
        seat.querySelector(".clip").innerHTML = portrait(a, pose);
      }
      seat.disabled = !can;
      seat.classList.toggle("on", picking && who === a);
      seat.classList.toggle("dim", picking && who !== a && !ok);
      picking ? seat.setAttribute("aria-pressed", who === a) : seat.removeAttribute("aria-pressed");
    });
    room.querySelectorAll("[data-seat]").forEach((s) => crew().includes(s.dataset.seat) || s.remove());
  }

  function draw() {
    if (box.hidden) return;
    const available = ready(), canStart = !scanning && (available.length > 0 || later);
    const [agents, work] = list.children;
    if (!leaving && !available.includes(who)) who = available[0] || "";
    drawRoom(canStart && !!folder && !leaving);
    const tick = `<span class="tick"><span>1</span>${CHK_SVG}</span>`;
    const title = available.length ? `<span>${esc(names(available))} 已經準備好了</span>` : "之後再做";
    agents.classList.toggle("done", !!canStart && !!available.length);
    agents.classList.toggle("now", !canStart);
    const open = agents.querySelector("details")?.open || waiting;
    const info = `<div class="step-in">${agentHelp()}</div>`;
    update(agents, canStart
      ? `<details><summary class="step-h">${tick}${title}</summary>${info}</details>`
      : `<h3 class="step-h">${tick}找到你的夥伴</h3>${info}`);
    if (open && canStart) agents.querySelector("details").open = true;
    work.hidden = !canStart;
    const head = folder ? `<span>說第一句話</span>${button("change", "換一個資料夾", "bare")}` : "你想在哪個資料夾開始工作？";
    update(work, !canStart ? "" :
      `<div class="step-h"><span class="tick">2</span>${head}</div>` +
      `<div class="step-in">${folder ? `<p class="setup-folder no-i18n">${esc(folder)}</p>${firstMessage()}` : chooseFolder()}</div>`);
  }

  function update(el, html) {
    if (el.dataset.html === html) return;
    const input = el.querySelector(".first input");
    if (input) draft = input.value;
    el.dataset.html = html;
    el.innerHTML = html;
    wire(el);
  }

  const button = (act, text, cls = "main") => `<button type="button" class="btn ${cls}" data-do="${act}">${text}</button>`;
  const installLink = (a) => `<a href="${INSTALL_PAGES[a]}" target="_blank" rel="noopener">${esc(aname(a))}</a>`;

  function agentHelp() {
    if (scanning) return "<p>正在看看這台 Mac 上有誰…</p>";
    const gone = crew().filter((a) => ["missing", "cli_missing"].includes(stateNow(a)) && INSTALL_PAGES[a]);
    const need = asleep();
    if (waiting && need.includes(waiting)) return `<p>${NATIVE ? `終端機打開了。照著畫面登入 ${esc(aname(waiting))}，完成後這裡會自己打勾。` : esc(AG[waiting]?.hint || `請在終端機登入 ${aname(waiting)}，完成後按「檢查登入」。`)}</p>` +
      `<div class="row">${button("check", "檢查登入")}${button("cancel", "返回", "bare")}</div>`;
    const ok = ready().length;
    const hint = need.length ? `${esc(names(need))} 還在睡，用你的帳號登入就會醒來。`
      : ok ? "夥伴是能幫你看檔案、改檔案的 AI。"
      : here().length ? "目前連不上任何一位夥伴，檢查網路後再試一次。" : "這台 Mac 上還沒有夥伴。先裝好其中一位，再回來檢查。";
    const links = gone.length ? `<br>安裝方式：${gone.map(installLink).join("、")}` : "";
    const logins = need.map((a, n) => `<button type="button" class="btn ${n ? "soft" : "main"}" data-login="${esc(a)}">登入 ${esc(aname(a))}</button>`).join("");
    return `<p>${hint}${links}</p><div class="row">${logins}${button("scan", "再檢查一次", need.length ? "soft" : "main")}` +
      `${ok || later ? "" : button("later", need.length ? "之後再登入" : "之後再說", "bare")}</div>`;
  }

  function chooseFolder() {
    return `<p>夥伴會讀取和修改裡面的檔案。<br>之後可以再加其他資料夾。</p>` +
      `<div class="row">${button("folder", "選擇資料夾")}${button("remote", "在另一台電腦上", "bare")}${guided && cur ? button("keep", "不用換", "bare") : ""}</div>`;
  }

  function firstMessage() {
    if (leaving) return `<p>${esc(aname(who))} 收到了，馬上帶你過去。</p>`;
    if (!who) return `<p>還沒有夥伴準備好。登入其中一位就能開始。</p><div class="row">${button("login", "回去登入")}${button("enter", "先進去看看", "bare")}</div>`;
    const approval = AG[who]?.approval;
    const auto = ["interactive", "ssh_interactive"].includes(approval?.mode) && askNow(approval.target) !== "manual";
    const ssh = ["ssh_interactive", "ssh_unavailable"].includes(approval?.mode);
    const asks = auto ? `<span>${chatPolicy.mode === "allow" ? "除了危險的事，都不會先問你，會直接做。" : "一般的事不會先問你，會直接做。"}</span>` : "";
    const notice = ssh ? [onPlace(approval.target), approval.mode === "ssh_unavailable" ? "<span>現在連不上</span>" : asks].filter(Boolean).join(" · ")
      : auto ? asks : esc(aname(who)) + " 會直接執行指令，不會先問你。";
    return `<form class="first"><input aria-label="第一句話" placeholder="跟 ${esc(aname(who))} 說…" maxlength="300" autocomplete="off"><button class="go" aria-label="送出並開始" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button></form>` +
      `<p class="risk"${direct(who) || auto || ssh ? "" : " aria-hidden=\"true\""}>${notice}</p>` +
      `<div class="ideas">${IDEAS.map((t) => `<button type="button">${t}</button>`).join("")}</div>`;
  }

  async function check() {
    const me = token, before = asleep();
    await loadAgents(true);
    if (me !== token || box.hidden) return false;
    const woke = before.filter((a) => stateNow(a) === "ok");
    if (woke.includes(waiting)) {
      waiting = "";
      clearInterval(poll);
      const details = list.querySelector("details");
      if (details) details.open = false;
    }
    draw();
    return !!woke.length;
  }

  const actions = {
    async scan() {
      const me = token;
      scanning = true;
      draw();
      await loadAgents(true);
      if (me === token) { scanning = false; draw(); }
    },
    change() { folder = ""; draw(); },
    keep() { folder = cur.name; draw(); },
    later() { later = true; draw(); },
    cancel() { waiting = ""; clearInterval(poll); draw(); },
    async check() { if (!await check() && waiting) toast("還沒收到登入結果，完成後再按一次。"); },
    folder: () => askMacFolder(),
    remote: () => askFolder(),
    login() { later = false; draw(); },
    enter: () => close(),
  };

  function wire(inner) {
    inner.querySelectorAll("[data-do]").forEach((b) => (b.onclick = async () => { b.disabled = true; try { await actions[b.dataset.do](); } finally { b.disabled = false; } }));
    inner.querySelectorAll("[data-login]").forEach((b) => (b.onclick = async () => {
      const a = b.dataset.login, me = token;
      waiting = a;
      draw();
      await login(a);
      if (me !== token || waiting !== a) return;
      clearInterval(poll);
      let tries = 0, busy = false;
      poll = setInterval(async () => {
        if (++tries > 40 || box.hidden) return clearInterval(poll);
        if (busy || document.hidden) return;
        busy = true; await check(); busy = false;
      }, 5000);
    }));
    const form = inner.querySelector(".first");
    if (!form) return;
    const revision = chatPolicy?.revision;
    const { mode, remote_revision } = AG[who]?.approval || {};
    const input = form.querySelector("input"), send1 = form.querySelector(".go");
    input.oninput = () => (send1.disabled = !input.value.trim());
    input.value = draft;
    input.oninput();
    inner.querySelectorAll(".ideas button").forEach((b) => (b.onclick = () => { input.value = b.textContent; send1.disabled = false; send1.focus({ focusVisible: false }); }));
    form.onsubmit = async (e) => {
      e.preventDefault();
      const text = input.value.trim(), me = token;
      if (!text || !cur) return;
      leaving = true;
      draw();
      await new Promise((r) => setTimeout(r, calm() ? 0 : 900));
      if (me !== token) return;
      close();
      pick(who);
      $("#input").value = text;
      autosize();
      renderComposer();
      // The guide can be replayed in an existing project. Keep the first
      // message in the composer if the policy changed while it was open.
      if (revision !== chatPolicy?.revision) return toast(policyChanged);
      if (mode !== AG[who]?.approval?.mode || remote_revision !== AG[who]?.approval?.remote_revision) return toast(modeChanged);
      send();
    };
  }

  // Wait for the chosen project's catalog, including its remote permissions.
  function folderChosen(project) {
    if (box.hidden || cur?.id !== project.id) return;
    clearInterval(poll);
    waiting = "";
    if (!guided) {
      close();
      if (!ready().includes(selected) && ready().length) pick(ready()[0]);
      else $("#input").focus();
      return;
    }
    folder = project.name;
    later = true;
    draw();
    list.querySelector(".first input")?.focus({ preventScroll: true });
  }

  byId("setupSkip").onclick = () => { close(); toast("想再看一次，可以到設定打開新手教學"); };
  return { start, draw, folderChosen, get open() { return !box.hidden; } };
})();
