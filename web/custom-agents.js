"use strict";

const customManager = (function manager() {
  const dialog = $("#cliEditor");
  const base = "/custom-agents";
  let data, loadError = "", generation = 0;
  let original, chosenFace = "", testId, testing = false, saving = false, formSession = 0;

  async function refresh() {
    const request = ++generation;
    try {
      const result = await api(base);
      if (request !== generation) return;
      data = result;
      loadError = "";
    } catch (e) {
      if (request !== generation) return;
      data = null;
      loadError = e.message;
    }
    render();
  }

  function render() {
    if (dialog.open) updateTestButton();
    const section = $("#sp-custom");
    if (!section) return;
    section.innerHTML = `<div class="cli-section-head"><h2>自己加的夥伴</h2>
      <button id="cliAdd" class="sp-btn primary-soft" ${data ? "" : "disabled"}>加一位</button></div>
      <p class="sp-lead">這台 Mac 上能用指令叫出來的 AI，都可以請進來單獨對話。</p>`;
    if (!data) {
      section.insertAdjacentHTML("beforeend", `<div class="sp-card">${esc(loadError || "讀取設定中…")}</div>`);
      return;
    }
    $("#cliAdd").onclick = () => openEditor(null, false);
    for (const error of data.errors) {
      section.insertAdjacentHTML("beforeend", `<div class="sp-warn">${esc(error)}。請修正 config.json 後重新開啟設定。</div>`);
    }
    for (const run of data.running) {
      const block = document.createElement("div");
      block.className = "sp-inline";
      block.innerHTML = `<span class="no-i18n">${esc(run.name)}</span> · 測試中 <button class="sp-btn">停止測試</button>`;
      block.querySelector("button").onclick = async () => {
        try {
          await api(`${base}/tests/${run.id}`, {method: "DELETE"});
          toast("已要求停止測試");
        } catch (e) { toast(e.message); }
        await refresh();
      };
      section.append(block);
    }
    if (!data.rows.length) {
      section.insertAdjacentHTML("beforeend", `<div class="sp-card sp-empty">還沒有自己加的夥伴。按「加一位」，請第一位進來。</div>`);
    }
    for (const row of data.rows) {
      const {agent, executable} = row;
      const card = document.createElement("div");
      card.className = "sp-card cli-card";
      card.innerHTML = `<div class="sp-card-head"><div class="sp-agent-id"><span class="tiny">${portrait(agent.id, !agent.enabled ? "missing" : executable.available ? "ok" : "sleep")}</span>
        <div><h3 class="no-i18n">${esc(agent.name)}</h3><code>${esc(agent.command)}</code></div></div>
        <label class="cli-toggle">${agent.enabled ? "在房間裡" : "先休息"}
        <span class="sp-switch"><input type="checkbox" aria-label="請它進房間" ${agent.enabled ? "checked" : ""}><span></span></span></label></div>
        <div class="sp-inline"><span class="cli-status ${executable.available ? "ok" : "err"}">${executable.available ? "找得到" : esc(executable.hint)}</span>${executable.path && executable.path !== agent.command ? `<code>${esc(executable.path)}</code>` : ""}</div>
        ${approvalNotice(row.approval)}
        <details class="face-more"><summary>換角色</summary>${facePicker(agent.id)}</details>
        <div class="cli-actions"><button class="sp-btn cli-edit">編輯</button><button class="sp-btn cli-try" ${agent.enabled ? "" : 'disabled title="先請它進房間才能試跑"'}>試跑</button>
        <button class="sp-btn ghost-danger cli-remove">移除</button></div>`;
      card.querySelector(".cli-edit").onclick = () => openEditor(row, false);
      card.querySelector(".cli-try").onclick = () => openEditor(row, true);
      card.querySelector("input").onchange = async e => {
        const enabled = e.target.checked;
        e.target.disabled = true;
        try {
          await change(row, {...agent, enabled});
          toast(enabled ? `${agent.name} 進來了` : `${agent.name} 先休息`);
        } catch (err) { toast(err.message); await refresh(); }
      };
      card.querySelector(".cli-remove").onclick = async () => {
        if (!confirm(`請「${agent.name}」離開？\n之前的對話和電腦上的檔案都會保留。`)) return;
        try {
          await change(row, null);
          toast(`${agent.name} 離開了`);
        } catch (e) { toast(e.message); await refresh(); }
      };
      section.append(card);
    }
    wireFaces(section);
  }

  async function change(row, agent) {
    const endpoint = base + "/entries" + (row ? "/" + encodeURIComponent(row.agent.id) : "");
    await api(endpoint, {method: agent ? "POST" : "DELETE", body: {agent, revision: row?.revision}});
    // A delayed write response can contain a snapshot from before a later edit.
    await Promise.all([refresh(), loadAgents(false)]);
  }

  const uuid = () => crypto.randomUUID().replace(/-/g, "");
  function openEditor(row, testTab) {
    ++formSession;
    original = row;
    const agent = row?.agent || {id: "cli-" + uuid().slice(0, 12), enabled: true, name: "", command: "", args: [], output: "text"};
    $("#cliTitle").textContent = row ? "編輯夥伴" : "加一位夥伴";
    chosenFace = row ? faceOf(agent.id) : Object.keys(FACES).filter((f) => !Object.values(faceMap).includes(f)).sort((x, y) => !!allAgents[x] - !!allAgents[y])[0] || "";
    drawFaces(agent.id);
    $("#cliId").value = agent.id;
    $("#cliName").value = agent.name;
    $("#cliCommand").defaultValue = agent.command;
    $("#cliCommand").value = agent.command;
    $("#cliFormat").value = agent.output;
    $("#cliEnabled").checked = agent.enabled;
    $("#cliEnabled").onchange();
    $("#cliArgs").replaceChildren();
    for (const arg of agent.args) addArg(arg);
    $("#cliFound").replaceChildren();
    if (row) showCheck(row.executable);
    $("#cliProject").innerHTML = '<option value="">暫時的資料夾</option>' + data.projects.map(p =>
      `<option class="no-i18n" value="${esc(p.id)}">${esc(p.name)} · ${esc(p.path)}</option>`).join("");
    $("#cliPrompt").value = I18N.t("你好，這是測試訊息。");
    $("#cliStatus").textContent = "";
    $("#cliOutput").textContent = "";
    showError("");
    testId = uuid();
    setBusy(false, false);
    tab(testTab);
    dialog.showModal();
    (testTab ? $("#cliPrompt") : $("#cliName")).focus();
  }

  function drawFaces(id) {
    $("#cliFace").innerHTML = `<b>角色</b>${facePicker(id, chosenFace)}`;
    $("#cliFace").querySelectorAll("[data-face]:not(:disabled)").forEach((b) => (b.onclick = () => {
      chosenFace = b.dataset.face;
      drawFaces(id);
      const again = $(`#cliFace [data-face="${chosenFace}"]`);
      again.focus({focusVisible: false});
      cheer(again.querySelector(".ch"));
    }));
  }

  function tab(testTab) {
    $("#cliSetup").hidden = testTab;
    $("#cliTest").hidden = !testTab;
    $("#cliSetupApproval").innerHTML = approvalNotice({mode: "custom_cli"}, {
      detail: "它會照自己原本的設定做事，加入前先確認過再試跑。"
    });
    for (const [id, active] of [["#cliSetupTab", !testTab], ["#cliTestTab", testTab]]) {
      $(id).classList.toggle("on", active);
      $(id).setAttribute("aria-pressed", active);
    }
    dialog.querySelector(".cli-scroll").scrollTop = 0;
    preview();
  }

  function addArg(value) {
    const row = document.createElement("div");
    row.className = "cli-line";
    row.innerHTML = `<textarea class="sp-in mono" rows="1" aria-label="執行參數"></textarea><button class="sp-btn" aria-label="上移參數">↑</button>
      <button class="sp-btn" aria-label="下移參數">↓</button><button class="sp-btn" aria-label="移除參數">×</button>`;
    row.firstChild.defaultValue = value;
    const [up, down, remove] = row.querySelectorAll("button");
    up.onclick = () => { if (row.previousElementSibling) row.previousElementSibling.before(row); };
    down.onclick = () => { if (row.nextElementSibling) row.nextElementSibling.after(row); };
    remove.onclick = () => row.remove();
    $("#cliArgs").append(row);
    return row.firstChild;
  }

  function exactValue(el) {
    // Browsers normalize textarea line endings. Keep the original spelling if untouched.
    return el.value === el.defaultValue.replace(/\r\n?/g, "\n") ? el.defaultValue : el.value;
  }

  function draft() {
    return {id: $("#cliId").value, name: $("#cliName").value, command: exactValue($("#cliCommand")),
      args: Array.from($("#cliArgs").querySelectorAll("textarea"), exactValue),
      output: $("#cliFormat").value, enabled: $("#cliEnabled").checked};
  }

  function validatedDraft() {
    for (const [id, message] of [["#cliName", "幫它取個名字。"], ["#cliCommand", "先填指令，才能請它進來。"]]) {
      if (!$(id).value.trim()) {
        tab(false);
        $(id).focus();
        throw new Error(message);
      }
    }
    return draft();
  }

  function preview() {
    const agent = draft();
    // Quote for display only. The API receives the original argv array.
    const quoteArg = s => /^[a-zA-Z0-9_./:=+-]+$/.test(s) ? s : "'" + s.replace(/'/g, "'\\''") + "'";
    $("#cliPreview").textContent = agent.command ? [agent.command, ...agent.args].map(quoteArg).join(" ") : "—";
    const project = data?.projects.find(p => p.id === $("#cliProject").value);
    $("#cliCwd").textContent = project?.path || (data?.temp_prefix || "") + testId;
    $("#cliTestApproval").innerHTML = approvalNotice({mode: "custom_cli"}, {
      detail: project ? "會在你選的資料夾裡跑，可能直接改檔案。"
        : "會從一個暫時的資料夾開始跑，但它仍可能動到其他檔案。"
    });
  }

  function showCheck(result) {
    const feedback = $("#cliFound");
    feedback.className = "cli-status " + (result.available ? "ok" : "err");
    feedback.innerHTML = `${result.available ? "找到了" : esc(result.hint)} <code>${esc(result.path)}</code>`;
  }

  function showError(message) {
    $("#cliError").textContent = message;
    $("#cliError").hidden = !message;
    if (message) $("#cliError").scrollIntoView({block: "nearest"});
  }

  function updateTestButton() {
    const saved = data?.rows.find(row => row.agent.id === $("#cliId").value);
    let hint = "";
    if (saved?.agent.enabled === false) hint = "它正在休息。先打開並儲存，再試跑。";
    else if (original && data && !saved) hint = "它已經離開了，請關閉這個視窗。";
    else if (original && saved && original.revision !== saved.revision) hint = "設定在別處改過了，請關閉後重新打開。";
    else if (!$("#cliEnabled").checked) hint = "先在基本設定裡打開它，再試跑。";
    $("#cliRun").disabled = testing || saving || !!hint;
    $("#cliTestHint").textContent = hint;
    $("#cliTestHint").hidden = !hint || testing;
  }

  function setBusy(isTesting, isSaving) {
    testing = isTesting;
    saving = isSaving;
    for (const id of ["#cliSave", "#cliClose", "#cliCancel", "#cliSetupTab", "#cliProject", "#cliPrompt"]) {
      $(id).disabled = testing || saving;
    }
    $("#cliTestTab").disabled = saving;
    $("#cliStop").hidden = !testing;
    $("#cliStop").disabled = false;
    updateTestButton();
  }

  function status(state) {
    const label = {running: "測試中…", reconnecting: "暫時讀不到測試輸出，正在重新連線…",
      stopping: "正在停止…", stopped: "已停止", success: "測試成功", failed: "測試失敗"};
    $("#cliStatus").textContent = label[state];
    $("#cliStatus").className = "cli-status " + (state === "success" ? "ok" : state === "failed" ? "err" : "");
  }

  $("#cliEnabled").onchange = () => {
    $("#cliEnabledText").textContent = $("#cliEnabled").checked ? "在房間裡" : "先休息";
    updateTestButton();
  };
  $("#cliAddArg").onclick = () => addArg("").focus();
  $("#cliSetupTab").onclick = () => tab(false);
  $("#cliTestTab").onclick = () => tab(true);
  $("#cliProject").onchange = preview;
  $("#cliCommand").oninput = () => $("#cliFound").replaceChildren();
  $("#cliCheck").onclick = async () => {
    const command = exactValue($("#cliCommand")), session = formSession;
    try {
      const result = await api(base + "/check", {method: "POST", body: {command}});
      if (session === formSession && exactValue($("#cliCommand")) === command) showCheck(result);
    } catch (e) { if (session === formSession) showError(e.message); }
  };

  $("#cliSave").onclick = async () => {
    showError("");
    try {
      const agent = validatedDraft();
      setBusy(false, true);
      await change(original, agent);
      if (chosenFace && chosenFace !== faceOf(agent.id)) await patchSettings({faces: {[agent.id]: chosenFace}}, "");
      dialog.close();
      toast(original ? "已儲存" : `${agent.name} 進來了`);
    } catch (e) { showError(e.message); await refresh(); }
    finally { setBusy(false, false); }
  };

  function retryable(error) {
    return !error.status || error.status === 408 || error.status === 429 || error.status >= 500;
  }

  async function followTest(path, result) {
    let offset = 0, delay = 125;
    while (true) {
      if (result?.status) {
        if (result.output) $("#cliOutput").append(document.createTextNode(result.output));
        offset = result.offset;
        status(result.status);
        if (!["running", "stopping"].includes(result.status)) {
          showError(result.error || "");
          return;
        }
        delay = 125;
      } else {
        status("reconnecting");
        delay = Math.min(3000, Math.max(500, delay * 2));
      }
      await new Promise(resolve => setTimeout(resolve, delay));
      try { result = await api(`${path}?offset=${offset}`, {signal: AbortSignal.timeout?.(10000)}); }
      catch (e) {
        if (!retryable(e)) throw e;
        result = null;
      }
    }
  }

  $("#cliRun").onclick = async () => {
    showError("");
    let agent;
    try { agent = validatedDraft(); }
    catch (e) { showError(e.message); return; }
    if (!$("#cliPrompt").value.trim()) { showError("請先填入測試訊息。"); $("#cliPrompt").focus(); return; }
    const endpoint = base + "/tests";
    setBusy(true, false);
    $("#cliStop").disabled = true;
    $("#cliOutput").replaceChildren();
    status("running");
    try {
      let result;
      try {
        result = await api(endpoint, {method: "POST", body: {
          agent, revision: original?.revision, text: $("#cliPrompt").value, project_id: $("#cliProject").value || null,
          test_id: testId, cwd: $("#cliCwd").textContent,
        }});
      } catch (e) {
        // The server may already have started the CLI. Look up this ID without resubmitting.
        if (!retryable(e)) throw e;
      }
      $("#cliStop").disabled = false;
      await followTest(`${endpoint}/${testId}`, result);
    } catch (e) { status("failed"); showError(e.message); }
    finally {
      setBusy(false, false);
      testId = uuid();
      preview();
      await refresh();
    }
  };
  $("#cliStop").onclick = async () => {
    const id = testId;
    $("#cliStop").disabled = true;
    try {
      await api(`${base}/tests/${id}`, {method: "DELETE", signal: AbortSignal.timeout?.(10000)});
      if (testing && id === testId) status("stopping");
    } catch (e) {
      if (testing && id === testId) { showError(e.message); $("#cliStop").disabled = false; }
    }
  };
  dialog.oncancel = e => { if (testing || saving) e.preventDefault(); };
  $("#cliClose").onclick = $("#cliCancel").onclick = () => dialog.close();
  return {refresh, render};
})();
