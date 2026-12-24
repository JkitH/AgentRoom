"use strict";

// The visible stop button always targets the active request. Enter and the
// separate submit button address a specific run and a specific recipient.
const LiveTask = (() => {
  const labels = {steer: "立即插話", takeover: "接手這一步", assist: "加入協助", queue: "排到最後", resume: "接續這一步"};
  const lead = () => runs.find(r => r.live && !r.assisting) || (!runs.length && paused);
  let paused = null, previous = "", busy = false;
  const setPaused = r => { paused = r || null; };
  function binding() {
    const r = lead();
    return r ? r.run_id + (r === paused ? "/paused" : "") : null;
  }
  // A read-only invitation must never turn into a new writable request
  // just because the active step finished while the user was typing.
  function canSend() {
    if (busy) return false;
    if (draftApproval && draftApproval.pid === cur?.id && draftApproval.task !== binding()) {
      draftApproval.task = binding();
      toast("工作已切換，請確認目前的夥伴再送出。");
      return false;
    }
    return true;
  }
  const name = m => '<b class="no-i18n">' + esc(speaker(m)) + '</b>';
  const row = (button, text, id) => '<button type="button" data-action="' + button + '" data-id="' +
    esc(id) + '">' + text + '</button>';

  function follow() {
    const r = lead();
    if (previous !== r?.run_id && r && !$("#input").value && !pending.length) {
      const key = r.instance ? "hermes:" + r.instance : r.agent;
      if (ORDER.includes(key)) selected = key;
      paired = false;
    }
    previous = r?.run_id;
  }

  function intent(r, draft) {
    const target = draftTarget(draft);
    const same = r.recipient === target.key;
    const helper = r.live.helpers.some(h => h.recipient === target.key);
    const action = paused === r ? "resume" : same ? "steer" : "assist";
    const invalid = draft.steps || draft.mode || draft.unknown?.length || !ORDER.includes(target.agent) || AG[target.agent]?.custom;
    return {target, same, helper, action, invalid};
  }

  function render(draft) {
    const r = lead(), stop = $("#sendBtn"), bar = $("#taskBar"), actions = $("#liveActions");
    bar.hidden = actions.hidden = !r;
    stop.hidden = !!r && r === paused;
    if (!r) {
      if (stop.parentNode === $("#taskStop")) actions.before(stop);
      return;
    }
    const {target, same, helper, action, invalid} = intent(r, draft);
    const resting = r === paused, queue = r.live.queue;
    const alt = $("#liveAlt"), go = $("#liveSend");
    if (stop.parentNode !== $("#taskStop")) $("#taskStop").append(stop);
    stop.disabled = resting || r.stopping;
    $("#taskLead").innerHTML = name(r) + " · <span>" + (resting ? "已暫停" : r.switching ? "正在更新任務…" :
      awaitingApproval(r) ? "在等你決定" : "正在忙") + "</span>" +
      (r.step ? " · " + (r.step.index + 1) + " / " + r.step.count : "");
    $("#taskHelpers").innerHTML = r.live.helpers.map(h =>
      '<div class="task-row"><span>' + name(h) + " · <span>唯讀協助中</span></span>" +
      row("leave", "結束協助", h.id) + "</div>").join("");
    $("#taskQueue").hidden = !queue;
    $("#taskQueue").innerHTML = !queue ? "" : "<div><span>分工結束後送給</span> " + name(queue) +
      '<span class="queued-text no-i18n">' + esc(queue.text || queue.files.map(f => f.name).join(", ")) +
      "</span></div>" + (queue.recipient === r.recipient ? row("now", "現在插話", queue.id) : "") +
      row("cancel_queue", "取消排隊", queue.id);
    const selectedName = '<b class="no-i18n">' + esc(draft.handle?.nickname || aname(target.agent)) + "</b>";
    const hint = invalid ? "請一次選一位內建夥伴。" : resting ? "接續目前步驟，保留後續分工" :
      same ? "依新指示繼續，保留後續分工" : "只看不改，原本的夥伴繼續做";
    $("#liveHint").innerHTML = (invalid ? "" : selectedName + " · ") + "<span>" + hint + "</span>";
    $("#input").placeholder = resting ? "輸入新指示，接續這一步…" : same ? "隨時補充或調整方向…" : "想請它怎麼協助？";
    go.textContent = busy ? "傳送中…" : helper && !same ? "傳給協助者" : labels[action];
    go.disabled = busy || (!resting && r.switching) || !!invalid || (!draft.text?.trim() && !pending.length);
    alt.textContent = resting ? "另開任務" : same ? labels.queue : labels.takeover;
    alt.hidden = !resting && (!!invalid || (same && !!queue));
    alt.disabled = resting ? busy : go.disabled;
  }

  async function post(r, body) {
    const pid = cur.id;
    return api("/projects/" + pid + "/live", {method: "POST", body: {
      run_id: r.run_id, request_id: r.request_id, ...body
    }});
  }

  async function submit(alternate = false) {
    const r = lead();
    if (!r || busy || (r !== paused && r.switching)) return;
    const input = $("#input"), raw = input.value, draft = addressedDraft(raw.trim());
    const {target, same, action, invalid} = intent(r, draft);
    if (alternate && r === paused) return control("dismiss");
    if (invalid) return toast("請一次選一位內建夥伴。");
    if (pending.some(p => p.status !== "ok")) return toast("請再確認訊息和附件。");
    if (!draft.text.trim() && !pending.length) return;
    if (!canSend()) return;
    if (changedRecipient(target)) return toast(recipientChanged);
    if (draftApproval && draftApproval.revision !== chatPolicy?.revision) {
      draftApproval.revision = chatPolicy?.revision;
      return toast(policyChanged);
    }
    if (draftApproval && (draftApproval.mode !== target.mode || draftApproval.remoteRevision !== target.remoteRevision)) {
      draftApproval.mode = target.mode; draftApproval.remoteRevision = target.remoteRevision;
      return toast(modeChanged);
    }
    const op = alternate ? (same ? "queue" : "takeover") : action;
    const read = op === "assist" || r.readonly;
    if (read && !eligible("analysis").includes(target.agent)) return toast("這位現在沒辦法限制成只看。");
    const next = draft.handle?.nickname || aname(target.agent);
    if (op === "takeover" && !confirm(I18N.t("先停止目前的夥伴，再交給以下夥伴接手這一步？") +
        "\n" + next + " · " + I18N.t(read ? "只看" : "可以改檔案"))) return;
    const project = projectRequest, attachments = pending.slice();
    const mode = read ? "readonly" : target.mode;
    const revision = read ? (onHost() ? groupRevision : undefined) : target.remoteRevision;
    busy = true;
    renderComposer();
    try {
      await post(r, {action: op, agent: participantType(target.agent), instance: AG[target.agent]?.instance,
        mention: draft.handle?.nickname, expected_recipient: target.key, expected_approval: mode,
        expected_policy_revision: chatPolicy?.revision, expected_remote_revision: revision, ui_language: I18N.lang,
        text: draft.text, files: attachments.map(({name, path}) => ({name, path}))});
      if (project !== projectRequest) return;
      if (raw === input.value && pending.length === attachments.length && attachments.every((p,i) => pending[i] === p)) {
        input.value = "";
        clearPending();
        autosize();
        input.focus();
      }
    } catch (e) {
      if (project === projectRequest) toast(e.message, 5500);
    } finally {
      busy = false;
      if (cur) renderComposer();
    }
  }

  async function control(action, id) {
    const r = lead();
    if (!r) return;
    const project = projectRequest;
    try {
      await post(r, action === "now" ? {action: "steer", queued_id: id} : {action, id});
      if (action === "cancel_queue" && project === projectRequest) recover(r.live.queue);
    } catch (e) { if (project === projectRequest) toast(e.message); }
  }

  function recover(m) {
    if (!m) return;
    const agent = m.instance ? "hermes:" + m.instance : m.agent;
    const saved = {pid: cur.id, agent, recipient: m.recipient, raw: m.text, approval: null, assign: newAssign(),
      attachments: (m.files || []).map((f, i) => ({...f, id: m.id + "-" + i, pid: cur.id, status: "ok"}))};
    if (composerEmpty()) {
      restoreDraft(saved);
    } else {
      failedDrafts.push(saved);
      renderComposer();
      toast("輸入框清空後，可以還原沒送出的草稿");
    }
  }

  function wire() {
    $("#liveSend").onclick = () => submit();
    $("#liveAlt").onclick = () => submit(true);
    $("#taskBar").onclick = e => {
      const b = e.target.closest("[data-action]");
      if (b) control(b.dataset.action, b.dataset.id);
    };
    $("#liveActions").onkeydown = e => {
      if (e.key === "Enter" && e.repeat) e.preventDefault();
    };
  }
  return {wire, render, follow, submit, control, lead, setPaused, recover, labels, binding, canSend};
})();
