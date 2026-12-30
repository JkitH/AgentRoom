"use strict";

// The visible stop button always targets the active request. Enter and the
// separate submit button address a specific run and a specific recipient.
const LiveTask = (() => {
  const labels = {steer: "立即插話", takeover: "接手這一步", assist: "加入協助", queue: "排到最後", resume: "接續這一步",
    reassign:"改派", auto_takeover:"額度用完，自動接手", auto_resume:"額度恢復了，自己接著做", insert:"新增步驟", stash:"暫存需求"};
  const lead = () => runs.find(r => r.live && !r.assisting) || (!runs.length && paused);
  let paused = null, previous = null, busy = false, adding = false;
  const setPaused = r => { paused = r || null; };
  // Its error box and the task bar offer the same way on.
  const waitsAt = m => !!m && !!paused && lead() === paused && paused.request_id === m.request_id && paused.live.blocked !== "queue";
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

  function add(enable) {
    adding = enable;
    $("#liveAccess").value = "read";
    $("#livePosition").value = "next";
    renderComposer();
    $("#input").focus();
  }

  function follow() {
    const r = lead();
    if (r?.request_id !== previous?.request_id) {
      adding = false;
      $("#liveScope").value = "all";
    }
    // Unaddressed instructions follow a handoff within the same step. Keep
    // the old task binding so canSend still asks for a review before sending.
    const followHandoff = r && previous && r.request_id === previous.request_id &&
      r.live.index === previous.live.index && r.recipient !== previous.recipient &&
      draftApproval?.key === previous.recipient && !draftApproval.name && !draftApproval.group;
    if (previous?.run_id !== r?.run_id && r && !adding && (followHandoff || (!$("#input").value && !pending.length))) {
      const key = r.instance ? "hermes:" + r.instance : r.agent;
      if (ORDER.includes(key)) {
        selected = key;
        paired = false;
        if (followHandoff) Object.assign(draftApproval, draftTarget({}));
      }
    }
    previous = r;
  }

  function intent(r, draft) {
    const target = draftTarget(draft);
    const same = r.recipient === target.key;
    const helper = r.live.helpers.some(h => h.recipient === target.key);
    const action = adding ? "insert" : same && (paused === r || r.stopping) ? "stash" :
      paused === r ? "resume" : same ? "steer" : "assist";
    const invalid = draft.steps || draft.mode || draft.unknown?.length || !ORDER.includes(target.agent) || AG[target.agent]?.custom;
    return {target, same, helper, action, invalid};
  }

  function closeMenu() {
    $("#taskMenu").hidden = true;
    $("#taskMore").setAttribute("aria-expanded", "false");
  }

  function render(draft) {
    const r = lead(), stop = $("#sendBtn"), bar = $("#taskBar"), actions = $("#liveActions");
    LivePlan.sync(r, draft);
    bar.hidden = actions.hidden = !r;
    stop.hidden = !!r && r === paused;
    if (!r) {
      closeMenu();
      if (stop.parentNode === $("#taskStop")) {
        stop.removeAttribute("aria-label");
        actions.before(stop);
      }
      return;
    }
    const {target, same, helper, action, invalid} = intent(r, draft);
    const resting = r === paused, queue = r.live.queue, switching = !resting && r.switching;
    const held = r.live.blocked === "queue";
    const alt = $("#liveAlt"), go = $("#liveSend");
    if (stop.parentNode !== $("#taskStop")) $("#taskStop").append(stop);
    stop.disabled = resting || r.stopping;
    if (!resting) {
      stop.setAttribute("aria-label", stop.title);
      stop.textContent = "停止";
    }
    $("#taskResume").hidden = !resting;
    $("#taskResume").textContent = held ? "重試原夥伴" : "繼續";
    $("#taskDismiss").hidden = !resting || held;
    $("#taskWait").hidden = !resting || !r.live.resume_at;
    // Keep recovery actions on the bar when the task needs a decision.
    const change = $("#taskChange"), more = $("#taskMore");
    if (resting && change.parentNode !== more.parentNode) more.before(change);
    if (!resting && change.parentNode !== $("#taskMenu")) $("#taskSummary").after(change);
    change.textContent = held ? "改派排隊訊息" : "換人接手";
    more.hidden = held;
    if (held || more.dataset.run !== binding()) closeMenu();
    more.dataset.run = binding();
    $("#taskLead").hidden = held;
    const asks = !resting && !switching && awaitingApproval(r);
    $("#taskLead").title = asks ? "看要決定的事" : "查看分工與補充需求";
    $("#taskLead").setAttribute("aria-haspopup", asks ? "false" : "dialog");
    $("#taskLead").innerHTML = name(r) + " · <span>" + (resting ? "已暫停" : switching ? "正在更新任務…" :
      asks ? "在等你決定" : "正在忙") + "</span>" +
      " · <span>" + (r.live.index + 1) + "/" + r.live.steps.length + (asks ? "" : DOWN_SVG) + "</span>";
    $("#taskHelpers").innerHTML = r.live.helpers.map(h =>
      '<div class="task-row"><span>' + name(h) + " · <span>唯讀協助中</span></span>" +
      row("leave", "結束協助", h.id) + "</div>").join("");
    $("#taskQueue").hidden = !queue;
    const canMove = queue && !switching && queue.recipient === r.recipient && queue.readonly === r.readonly;
    $("#taskQueue").innerHTML = !queue ? "" : "<div><span>" + (held ? "原收件人" : "分工結束後送給") + "</span> " + name(queue) +
      '<span class="queued-text no-i18n">' + esc(queue.text || queue.files.map(f => f.name).join(", ")) +
      "</span></div>" + (held || !canMove ? "" : resting ? row("stash_queue", "暫存需求", queue.id) :
        row("now", "現在插話", queue.id)) + row("cancel_queue", held ? "還原草稿" : "取消排隊", queue.id);
    if (held) {
      actions.hidden = true;
      $("#input").placeholder = "請先確認排隊訊息的收件人…";
      return;
    }
    const selectedName = '<b class="no-i18n">' + esc(draft.handle?.nickname || aname(target.agent)) + "</b>";
    const tooMany = r.live.steps.length >= MAX_STEPS;
    const cannotRead = adding && $("#liveAccess").value === "read" && !eligible("analysis").includes(target.agent);
    const restarting = action === "steer" && (r.agent !== "codex" || r.readonly || onHost() || awaitingApproval(r));
    const hint = invalid ? "請一次選一位內建夥伴。" : adding && tooMany ? `一次最多分派 ${MAX_STEPS} 段。` :
      cannotRead ? "這位現在沒辦法限制成只看。" : adding ? "新增步驟" : action === "stash" ? "接續時交給負責人" :
      resting ? "接續目前步驟，保留後續分工" : restarting ? "先暫停，再依補充接續" :
      same ? "補充需求" : "只看不改，原本的夥伴繼續做";
    $("#liveHint").innerHTML = hint === "新增步驟" ? selectedName :
      (invalid || action === "stash" ? "" : selectedName + " · ") + "<span>" + hint + "</span>";
    $("#input").placeholder = adding ? "輸入新步驟，點夥伴選負責人…" : action === "stash" ? "接續時要一起處理的需求…" :
      resting ? "輸入新指示，接續這一步…" : same ? "隨時補充或調整方向…" : "想請它怎麼協助？";
    actions.hidden = same && !adding && !draft.text?.trim() && !pending.length && !invalid;
    $("#cancelAdd").hidden = !adding;
    $("#liveAdd").hidden = adding;
    $("#liveAdd").disabled = switching || tooMany;
    $("#liveScope").hidden = adding || !same;
    $("#livePosition").hidden = $("#liveAccess").hidden = !adding;
    go.textContent = busy ? "傳送中…" : adding ? "加入分工" : restarting ? "補充並接續" :
      helper && action === "assist" ? "傳給協助者" : labels[action];
    go.disabled = busy || (switching && action !== "stash") || !!invalid || cannotRead || (adding && tooMany)
      || (!draft.text?.trim() && !pending.length);
    const enqueue = $("#taskQueueDraft");
    enqueue.hidden = adding || resting || !same || !!queue;
    enqueue.disabled = go.disabled || switching;
    enqueue.title = !draft.text?.trim() && !pending.length ? "請先輸入要排隊的訊息" : "";
    alt.textContent = resting ? "送出並接續" : labels.takeover;
    alt.hidden = adding || switching || !!invalid || (resting ? !same : same);
    alt.disabled = go.disabled;
  }

  async function post(r, body) {
    const pid = cur.id;
    return api("/projects/" + pid + "/live", {method: "POST", body: {
      run_id: r.run_id, request_id: r.request_id, revision: r.live.revision, ui_language:I18N.lang,
      expected_policy_revision:chatPolicy?.revision, ...body
    }});
  }

  async function submit(alternate = false) {
    const r = lead();
    if (!r || busy) return;
    if (r.live.blocked === "queue") return toast(r.live.reason);
    const input = $("#input"), raw = input.value, draft = addressedDraft(raw.trim());
    const {target, same, action, invalid} = intent(r, draft);
    if (r !== paused && r.switching && (action !== "stash" || alternate)) return;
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
    const op = alternate ? (r === paused ? "resume" : same ? "queue" : "takeover") : action;
    const read = adding ? $("#liveAccess").value === "read" : op === "assist" || r.readonly;
    if (op !== "stash" && read && !eligible("analysis").includes(target.agent)) return toast("這位現在沒辦法限制成只看。");
    const next = draft.handle?.nickname || aname(target.agent);
    if ((op === "takeover" || (op === "resume" && !same)) && !confirm(I18N.t(r === paused ?
        "交給以下夥伴接續這一步？" : "先停止目前的夥伴，再交給以下夥伴接手這一步？") +
        "\n" + next + " · " + I18N.t(read ? "只看" : "可以改檔案"))) return;
    const project = projectRequest, attachments = pending.slice();
    const mode = read ? "readonly" : target.mode;
    const revision = read ? (onHost() ? groupRevision : undefined) : target.remoteRevision;
    busy = true;
    toLatest();
    renderComposer();
    try {
      await post(r, {action: op, ...(op !== "stash" && {agent: participantType(target.agent), instance: AG[target.agent]?.instance,
        mention: draft.handle?.nickname, expected_recipient: target.key, expected_approval: mode, expected_remote_revision: revision}),
        ...(adding && {position:$("#livePosition").value, readonly:read}),
        scope:same && !adding ? $("#liveScope").value : "all",
        text: draft.text, files: attachments.map(({name, path}) => ({name, path}))});
      if (project !== projectRequest) return;
      if (raw === input.value && pending.length === attachments.length && attachments.every((p,i) => pending[i] === p)) {
        adding = false;
        $("#liveScope").value = "all";
        input.value = "";
        clearPending();
        if (op === "insert") previous = null;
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
      if (action === "dismiss" && !confirm("結束目前分工並保留草稿？")) return;
      if (action === "retry") {
        const step = r.live.steps[r.live.index], info = recipientApproval(speakerId(step), step.recipient);
        const command = r.live.blocked === "queue" ? {action:"send_queue", id:r.live.queue.id} : {action:"resume"};
        await post(r, {...command, agent:step.agent,
          instance:step.instance, mention:step.mention, expected_recipient:step.recipient,
          expected_approval:step.readonly ? "readonly" : info?.mode,
          expected_remote_revision:step.readonly ? (onHost() ? groupRevision : undefined) : info?.remote_revision});
      } else if (action === "stash_queue") {
        await post(r, {action:"stash", queued_id:id});
      } else await post(r, action === "now" ? {action: "steer", queued_id: id} : {action, id});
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
    LivePlan.wire();
    const menu = $("#taskMenu"), more = $("#taskMore");
    more.onclick = () => {
      if (!menu.hidden) return closeMenu();
      menu.hidden = false;
      more.setAttribute("aria-expanded", "true");
      floatBy(menu, more, true);
      $("#taskSummary").focus({preventScroll:true});
    };
    menu.addEventListener("click", e => {
      if (e.target.closest("button")) { closeMenu(); more.focus({preventScroll:true}); }
    }, true);
    menu.onkeydown = e => {
      if (e.key === "Escape") { e.preventDefault(); closeMenu(); more.focus(); }
    };
    const closeOutside = e => {
      if (!menu.hidden && !e.target.closest("#taskMore, #taskMenu")) closeMenu();
    };
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("focusin", closeOutside);
    window.addEventListener("resize", closeMenu);
    $("#taskQueueDraft").onclick = () => submit(true);
    $("#liveAdd").onclick = () => add(true);
    $("#cancelAdd").onclick = () => add(false);
    $("#liveAccess").onchange = renderComposer;
    $("#taskResume").onclick = () => control("retry");
    $("#taskDismiss").onclick = () => control("dismiss");
    $("#taskWait").onclick = () => control("wait");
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
  return {wire, render, follow, submit, control, lead, setPaused, recover, waitsAt, labels, binding, canSend, post, add};
})();
