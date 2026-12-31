"use strict";

// Whether companions ask before they act. Settings can look at a different folder than the chat,
// so what it shows is kept apart from the conversation.
const policyManager = (() => {
  const dialog = document.getElementById("policyConfirm"), menu = document.getElementById("askMenu");
  // From the most careful to the least. The names match the switch beside the message box.
  const CHOICES = [
    ["manual", "一律詢問", "夥伴要權限時，每次都先問你。"],
    ["auto", "自動", "一般的事直接做，少見的才問你。"],
    ["allow", "一律同意", "辨識出高風險時才會先問你。"],
  ];
  // Asking less needs one more yes: [title, what can happen, the button that agrees]
  const CONFIRM = {
    auto: ["一般的事都不用問你？", "夥伴可能會直接改到或刪掉檔案，連這個資料夾外面的也有可能。之後加進來的夥伴也一樣。", "好，不用問我"],
    allow: ["以後都不用問你？", "只會攔下辨識出的高風險請求。夥伴可能直接執行指令、改檔案、連上網路、使用外部工具。可能會直接改到或刪掉檔案，連這個資料夾外面的也有可能。之後加進來的夥伴也一樣。", "好，一律同意"],
  };
  const DONE = {manual: "改好了，之後都會先問你", auto: "改好了，從下一則訊息開始，一般的事不用問你", allow: "改好了，從下一則訊息開始，辨識出高風險時才會問你"};
  const TEAM_DONE = {manual: "改好了，之後都會先問你", auto: "改好了，這次任務從下一步開始，一般的事不用問你", allow: "改好了，這次任務從下一步開始，辨識出高風險時才會問你"};
  let pid, data, error, saving, generation = 0;
  let policyStream = null;
  const path = (id) => `/projects/${id}/approval-policy`;

  /* Not asking needs one more yes. Returns nothing when the person changed their mind. */
  async function change(project, now, mode, remote) {
    if (mode !== "manual" && !await confirmed(project, mode, remote ? now.ssh : null)) return;
    const result = await api(path(project.id), {method: "POST", body: {mode, remote, expected_revision: now.revision, confirmed: mode !== "manual"}});
    if (project.id === cur?.id) {
      // They chose this themselves, so a half-written message needs no second look.
      if (draftApproval?.revision === now.revision) draftApproval.revision = result.revision;
      if (chatPolicy?.revision === now.revision) chatPolicy = result;
      renderComposer();
      refreshAgentPopover();
      refreshSettingsAsk();
    }
    toast(DONE[mode]);
    return result;
  }
  // A team keeps its own answer, for this task only.
  async function changeTeam(mode) {
    const task = Teams.current()?.id;
    if (mode !== "manual" && !await confirmed(cur, mode, null, true)) return;
    await Teams.setAsk(mode, task);
    toast(TEAM_DONE[mode]);
  }
  function confirmed(project, mode, ssh, team = false) {
    const remote = team ? askTarget(Teams.members()) : ssh?.target;
    const [title, risk, agree] = CONFIRM[mode];
    dialog.querySelector("h2").textContent = title;
    dialog.querySelector("#policyRisk").textContent = team ? risk.replace("之後加進來的夥伴也一樣。", "只限這次團隊任務。") : risk;
    const place = remote && at(hostLabel(remote)), where = dialog.querySelector("#policyWhere");
    where.hidden = !place;
    where.textContent = !place ? "" : project.host === "host" ? `資料夾${place}，檔案會在那台電腦上直接改。` :
      team ? `${place}工作的 Hermes 也一樣。` : `只適用於${place}工作的 Hermes。本機設定不變。`;
    dialog.querySelector("[value=enable]").textContent = agree;
    dialog.querySelector("strong").textContent = ssh ? [project.name, hostLabel(ssh.target), ssh.target].join(" · ") : project.name;
    dialog.querySelector("code").textContent = ssh ? ssh.cwd : project.path;
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((done) => (dialog.onclose = () => done(dialog.returnValue === "enable")));
  }

  /* One menu for the composer, companion cards and settings. */
  let opener, menuProject, menuPolicy;
  function closeMenu(refocus) {
    if (menu.hidden) return;
    menu.hidden = true;
    opener.setAttribute("aria-expanded", "false");
    if (refocus) opener.focus();
    opener = menuProject = menuPolicy = null;
  }
  function toggleMenu(button) {
    if (opener === button) return closeMenu();
    closeMenu();
    const scope = button.hasAttribute("data-team") ? {mode: Teams.ask()} : button.dataset.remote === "true" ? chatPolicy?.ssh : chatPolicy;
    if (!cur || !scope) return;
    opener = button;
    menuProject = cur;
    menuPolicy = chatPolicy;
    menu.innerHTML = CHOICES.map(([mode, name, about]) => `<button type="button" role="menuitemradio" data-ask="${mode}" aria-checked="${mode === scope.mode}">` +
      `${CHK_SVG}<b>${name}</b><small>${about}</small></button>`).join("");
    menu.hidden = false;
    opener.setAttribute("aria-expanded", "true");
    floatBy(menu, opener, !!opener.closest("#approvalHint"));
    menu.querySelector("[aria-checked=true]").focus({focusVisible: false});
  }
  menu.onclick = async (e) => {
    const mode = e.target.closest("[data-ask]")?.dataset.ask;
    if (!mode || !opener) return;
    const team = opener.hasAttribute("data-team"), remote = opener.dataset.remote === "true", project = menuProject, policy = menuPolicy;
    closeMenu(true);
    if (project.id !== cur?.id || policy.revision !== chatPolicy?.revision) return;
    if (mode === (team ? Teams.ask() : remote ? policy.ssh.mode : policy.mode)) return;
    try { await (team ? changeTeam(mode) : change(project, policy, mode, remote)); } catch (err) { toast(err.message); }
  };
  menu.onkeydown = (e) => {
    const items = [...menu.querySelectorAll("button")], i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus(); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
    if (e.key === "Tab") closeMenu(true);
  };
  document.addEventListener("click", e => {
    const button = e.target.closest(".approval-mode .ask");
    if (button) toggleMenu(button);
  });
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#askMenu, .approval-mode .ask")) closeMenu(); });
  window.addEventListener("resize", () => closeMenu());

  /* ---- the settings page */
  function close() {
    closeMenu();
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

  async function choose(mode, remote) {
    if (!data?.editable || saving || mode === (remote ? data.ssh.mode : data.mode)) return;
    const request = ++generation, project = projects.find((p) => p.id === pid);
    saving = true;
    try {
      const result = await change(project, data, mode, remote);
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

  function choices(remote) {
    const scope = remote ? data.ssh : data;
    const label = remote ? hostLabel(scope.target) + " · " + scope.cwd : LN;
    const heading = data.local && data.ssh ? `<b class="no-i18n policy-place">${esc(label)}</b>` : "";
    return heading + `<div class="policy-options" role="radiogroup" aria-label="${heading ? esc(label) : "要不要先問你"}">` +
      CHOICES.map(([mode, name, about]) => `<label class="policy-option">
        <input type="radio" name="${remote ? "sshPolicyMode" : "policyMode"}" value="${mode}"${scope.mode === mode ? " checked" : ""}${saving ? " disabled" : ""}>
        <span><b>${name}</b><span class="sp-desc">${about}</span></span></label>`).join("") + "</div>";
  }

  function render() {
    const section = $("#sp-policy");
    if (!section || $("#settingsPage").hidden) return;
    const title = `<h2>要不要先問你${explain("改成「自動」或「一律同意」，會從下一則訊息開始。改回「一律詢問」後，正在做的那一步不會自己停，要按對話裡的「停止」。")}</h2>`;
    if (!projects.length) {
      section.innerHTML = title + '<p class="sp-desc">先加入一個資料夾，就能在這裡設定。</p>';
      return;
    }
    const twins = (p) => projects.some((x) => x !== p && x.name === p.name);
    const options = projects.map(p => `<option class="no-i18n" value="${esc(p.id)}"${pid === p.id ? " selected" : ""}>${esc(p.name)}${p.host === "host" ? " · " + esc(hostLabel(p.ssh_target)) : ""}${twins(p) ? ` · ${esc(tilde(p.path))}` : ""}</option>`).join("");
    let body = "";
    if (!data) body = error ? "" : '<p role="status" class="sp-desc">讀取設定中…</p>';
    else if (!data.editable) body = `<p class="sp-desc">${data.local || data.ssh ? "這個設定要在打開 CoMons 的那台 Mac 上改。" : "先重新連上另一台電腦，才能改這個設定。"}</p>`;
    else {
      if (data.local) body += choices(false);
      if (data.ssh) body += choices(true);
      // Only "auto" leaves some of a companion's own requests to you. Group work always asks before anyone edits.
      const still = data.agents.filter(row => row.operations.length && (row.mode === "ssh_interactive" ? data.ssh?.mode : data.mode) === "auto");
      if (data.mode !== "manual" || (data.ssh && data.ssh.mode !== "manual")) body += `<details class="policy-more"><summary>哪些事還是會先問我</summary><ul>
        <li>辨識出的高風險操作，例如刪除整個專案</li>
        <li>大家各做一版的時候</li>
        <li>分工合作的時候（可以在那次任務裡另外改）</li>${still.map((row) => `<li><span class="no-i18n">${esc(row.name)}</span>：${STILL_ASKS[row.agent] || "少見的動作"}</li>`).join("")}</ul></details>`;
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
      radio.onchange = async () => {
        await choose(radio.value, radio.name === "sshPolicyMode");
        $(`#sp-policy input[name="${radio.name}"]:checked`)?.focus({focusVisible: false});
      };
    }
  }
  return {open, close, refresh, sync, render};
})();
