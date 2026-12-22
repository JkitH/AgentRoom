"use strict";

// Whether companions ask before they act. Settings can look at a different folder than the chat,
// so what it shows is kept apart from the conversation.
const policyManager = (() => {
  const dialog = document.getElementById("policyConfirm"), menu = document.getElementById("askMenu");
  const CHOICES = [
    ["manual", "先問我（建議）", "想改檔案或執行動作時，先跳出卡片問你。"],
    ["auto", "一般的事不用問我", "直接做，做了什麼會記在對話裡。"],
  ];
  let pid, data, error, saving, generation = 0;
  let policyStream = null;
  const path = (id) => `/projects/${id}/approval-policy`;

  /* Not asking needs one more yes. Returns nothing when the person changed their mind. */
  async function change(project, now, mode) {
    if (mode === "auto" && !await confirmed(project)) return;
    const result = await api(path(project.id), {method: "POST", body: {mode, expected_revision: now.revision, confirmed: mode === "auto"}});
    if (project.id === cur?.id) {
      // They chose this themselves, so a half-written message needs no second look.
      if (draftApproval?.revision === now.revision) draftApproval.revision = result.revision;
      if (chatPolicy.revision === now.revision) chatPolicy = result;
      renderComposer();
    }
    toast(mode === "auto" ? "改好了，從下一則訊息開始不用問你" : "改好了，之後會先問你");
    return result;
  }
  function confirmed(project) {
    dialog.querySelector("strong").textContent = project.name;
    dialog.querySelector("code").textContent = project.path;
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((done) => (dialog.onclose = () => done(dialog.returnValue === "enable")));
  }

  /* ---- the switch beside the message box */
  const opener = () => $("#approvalHint .ask");
  function closeMenu(refocus) {
    if (menu.hidden) return;
    menu.hidden = true;
    opener()?.setAttribute("aria-expanded", "false");
    if (refocus) opener()?.focus();
  }
  function toggleMenu() {
    if (!menu.hidden) return closeMenu();
    menu.innerHTML = CHOICES.map(([mode, name, about]) => `<button type="button" role="menuitemradio" data-ask="${mode}" aria-checked="${mode === chatPolicy.mode}">` +
      `${CHK_SVG}<b>${name}</b><small>${about}</small></button>`).join("");
    menu.hidden = false;
    opener().setAttribute("aria-expanded", "true");
    floatBy(menu, opener(), true);
    menu.querySelector("[aria-checked=true]").focus({focusVisible: false});
  }
  menu.onclick = async (e) => {
    const mode = e.target.closest("[data-ask]")?.dataset.ask, project = cur;
    if (!mode) return;
    closeMenu(true);
    if (mode === chatPolicy.mode) return;
    try { await change(project, chatPolicy, mode); } catch (err) { toast(err.message); }
  };
  menu.onkeydown = (e) => {
    const items = [...menu.querySelectorAll("button")], other = items[1 - items.indexOf(document.activeElement)];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); other?.focus(); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
  };
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#askMenu, #approvalHint .ask")) closeMenu(); });
  window.addEventListener("resize", () => closeMenu());

  /* ---- the settings page */
  function close() {
    policyStream?.close();
    policyStream = null;
    generation++;
    pid = data = null;
    saving = false;
    error = "";
    if (dialog.open) dialog.close();
  }

  function open(id = cur?.id || projects[0]?.id) {
    close();
    pid = id;
    // The chat already listens to its own project. Only watch a second
    // project while editing it, without subscribing to its conversation.
    if (id && id !== cur?.id) {
      const stream = new EventSource(`/api${path(id)}/events?t=${encodeURIComponent(TOKEN)}`);
      policyStream = stream;
      stream.onmessage = event => {
        if (stream === policyStream) sync(id, JSON.parse(event.data).policy);
      };
    }
    render();
    refresh();
  }

  async function refresh() {
    if (!pid || saving) return;
    const request = ++generation;
    try {
      const result = await api(path(pid));
      if (request !== generation) return;
      data = result;
      error = "";
    } catch (e) {
      if (request !== generation) return;
      data = null;
      error = e.message;
    }
    render();
  }

  // Someone changed it elsewhere. An open question was about the old setting.
  function sync(id, policy) {
    if (id === cur?.id) closeMenu();
    if ((id === pid || id === cur?.id) && dialog.open && policy) dialog.close();
    if (id === pid && policy && !saving && data?.revision !== policy.revision) refresh();
  }

  async function choose(mode) {
    if (!data?.editable || saving || mode === data.mode) return;
    const request = ++generation, project = projects.find((p) => p.id === pid);
    saving = true;
    try {
      const result = await change(project, data, mode);
      if (request !== generation) return;
      if (result) data = result;
    } catch (e) {
      if (request !== generation) return;
      toast(e.message);
      if (e.status === 409) { saving = false; return refresh(); }
    }
    saving = false;
    render();
  }

  // What each companion still asks about when the everyday things don't need a yes.
  const STILL_ASKS = {claude: "使用外部工具，或把工作交給別的幫手", codex: "連上網路，或想多要權限", gemini: "看不出要做什麼的動作", hermes: "比較危險的指令"};
  const NEVER_ASKS = ["custom_cli", "legacy_hermes", "ssh"];

  function render() {
    const section = $("#sp-policy");
    if (!section || $("#settingsPage").hidden) return;
    const title = `<h2>要不要先問你${explain("選「不用問我」，會從下一則訊息開始。改回「先問我」後，正在做的那一步不會自己停，要按對話裡的「停止」。")}</h2>`;
    if (!projects.length) {
      section.innerHTML = title + '<p class="sp-desc">先加入一個資料夾，就能在這裡設定。</p>';
      return;
    }
    const twins = (p) => projects.some((x) => x !== p && x.name === p.name);
    const options = projects.map(p => `<option class="no-i18n" value="${esc(p.id)}"${pid === p.id ? " selected" : ""}>${esc(p.name)}${twins(p) ? ` · ${esc(tilde(p.path))}` : ""}</option>`).join("");
    let body = "";
    if (!data) body = error ? "" : '<p role="status" class="sp-desc">讀取設定中…</p>';
    else if (!data.editable) body = `<p class="sp-desc">${data.local ? "這個設定要在打開 AgentRoom 的那台 Mac 上改。" : "這個資料夾在另一台電腦上，不能改成不用問。"}</p>`;
    else {
      body = `<div class="policy-options" role="radiogroup" aria-label="要不要先問你">` + CHOICES.map(([mode, name, about]) => `<label class="policy-option">
        <input type="radio" name="policyMode" value="${mode}"${data.mode === mode ? " checked" : ""}${saving ? " disabled" : ""}>
        <span><b>${name}</b><span class="sp-desc">${about}</span></span></label>`).join("") + "</div>";
      const still = data.agents.filter((row) => row.operations.length);
      body += `<details class="policy-more"><summary>哪些事還是會先問我</summary><ul>
        <li>大家各做一版的時候</li>
        <li>團隊協作時，成員提出的每一項請求</li>${still.map((row) => `<li><span class="no-i18n">${esc(row.name)}</span>：${STILL_ASKS[row.agent] || "少見的動作"}</li>`).join("")}</ul></details>`;
    }
    const never = data?.agents.filter((row) => NEVER_ASKS.includes(row.mode)) || [];
    if (never.length) body += `<p class="policy-never"><span class="no-i18n">${never.map((row) => esc(row.name)).join("、")}</span> 不會先問你，可能直接改檔案。</p>`;
    section.innerHTML = title + `<div class="sp-card">
      <label for="policyProject">哪個資料夾</label>
      <select id="policyProject" class="sp-select">${options}</select>
      ${body}
      ${error ? `<div class="sp-warn" role="alert">${esc(error)} <button type="button" id="policyRetry" class="sp-btn">重新讀取</button></div>` : ""}
      </div>`;
    $("#policyProject").onchange = e => open(e.target.value);
    if (error) $("#policyRetry").onclick = refresh;
    for (const radio of section.querySelectorAll("input")) {
      radio.onchange = async () => { await choose(radio.value); $(`#sp-policy input[value="${data?.mode}"]`)?.focus({focusVisible: false}); };
    }
  }
  return {open, close, refresh, sync, render, toggleMenu, closeMenu};
})();
