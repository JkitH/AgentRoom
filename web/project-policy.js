"use strict";

// The editor can inspect a different project without changing the conversation.
// Keep its draft and revision separate from the currently displayed chat.
const policyManager = (() => {
  const dialog = document.getElementById("policyConfirm");
  let pid, data, draft, error, saving, generation = 0;
  let policyStream = null;
  const path = () => `/projects/${pid}/approval-policy`;

  function close() {
    policyStream?.close();
    policyStream = null;
    generation++;
    pid = data = draft = null;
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
      const stream = new EventSource(`/api${path()}/events?t=${encodeURIComponent(TOKEN)}`);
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
      const result = await api(path());
      if (request !== generation) return;
      if (result.revision !== data?.revision) {
        if (data && draft !== data.mode) toast("專案權限已變更，請重新檢查設定。");
        if (dialog.open) dialog.close();
        draft = result.mode;
      }
      data = result;
      error = "";
    } catch (e) {
      if (request !== generation) return;
      if (dialog.open) dialog.close();
      data = null;
      error = e.message;
    }
    render();
  }

  function sync(id, policy) {
    if (id !== pid || !policy || saving || data?.revision === policy.revision) return;
    if (dialog.open) dialog.close();
    refresh();
  }

  async function save() {
    if (!data?.editable || saving || draft === data.mode) return;
    const request = ++generation;
    saving = true;
    error = "";
    render();
    try {
      const result = await api(path(), {method: "POST", body: {
        mode: draft, expected_revision: data.revision, confirmed: draft === "auto"
      }});
      if (request !== generation) return;
      if (pid === cur?.id && chatPolicy?.revision === data.revision) {
        chatPolicy = result;
        renderComposer();
      }
      data = result;
      draft = result.mode;
      toast("已儲存專案權限");
    } catch (e) {
      if (request !== generation) return;
      error = e.message;
      if (e.status === 409) {
        saving = false;
        toast(error);
        return refresh();
      }
    }
    if (request !== generation) return;
    saving = false;
    render();
  }

  function agentName(row) {
    return row.agent === "claude" ? "Claude Code" : row.name;
  }

  function agentRow(row) {
    const status = {ok:"可用", login:"未登入", missing:"未安裝", cli_missing:"缺少 CLI",
      checking:"檢查中", off:"已停用", error:"連線失敗", unknown:"尚未檢查"};
    const type = row.id.startsWith("hermes:") ? row.kind :
      row.agent === "hermes" && !row.mode.startsWith("ssh") ? "原生" : "";
    const identity = type ? ` · ${esc(type)}${row.id.includes(":") ? " · " + esc(row.id) : ""}` : "";
    let description;
    if (row.mode === "custom_cli") description = "無聊天室核准。依自訂 CLI 設定執行，可能直接改檔。";
    else if (row.mode === "legacy_hermes") description = "舊版 Hermes 略過指令核准，交接前仍需確認。";
    else if (row.mode === "ssh_interactive") description = "SSH · 遠端逐筆核准。只有 CLI 要求核准時才會顯示卡片。";
    else if (row.mode === "ssh_unavailable") description = "SSH · 無法核准。請檢查遠端夥伴的登入狀態並重新配對更新門衛。";
    else if (row.mode === "ssh") description = "遠端執行，依 SSH 主機設定處理。";
    else if (!row.operations.length) description = "目前無法自動放行，請檢查 Agent 狀態。";
    else {
      const ops = row.operations.map(op => op === "hermes" ? "一般指令" : approvalOps[op]).join("、");
      const exceptions = {
        claude:"MCP、派工工具及其他工具仍會詢問。",
        codex:"額外權限、指定網路連線與變更後的差異仍需確認。",
        gemini:"無法辨識或只支援單次授權的操作仍需確認。",
        hermes:"依每次請求判斷，僅支援單次授權或受限的操作仍需確認。"
      };
      description = "支援自動放行的操作包括" + ops + "。" + exceptions[row.agent];
    }
    return `<li><div><b class="no-i18n">${esc(agentName(row))}</b>${identity}
      <span class="policy-state">${status[row.state] || "暫時無法使用"}</span></div>
      <p class="sp-desc">${row.protocol ? esc(row.protocol) + " · " : ""}${esc(description)}</p></li>`;
  }

  function render() {
    const section = $("#sp-policy");
    if (!section || $("#settingsPage").hidden) return;
    const project = projects.find(p => p.id === pid);
    const title = "<h2>專案權限</h2>";
    if (!projects.length) {
      section.innerHTML = title + '<p class="sp-desc">加入專案後，即可設定核准方式。</p>';
      return;
    }
    const disabled = saving ? " disabled" : "";
    const options = projects.map(p => `<option class="no-i18n" value="${esc(p.id)}"${pid === p.id ? " selected" : ""}>${esc(p.name)} · ${esc(p.path)}</option>`).join("");
    let controls = "";
    if (!data) {
      if (!error) controls = '<p role="status" class="sp-desc">讀取設定中…</p>';
    } else if (!data.editable) {
      controls = `<p class="sp-desc">${data.local ? "請從本機的 AgentRoom 管理專案權限。" : "SSH 專案不適用本機自動放行。各夥伴支援的核准方式列在下方。"}</p>`;
    } else {
      const option = (value, label, hint) => `<label class="policy-option">
        <input type="radio" name="policyMode" value="${value}"${draft === value ? " checked" : ""}${disabled}>
        <span><b>${label}</b><span class="sp-desc">${hint}</span></span></label>`;
      controls = `<fieldset><legend>核准策略</legend><div class="policy-options">
        ${option("manual", "人工核准（預設）", "CLI 要求核准時，由你決定是否允許。")}
        ${option("auto", "自動放行", "自動允許下方支援的操作，並在對話留下紀錄。")}
        </div></fieldset>
        <p class="sp-desc">自動放行從下一則新需求開始。關閉後停止新增自動授權，已送達的授權無法追回。可在聊天室停止工作。</p>
        <div class="sp-inline policy-actions">
          <button type="button" id="policyCancel" class="sp-btn">取消</button>
          <button type="button" id="policySave" class="sp-btn primary-soft">儲存設定</button>
        </div>`;
    }
    section.innerHTML = title + `<div class="sp-card">
      <label for="policyProject">選擇專案</label>
      <select id="policyProject" class="sp-select"${disabled}>${options}</select>
      ${project ? `<div class="policy-location">${project.host === "host" ? "SSH" : "本機"} · <code>${esc(project.path)}</code></div>` : ""}
      ${data && data.local ? `<div class="policy-current">目前設定 · <b>${data.mode === "auto" ? "自動放行" : "人工核准"}</b></div>` : ""}
      ${controls}
      ${error ? `<div class="sp-warn" role="alert">${esc(error)} <button type="button" id="policyRetry" class="sp-btn">重新讀取</button></div>` : ""}
      </div>` + (data ? `<div class="sp-card"><b>各 Agent 的核准範圍</b>
      <p class="sp-desc">僅處理 CLI 提出的核准請求。多人改檔前仍分別詢問，合併由你決定。</p>
      <ul class="policy-agents">${data.agents.map(agentRow).join("")}</ul></div>` : "");
    $("#policyProject").onchange = e => open(e.target.value);
    if (error) $("#policyRetry").onclick = refresh;
    const button = $("#policySave");
    if (!button) return;
    function update() {
      button.disabled = $("#policyCancel").disabled = saving || draft === data.mode || !project;
    }
    update();
    for (const radio of section.querySelectorAll("input")) {
      radio.onchange = () => { draft = radio.value; update(); };
    }
    $("#policyCancel").onclick = () => { draft = data.mode; render(); };
    button.onclick = () => {
      if (draft === "manual") return save();
      dialog.querySelector("strong").textContent = project.name;
      dialog.querySelector("code").textContent = project.path;
      const agents = data.agents.filter(row => row.operations.length);
      const recipients = $("#policyRecipients");
      recipients.textContent = agents.map(row => row.id.startsWith("hermes:")
        ? `${agentName(row)} (${row.id})` : agentName(row)).join("、");
      recipients.parentElement.hidden = !agents.length;
      $("#policyUnavailable").hidden = !!agents.length;
      const revision = data.revision;
      dialog.returnValue = "";
      dialog.onclose = () => {
        if (data?.revision === revision && dialog.returnValue === "enable") save();
      };
      dialog.showModal();
    };
  }
  return {open, close, refresh, sync, render};
})();
