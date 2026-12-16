"use strict";
/* The first launch: four short steps that tick themselves off. Skippable, and settings can replay it. */
const Setup = (function setup() {
  const TITLES = ["找到你的夥伴", "登入", "選一個資料夾", "說第一句話"];
  // loaded before app.js, so nothing here may use its helpers until start()
  const byId = (id) => document.getElementById(id);
  const box = byId("setup"), room = byId("room"), list = byId("steps");
  let at, done, later, scanning, waiting, folder, who, poll, leaving, token = 0;

  // the four built-in companions; ones switched off in settings stay out of it
  const crew = () => agentOrder.filter((a) => !allAgents[a].custom && allAgents[a].state !== "off");
  const stateNow = (a) => allAgents[a]?.state || "checking";
  const here = () => crew().filter((a) => !["missing", "cli_missing", "checking"].includes(stateNow(a)));
  const ready = () => crew().filter((a) => stateNow(a) === "ok");
  const asleep = () => crew().filter((a) => stateNow(a) === "login");
  const names = (ids) => ids.map(aname).join("、");
  const direct = (a) => ["legacy_hermes", "ssh", "custom_cli"].includes(AG[a]?.approval?.mode);

  async function start(replay) {
    const me = ++token;
    at = 0; done = [false, false, false, false]; later = false; waiting = ""; leaving = false; scanning = true;
    folder = replay && cur ? cur.name : "";
    done[2] = !!folder;
    who = selected;
    box.hidden = false;
    $("#app").inert = true;
    shell(true);
    list.innerHTML = TITLES.map((t, i) => `<li class="step"><button type="button" class="step-h"><span class="tick"><span>${i + 1}</span>${CHK_SVG}</span><span>${t}</span><span class="sum"></span></button>` +
      `<div class="step-b"><div><div class="step-in"></div></div></div></li>`).join("");
    list.querySelectorAll(".step-h").forEach((b, i) => (b.onclick = () => go(i)));
    room.innerHTML = "";
    draw();
    const pause = (ms) => new Promise((r) => setTimeout(r, ms));
    await Promise.all([loadAgents(true), pause(calm() ? 0 : 1500)]);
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

  function go(step) {
    at = step;
    if (step === 3 && !ready().includes(who)) who = ready()[0] || "";
    draw();
    if (step === 3 && matchMedia("(hover:hover)").matches) setTimeout(() => list.querySelector(".first input")?.focus({ preventScroll: true }), 380);
  }
  function next() {
    done[at] = true;
    let n = at + 1;
    while (n < 3 && done[n]) n++;
    go(n);
  }

  function drawRoom() {
    const picking = at === 3 && !done[3];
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
    drawRoom();
    const sums = [done[0] && `找到 ${here().length} 位`, done[1] ? "都登入了" : later && "之後再做", folder, done[3] && "送出了"];
    list.querySelectorAll(".step").forEach((li, i) => {
      li.classList.toggle("now", at === i);
      li.classList.toggle("done", done[i]);
      const head = li.querySelector(".step-h");
      head.disabled = at === i || done[3] || !(done[i] || (i === 1 && later));
      head.setAttribute("aria-expanded", at === i);
      li.querySelector(".sum").textContent = at === i ? "" : sums[i] || "";
      li.querySelector(".sum").classList.toggle("no-i18n", i === 2);
      if (at !== i) return;
      const inner = li.querySelector(".step-in"), html = body(i);
      if (inner.dataset.html !== html) { inner.dataset.html = html; inner.innerHTML = html; wire(inner); }
    });
  }

  const button = (act, text, cls = "main") => `<button type="button" class="btn ${cls}" data-do="${act}">${text}</button>`;
  const installLink = (a) => `<a href="${INSTALL_PAGES[a]}" target="_blank" rel="noopener">${esc(aname(a))}</a>`;

  function body(i) {
    if (i === 0) {
      if (scanning) return "<p>正在看看這台 Mac 上有誰…</p>";
      const gone = crew().filter((a) => ["missing", "cli_missing"].includes(stateNow(a)) && INSTALL_PAGES[a]);
      if (!here().length) return `<p>這台 Mac 上還沒有夥伴。先裝好其中一位，再回來檢查。<br>安裝方式：${gone.map(installLink).join("、")}</p><div class="row">${button("scan", "再檢查一次")}</div>`;
      return `<p>夥伴是能幫你看檔案、改檔案的 AI。${gone.length ? `<br>還沒安裝的，想用時再裝就好：${gone.map(installLink).join("、")}` : ""}</p><div class="row">${button("next", "下一步")}</div>`;
    }
    if (i === 1) {
      const need = asleep();
      if (!need.length) return ready().length
        ? `<p>${esc(names(ready()))} 都登入了。</p><div class="row">${button("next", "下一步")}</div>`
        : `<p>目前連不上任何一位夥伴，檢查網路後再試一次。</p><div class="row">${button("scan", "再檢查一次")}${button("later", "之後再說", "bare")}</div>`;
      if (waiting && need.includes(waiting)) return `<p>${NATIVE ? `終端機打開了。照著畫面登入 ${esc(aname(waiting))}，完成後這裡會自己打勾。` : esc(AG[waiting]?.hint || `請在終端機登入 ${aname(waiting)}，完成後按「檢查登入」。`)}</p>` +
        `<div class="row">${button("check", "檢查登入")}${button("cancel", "返回", "bare")}</div>`;
      return `<p>${esc(names(need))} 還在睡，用你的帳號登入就會醒來。${ready().length ? `<br>${esc(names(ready()))} 已經登入了。` : ""}</p>` +
        `<div class="row">${need.map((a, n) => `<button type="button" class="btn ${n ? "soft" : "main"}" data-login="${esc(a)}">登入 ${esc(aname(a))}</button>`).join("")}${button("later", "之後再登入", "bare")}</div>`;
    }
    if (i === 2) return `<p>夥伴會讀取和修改裡面的檔案。<br>之後可以再加其他資料夾。</p><div class="row">${button("folder", folder ? "換一個資料夾" : "選擇資料夾")}${folder ? button("next", "不用換", "bare") : button("remote", "在另一台電腦上", "bare")}</div>`;
    if (leaving) return `<p>${esc(aname(who))} 收到了，馬上帶你過去。</p>`;
    if (!who) return `<p>還沒有夥伴準備好。登入其中一位就能開始。</p><div class="row">${button("login", "回去登入")}${button("enter", "先進去看看", "bare")}</div>`;
    const approval = AG[who]?.approval;
    const auto = chatPolicy?.mode === "auto" && approval?.mode === "interactive";
    const ssh = approval?.mode === "ssh_interactive" ? "SSH · 遠端逐筆核准"
      : approval?.mode === "ssh_unavailable" ? "SSH · 無法核准" : "";
    const target = [approval?.target, approval?.route && "Profile " + approval.route.profile].filter(Boolean).join(" · ");
    const notice = ssh ? `${ssh} · <span class="no-i18n">${esc(target)}</span>`
      : auto ? "自動放行已開啟，符合條件的操作會自動允許。" : esc(aname(who)) + " 會直接執行指令，不會先問你。";
    return `<form class="first"><input aria-label="第一句話" placeholder="跟 ${esc(aname(who))} 說…" maxlength="300" autocomplete="off"><button class="go" aria-label="送出並開始" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button></form>` +
      `<p class="risk"${direct(who) || auto || ssh ? "" : " aria-hidden=\"true\""}>${notice}</p>` +
      `<div class="ideas">${IDEAS.map((t) => `<button type="button">${t}</button>`).join("")}</div>`;
  }

  async function check() {
    const me = token, before = asleep();
    await loadAgents(true);
    if (me !== token || box.hidden) return false;
    const woke = before.filter((a) => stateNow(a) === "ok");
    if (woke.length) { waiting = ""; clearInterval(poll); if (!asleep().length && at === 1) done[1] = true; }
    draw();
    if (woke.length && !asleep().length && at === 1) setTimeout(() => me === token && at === 1 && next(), 900);
    return !!woke.length;
  }

  const actions = {
    next,
    async scan() { scanning = true; at = 0; draw(); await loadAgents(true); scanning = false; draw(); },
    later() { later = true; waiting = ""; clearInterval(poll); go(done[2] ? 3 : 2); },
    cancel() { waiting = ""; clearInterval(poll); draw(); },
    async check() { if (!await check() && waiting) toast("還沒收到登入結果，完成後再按一次。"); },
    folder: () => askMacFolder(),
    remote: () => askFolder(),
    login() { go(1); },
    enter: () => close(),
  };

  function wire(inner) {
    inner.querySelectorAll("[data-do]").forEach((b) => (b.onclick = async () => { b.disabled = true; try { await actions[b.dataset.do](); } finally { b.disabled = false; } }));
    inner.querySelectorAll("[data-login]").forEach((b) => (b.onclick = async () => {
      const a = b.dataset.login;
      waiting = a;
      draw();
      await login(a);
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
    inner.querySelectorAll(".ideas button").forEach((b) => (b.onclick = () => { input.value = b.textContent; send1.disabled = false; send1.focus({ focusVisible: false }); }));
    form.onsubmit = async (e) => {
      e.preventDefault();
      const text = input.value.trim(), me = token;
      if (!text || !cur) return;
      done[3] = leaving = true;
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

  /* called once a folder has really been added */
  function folderChosen(project) {
    if (box.hidden) return;
    folder = project.name;
    done[2] = true;
    draw();
    const me = token;
    setTimeout(() => me === token && at === 2 && go(3), 320);
  }

  byId("setupSkip").onclick = () => { close(); toast("想再看一次，可以到設定打開新手教學"); };
  return { start, draw, folderChosen, get open() { return !box.hidden; } };
})();
