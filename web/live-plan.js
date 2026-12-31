"use strict";

// Plan changes never consume the composer. Bind every choice to the task, the
// displayed plan revision and the same recipient / permission snapshot as send().
const LivePlan = (() => {
  const box = document.getElementById("livePlanBox");
  const body = document.getElementById("livePlanBody"), foot = document.getElementById("livePlanFoot");
  let view = null, draftBackup = null, editing = null, saving = false;
  const person = a => `<b class="no-i18n">${esc(a.name || speaker(a))}</b>`;
  const number = i => `第 ${i + 1} 步`;
  const access = s => s.readonly ? "只看" : "可以改檔案";
  const waiting = "恢復後接著做";
  const changed = "工作已切換，請確認目前的夥伴再送出。";
  const stage = (live, i) => i < live.index ? "已完成" : i === live.index ? "目前步驟" : "尚未開始";
  const available = () => ORDER.filter(a => !AG[a].custom);
  function candidate(a) {
    const key = AG[a].nickname_key || a, info = recipientApproval(a, key);
    return {id: a, key, name: aname(a), mode: info?.mode, revision: info?.remote_revision,
      ready: stateOf(a) === "ok", analysis: eligible("analysis").includes(a)};
  }
  function target(c, steps) {
    const read = steps.every(s => s.readonly);
    return {agent: participantType(c.id), instance: AG[c.id]?.instance, expected_recipient: c.key,
      expected_approval: read ? "readonly" : c.mode, expected_policy_revision: chatPolicy?.revision,
      expected_remote_revision: read ? (onHost() ? groupRevision : undefined) : c.revision,
      readonly_revision: onHost() && !read && steps.some(s => s.readonly) ? groupRevision : undefined};
  }
  function unavailable(c, steps) {
    if (view.exhausted?.includes(c.key)) return "額度用完";
    if (!c.ready) return "尚未就緒";
    if (!c.analysis && steps.some(s => s.readonly)) return "不支援只看";
    if (steps.some(s => !s.readonly) && (!c.mode || ["legacy_hermes", "legacy_handoff", "ssh_unavailable"].includes(c.mode)))
      return "無法逐筆核准";
    return "";
  }

  // A backup is a one-request decision, never a preference inherited by a
  // different project, mode, access level or even another draft.
  function beforeSend(draft) {
    if (!cur || runs.length || Teams.current() || draft.mode || onHost() ||
        (!$("#input").value.trim() && !pending.length)) return null;
    const t = draftTarget(draft);
    const steps = draft.steps?.map(s => ({agent:s.agent, recipient:s.key, readonly:s.access === "read"}))
      || [{agent:t.agent, recipient:t.key, readonly:false}];
    return steps.every(s => ORDER.includes(s.agent) && !AG[s.agent].custom) ? {steps, index:0} : null;
  }
  function quotaLabel(button, fallback) {
    const label = fallback ? `<span>自動接手</span> · ${person(fallback)}` : `<span>${waiting}</span>`;
    const html = `<span>額度用完時</span> · ${label}${DOWN_SVG}`;
    if (button._label !== html) {
      button._label = html;
      button.innerHTML = html;
    }
  }
  function sync(r, draft) {
    const initial = r ? null : beforeSend(draft);
    const data = r?.live || initial;
    const choices = data && available().map(candidate);
    const binding = data && JSON.stringify([cur.id, r?.run_id, r?.switching, r?.live.revision,
      initial?.steps, chatPolicy?.revision, groupRevision, choices]);
    if (box.open && editing && editing.binding !== binding) {
      box.close();
      if (!saving) toast(changed);
    }
    if (draftBackup && draftBackup.binding !== binding) draftBackup = null;
    view = data && {...data, r, binding, choices, fallback:r ? data.fallback : draftBackup?.agent};
    const option = $("#quotaOption"), active = $("#draftQuota");
    const hide = !initial || choices.length < 2;
    if (option.hidden !== hide) closeComposerMenu();
    option.hidden = hide;
    active.hidden = hide || !draftBackup;
    if (!hide) {
      const name = draftBackup?.agent.name;
      if (option._name !== name) {
        option._name = name;
        const state = option.querySelector("small");
        state.classList.toggle("no-i18n", !!name);
        state.textContent = name || waiting;
      }
      if (draftBackup) quotaLabel(active, draftBackup.agent);
    }
    if (!r) return;
    $("#taskQuota").hidden = onHost() || view.blocked === "queue";
    if (!onHost()) quotaLabel($("#taskQuota"), view.fallback);
    const locked = r.switching && !view.blocked;
    $("#taskChange").disabled = $("#taskQuota").disabled = locked;
    const messages = [];
    if (view.resume_at) messages.push(`${view.reason.replace(/。$/, "")}，${soon(view.resume_at)} 會自己接著做`);
    else if (view.reason) messages.push(view.reason);
    if (view.notes?.length) {
      const n = view.notes.filter(note => note.pending).length;
      messages.push(n ? `已暫存 ${n} 則補充，接續時送出` : `已交給目前夥伴 ${view.notes.length} 則補充`);
    }
    const state = $("#taskState"), line = messages.join(" · ");
    state.hidden = !line;
    if (state._line !== line) {
      state._line = line;
      state.innerHTML = messages.map(m => `<span>${esc(m)}</span>`).join(" · ");
    }
    state.classList.toggle("blocked", !!view.blocked && !view.resume_at);
  }
  function summary() {
    const {steps, index, notes, r, blocked} = view;
    $("#livePlanTitle").textContent = "分工與補充需求";
    const locked = r.switching && !blocked;
    body.innerHTML = `<ol>${steps.map((step, i) => {
      const job = i === index ? "active" : i < index ? "done" : "";
      const action = i < index ? "" : `<button type="button" class="btn soft sm" data-change="${i}" ${locked ? "disabled" : ""}>${i === index ? "換人接手" : "改派"}</button>`;
      return `<li class="${job}" style="--c:${color(speakerId(step))}"><span class="plan-index">${i < index ? "✓" : i + 1}</span>
        <div><div class="plan-status">${person(step)} · <span>${stage(view,i)}</span> · <span>${access(step)}</span></div>
        <div class="no-i18n">${esc(step.text)}</div></div>${action}</li>`;
    }).join("")}</ol>`;
    if (notes.length) body.insertAdjacentHTML("beforeend", `<h3>補充需求</h3>` + notes.map(n =>
      `<div class="plan-note"><small><span>${n.pending ? "待送出" : "已交給目前夥伴"}</span> · <span>${n.scope === "step" ? "只限這一步" : "這步與後續"}</span></small>
        <div class="no-i18n">${esc([n.text, ...(n.files || []).map(f => f.name)].filter(Boolean).join("\n"))}</div></div>`).join(""));
    foot.innerHTML = `<button type="button" class="btn soft sm" data-quota ${onHost() ? "hidden" : ""} ${locked ? "disabled" : ""}>額度用完時</button>
      <button type="button" class="primary" data-insert ${locked || steps.length >= MAX_STEPS ? "disabled" : ""}>＋ 新增步驟</button>`;
  }
  function affected() {
    const {index, remaining, quota} = editing;
    return view.steps.filter((s, i) => quota ? i >= view.index :
      i === index || (i > index && remaining && s.recipient === view.steps[index].recipient));
  }
  function immediate() {
    return editing.quota && editing.key && view.blocked && view.exhausted.includes(view.r.recipient);
  }
  function drawPicker() {
    const {index, quota, remaining} = editing;
    const held = view.blocked === "queue";
    const current = index === view.index, step = view.steps[index], affectedSteps = affected();
    const more = view.steps.map((s,i) => i > index && s.recipient === step.recipient ? i + 1 : 0).filter(Boolean);
    const candidates = view.choices.filter(c => c.key !== step.recipient ||
      (quota && (c.key === view.fallback?.recipient || affectedSteps.some(s => s.recipient !== c.key))));
    const chosen = candidates.find(c => c.key === editing.key && !unavailable(c, affectedSteps));
    if (!chosen) editing.key = null;
    $("#livePlanTitle").textContent = held ? "改派排隊訊息" : quota ? "額度用完時" : current ? "換人接手" : "改派";
    const note = held ? "這則訊息會另開任務，沿用排隊時的權限。"
      : immediate() ? "立即交給備援，包含原夥伴尚未完成的步驟。只限這次任務。"
      : quota && !chosen ? "只限這次任務。時間到了，同一位夥伴會自己接著做。不知道幾點恢復的話，會停下來等你。"
      : quota ? "只限這次任務。本機確認額度用完後，備援會接手這位夥伴所有未完成的步驟，沿用各步權限。無法接手時會停下等你。"
      : !current ? "只調整後續分工，目前工作繼續。"
      : view.blocked ? "從這一步接續，保留進度與補充需求。" : "先停止原夥伴，再交接進度與補充需求。";
    const intro = held ? `<div class="plan-job"><div class="plan-status"><span>原收件人</span> · ${person(step)} · <span>${access(step)}</span></div>
        <div class="no-i18n">${esc([step.text, ...view.queue.files.map(f => f.name)].filter(Boolean).join("\n"))}</div></div>`
      : quota ? `<button type="button" class="plan-wait" data-pick="" aria-pressed="${!chosen}">${waiting}</button><h3>自動換人</h3>`
      : `<div class="plan-job"><div class="plan-status"><span>${number(index)}</span> · ${person(step)} · <span>${access(step)}</span></div><div class="no-i18n">${esc(step.text)}</div></div>`;
    const grid = candidates.map(c => {
      const problem = unavailable(c, affectedSteps);
      return `<button type="button" data-pick="${esc(c.key)}" aria-pressed="${c === chosen}" ${problem ? "disabled" : ""}>
        <span class="plan-face">${portrait(c.id)}</span>${person(c)}${awayOf(c.id)}${problem ? `<small>${problem}</small>` : ""}</button>`;
    }).join("");
    body.innerHTML = intro + (grid ? `<div class="plan-people">${grid}</div>` : "<p>沒有其他夥伴可以接手。</p>") +
      (!quota && more.length ? `<label class="plan-more"><input type="checkbox" ${remaining ? "checked" : ""}><span>連同這位夥伴的第 ${more.join("、")} 步一起換</span></label>` : "") +
      `<p>${note}</p>`;
    if (chosen) {
      const writes = affectedSteps.flatMap(s => s.readonly || (immediate() && s.recipient !== step.recipient) ? [] : [view.steps.indexOf(s)+1]);
      const warning = held ? access(step) : writes.length ? `第 ${writes.join("、")} 步可以改檔案` : "只看";
      body.insertAdjacentHTML("beforeend", `<div class="plan-rights">${person(chosen)} · <span>${warning}</span></div>`);
    }
    const confirm = held ? "改派並送出" : immediate() ? "立即接手" : quota ? "儲存" : current ? "確認接手" : "確認改派";
    foot.innerHTML = `<button type="button" class="btn bare" data-close>取消</button><button type="button" class="primary" data-apply ${!quota && !chosen ? "disabled" : ""}>${confirm}</button>`;
  }
  function open(action, index = view?.index) {
    if (!view || saving) return;
    const quota = action === "fallback";
    const key = view.blocked === "queue" ? view.suggested : quota ? view.fallback?.recipient : null;
    editing = {binding:view.binding, action, index, remaining:false, quota, key};
    if (action === "summary") summary();
    else drawPicker();
    if (!box.open) box.showModal();
    body.scrollTop = 0;
  }
  async function apply() {
    if (!editing || saving || view?.binding !== editing.binding) return;
    const {index, action, remaining, quota, key} = editing;
    const chosen = view.choices.find(c => c.key === key);
    const items = affected();
    if (chosen ? unavailable(chosen, items) : !quota) return;
    if (quota && !immediate() && (view.fallback?.recipient || null) === key) return box.close();
    const dest = chosen ? target(chosen, items) : {clear:true};
    if (!view.r) {
      draftBackup = chosen ? {binding:view.binding, agent:{name:chosen.name, recipient:key}, dest} : null;
      box.close();
      renderComposer();
      return;
    }
    saving = true;
    box.querySelectorAll("button, input").forEach(el => el.disabled = true);
    try {
      const command = view.blocked === "queue" ? {action:"send_queue", id:view.queue.id} :
        quota ? {action, take_over:!!immediate()} : {action, index, remaining};
      await LiveTask.post(view.r, {...command, ...dest});
      box.close();
    } catch (e) {
      if (box.open) drawPicker();
      toast(e.message, 5500);
    } finally {
      saving = false;
      box.querySelector("header button").disabled = false;
    }
  }
  function wire() {
    $("#taskLead").onclick = () => {
      const r = LiveTask.lead();
      if (r && awaitingApproval(r)) showApproval(r.run_id);
      else open("summary");
    };
    $("#taskSummary").onclick = () => open("summary");
    $("#taskChange").onclick = () => open("reassign");
    $("#taskQuota").onclick = $("#draftQuota").onclick = $("#quotaOption").onclick = () => open("fallback");
    box.onclose = () => { if (!box.open) editing = null; };
    box.onclick = e => {
      const b = e.target.closest("button");
      if (!b || saving) return;
      if (b.hasAttribute("data-close")) box.close();
      if (b.hasAttribute("data-apply")) apply();
      if (b.hasAttribute("data-quota")) open("fallback");
      if (b.hasAttribute("data-change")) open("reassign", +b.dataset.change);
      if (b.hasAttribute("data-insert")) { box.close(); LiveTask.add(true); }
      if (b.hasAttribute("data-pick")) {
        editing.key = b.dataset.pick;
        drawPicker();
        body.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
      }
    };
    box.onchange = e => {
      if (e.target.type !== "checkbox") return;
      editing.remaining = e.target.checked;
      drawPicker();
      body.querySelector("input").focus({preventScroll:true});
    };
  }
  return {wire, sync, backup: () => draftBackup?.dest};
})();
