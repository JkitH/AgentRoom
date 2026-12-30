"use strict";

const Teams = (() => {
  const box = document.querySelector("#teamBox");
  const body = box.querySelector("section"), foot = box.querySelector("footer");
  const statuses = {active:"進行中", paused:"已暫停", decision:"等你決定", done:"已完成", error:"未完成", stopped:"已停止"};
  const kinds = {goal:"目標", meeting:"召開會議", propose:"提案", round:"協商", vote:"表決", plan:"直接指派",
    decision:"決議", decision_needed:"等你決定", work:"工作回報", answer:"答覆", return:"補充", note:"插話",
    question:"詢問", suggest:"建議", stopped:"停止", limit:"討論上限", blocked:"未授權", revoke:"撤銷指揮權",
    pause:"暫停", resume:"繼續", done:"完成", error:"未完成", retry:"重新回覆", conflict:"改檔衝突", ask:"要不要先問你"};
  const crown = '<svg class="tcrown" viewBox="0 0 24 18" aria-label="PM"><path d="M3 13 1 3l6 4 5-6 5 6 6-4-2 10zM4 16h16"/></svg>';
  let tasks = [], defaults = {}, draft = null, parked = null, view = "", selectedMeeting = 0, sending = false;
  const current = () => tasks.at(-1)?.ended ? null : tasks.at(-1);
  const choices = () => ORDER.filter(k => eligible("analysis").includes(k) && !AG[k]?.custom);
  const name = (t,k) => esc(t.members[k]?.name || ({room:"AgentRoom", user:"你", pm:"PM"})[k] || k);
  const time = ts => new Date(ts).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"});
  const face = (k, pm=false, pose="ok") => `<span class="tface">${portrait(k,pose)}${pm ? crown : ""}</span>`;
  const check = bool => bool ? " checked" : "";
  const select = (key,label,values,chosen) => `<label>${label}<select name="${key}">${Object.entries(values).map(([v,n]) =>
    `<option value="${esc(v)}"${chosen === v ? " selected" : ""}>${esc(n)}</option>`).join("")}</select></label>`;
  const field = key => body.querySelector(`[name="${key}"]`);
  const button = (action,label,primary=false,attrs="") => `<button type="button" class="${primary ? "primary" : "btn"}" data-action="${action}" ${attrs}>${label}</button>`;

  function set(data, reset=false, restored=null) {
    if (reset) { box.close(); view = ""; draft = null; parked = restored; }
    tasks = data?.tasks || [];
    // Taking a PM's authority back also ends it for the next message.
    if (draft?.from && tasks.find(t=>t.id===draft.from)?.events.some(e=>e.kind==="revoke")) draft = null;
    defaults = data?.defaults || {};
    if (box.open && view !== "edit") {
      const oldScroll = body.scrollTop, focus = document.activeElement?.name;
      const typed = ["note","actor","job"].map(k=>[k,field(k)?.value]);
      const opened = [...body.querySelectorAll("details[open]")].map(d => d.dataset.event);
      show(view, selectedMeeting);
      body.querySelectorAll("details").forEach(d => { if (opened.includes(d.dataset.event)) d.open = true; });
      for (const [k,v] of typed) if (v && field(k)) field(k).value = v;
      if (["note","actor","job"].includes(focus)) field(focus)?.focus({preventScroll:true});
      body.scrollTop = oldScroll;
    }
  }

  function display(title, html, controls="", back=false) {
    box.querySelector("h2").textContent = I18N.t(title);
    box.querySelector("[data-back]").hidden = !back;
    body.innerHTML = html;
    foot.innerHTML = `<span role="alert"></span>` + controls;
    foot.hidden = !controls;
    if (!box.open) box.showModal();
    body.scrollTop = 0;
  }

  function namedJobs(parsed, keys) {
    const jobs = new Map();
    for (const s of parsed.steps || []) {
      const k = draftAgent(s.name);
      if (keys.includes(k)) jobs.set(k, [jobs.get(k),s.text].filter(Boolean).join("\n"));
    }
    return jobs;
  }

  function edit() {
    if (current()) return show(current().id);
    view = "edit";
    const raw = $("#input").value.trim(), parsed = Assign.parse(raw, handleNames());
    // A detour to another mode must not submit a previous team without confirmation.
    const savedTeam = draft || (parked?.raw === raw || paired === "team" ? parked : null);
    const keys = choices(), previous = savedTeam || defaults;
    const changed = savedTeam?.raw && savedTeam.raw !== raw;
    const named = namedJobs(parsed, keys);
    const previousJobs = changed ? namedJobs(Assign.parse(savedTeam.raw, handleNames()), keys) : null;
    const unresolved = [...parsed.unknown, ...parsed.known.filter(x=>!keys.includes(draftAgent(x.name)))];
    const group = parsed.known.map(x => draftAgent(x.name)).filter(k=>keys.includes(k));
    const defaultIds = group.length > 1 ? group : initialParticipants("analysis");
    const ordered = [...new Set([...named.keys(), ...Object.keys(previous.members||{}).filter(k=>keys.includes(k)), ...keys])];
    const people = [], managers = [], jobs = [], roles = [];
    for (const k of ordered) {
      const m = previous.members?.[k], key = AG[k].nickname_key || k;
      const saved = m?.key === key ? m : null;
      const selected = !!saved || (!previous.members && defaultIds.includes(k)) || named.has(k);
      // Only refresh work that came straight from an @mention. Keep manual edits for review.
      const manual = saved?.job && saved.job !== previousJobs?.get(k);
      const keepJob = savedTeam && saved && (savedTeam.raw === raw || manual || !named.has(k));
      const job = keepJob ? saved.job : named.get(k) || "";
      // Consent given without a text holds for the next one, except for whoever gets a new job in it.
      const write = !!(draft && saved?.write && (draft.raw === raw || (!draft.raw && !named.has(k))));
      const canWrite = recipientApproval(k,key)?.interactive;
      const tag = `data-id="${esc(k)}" style="--c:${color(k)}"`;
      const member = `<b class="no-i18n">${esc(aname(k))}</b>${awayOf(k)}`;
      people.push(`<label class="tm-person" ${tag} data-key="${esc(key)}">
        <input type="checkbox" name="joined"${check(selected)}>${face(k)}${member}</label>`);
      managers.push(`<label ${tag}><input type="checkbox" name="pm"${check(saved?.pm)}>${member}</label>`);
      jobs.push(`<div class="tmember" ${tag}>${member}
        <textarea rows="1" name="job" maxlength="2000" placeholder="指定工作（選填）" aria-label="${esc(aname(k))} 的工作">${esc(job)}</textarea>
        <span class="tintro">不參與實作</span>
        <label><input name="write" type="checkbox" aria-label="${esc(aname(k))} 可以改檔案"${check(write)}${canWrite ? "" : " data-unavailable"}>可改原檔</label></div>`);
      roles.push(`<div class="tm-detail" ${tag}>
        <label><input name="work" type="checkbox"${check(saved?.work ?? true)}>${member} <span>參與實作</span></label>
        <div class="tm-manager">
          <input name="area" maxlength="120" value="${esc(saved?.area||"")}" placeholder="負責領域（分領域時必填）" aria-label="${esc(aname(k))} 負責領域">
          <div class="tm-scope">可指派 ${keys.filter(a=>a!==k).map(a =>
            `<label><input type="checkbox" value="${esc(a)}" name="scope"${check(saved ? saved.scope.includes(a) : true)}>${esc(aname(a))}</label>`).join("")}</div>
        </div></div>`);
    }
    display("團隊設定", `<div class="tsetup">
      <h3>誰要參加？</h3>
      ${unresolved.length ? `<label class="tunresolved"><input name="ignore" type="checkbox" required>
        <span>以下點名找不到可用成員，當成一般文字</span>
        <b class="no-i18n">${unresolved.map(x=>esc(raw.slice(x.at,x.end)||"@"+(x.word||""))).join("、")}</b></label>` : ""}
      <div class="tpeople">${people.join("")}</div>
      <h3>誰來分工？</h3>
      <div class="tmanagers">${button("manual","我自己")}${managers.join("")}</div>
      <p class="tintro tm-hint"></p>
      <h3>誰可以改檔案？</h3>
      <p class="tintro tm-write"></p>
      ${changed ? `<div class="tm-recheck"><span>目標已變更，請核對分工及改檔權限。</span>${button("clear-jobs","清空工作")}</div>` : ""}
      ${jobs.join("")}
      <details class="tadvanced"><summary><span>進階設定</span><small></small></summary>
      ${roles.join("")}
      <div class="tfields">
        ${select("structure","管理方式",{peers:"平級 PM", areas:"分領域 PM",lead:"主 PM"},previous.structure)}
        ${select("term","指揮期限",{task:"當次任務", chat:"本次對話",project:"本專案"},previous.term||"chat")}
        ${select("review","執行前確認",{first:"首次計畫", always:"每次決議",auto:"共識後執行"},previous.review)}
        ${select("rule","決策方式",{consensus:"共識，否則問我",majority:"過半數，平票問我",lead:"僵局交主 PM",owner:"由我裁決"},previous.rule)}
        ${select("lead","主 PM",{"":"請選擇",...Object.fromEntries(keys.map(k=>[k,aname(k)]))},previous.lead)}
      </div>
      <button type="button" class="tlimits-toggle" aria-expanded="false" aria-controls="teamLimits">
        <span>討論限制</span><small hidden>已自訂</small>${DOWN_SVG}
      </button>
      <div id="teamLimits">
        <div class="tfields">
        ${select("depth","討論方式",{free:"達成目標即停止",rounds:"限制討論輪數",independent:"只提案與表決"},previous.depth)}
        <label>最多協商輪數<input type="number" name="rounds" required min="1" max="8" value="${previous.rounds||3}"></label>
        <label>討論預算（估算 token）<input type="number" name="budget" required min="1000" max="200000" value="${previous.budget||24000}"></label>
        </div>
        <p class="tintro">預算依每輪送出的文字與回覆估計，不含工具與模型內部用量。達上限後暫停下一輪。</p>
      </div></details></div>`,
      (defaults.members ? button("forget","清除授權") : "")+button("save","確認團隊",true));
    refreshForm();
  }

  // The three sections share a member ID, including when nicknames or row order change.
  function memberFields(row) {
    const selector = `[data-id="${CSS.escape(row.dataset.id)}"]`;
    return key => body.querySelector(`${selector} [name="${key}"]`);
  }

  // A solo PM or a manual team can still exchange questions and hit the budget.
  // Keep these controls available without expanding them for every team.
  function showLimits(multi) {
    const toggle = body.querySelector(".tlimits-toggle");
    toggle.hidden = multi;
    body.querySelector("#teamLimits").hidden = !multi && toggle.getAttribute("aria-expanded") !== "true";
    const independent = field("depth").value === "independent";
    field("rounds").parentElement.hidden = independent;
    toggle.querySelector("small").hidden = field("depth").value === "free" &&
      field("rounds").value === "3" && field("budget").value === "24000";
  }

  function refreshForm() {
    foot.querySelector("[role=alert]").textContent = "";
    const rows = [...body.querySelectorAll(".tm-person")];
    const managers = [];
    for (const row of rows) {
      const f = memberFields(row), joined = f("joined").checked;
      f("pm").parentElement.hidden = f("work").closest(".tm-detail").hidden = !joined;
      f("job").closest(".tmember").hidden = !joined;
      if (!joined) f("pm").checked = false;
      f("write").disabled = !joined || !f("work").checked || f("write").hasAttribute("data-unavailable");
      if (f("write").disabled) f("write").checked = false;
      f("job").hidden = !f("work").checked;
      f("job").nextElementSibling.hidden = !f("job").hidden;
      f("area").closest(".tm-manager").hidden = !f("pm").checked;
      if (f("pm").checked) managers.push(row.dataset.id);
    }
    const multi = managers.length > 1;
    body.querySelector("[data-action=manual]").setAttribute("aria-pressed", !managers.length);
    body.querySelector(".tm-hint").textContent = I18N.t(managers.length
      ? "可選多位 PM。改檔權限需另外勾選。" : "沒指定工作時，每位實作成員會各自回答。");
    body.querySelector(".tm-write").textContent = I18N.t(field("term").value === "task"
      ? "預設只看。勾選後，這次任務可以直接修改原檔。" : "預設只看。勾選後可以直接修改原檔，接著說也一樣。");
    for (const f of body.querySelectorAll("[name=scope]")) {
      const other = rows.find(row => row.dataset.id === f.value);
      f.parentElement.hidden = managers.includes(f.value) || !other.querySelector("[name=joined]").checked;
    }
    for (const el of body.querySelectorAll("[name=area]")) el.hidden = !multi || field("structure").value !== "areas";
    field("term").parentElement.firstChild.textContent = managers.length ? "指揮期限" : "沿用成員設定";
    field("review").parentElement.hidden = !managers.length;
    showLimits(multi);
    field("structure").parentElement.hidden = !multi;
    field("rule").parentElement.hidden = !managers.length;
    for (const option of field("rule").options) {
      option.disabled = option.hidden = !multi && !["consensus","owner"].includes(option.value);
    }
    if (multi) field("rule").value = field("rule").dataset.multi || field("rule").value;
    else if (field("rule").selectedOptions[0]?.hidden) {
      field("rule").dataset.multi = field("rule").value;
      field("rule").value = "consensus";
    }
    const leadMode = field("structure").value === "lead";
    field("lead").parentElement.hidden = !multi || (!leadMode && field("rule").value !== "lead");
    for (const option of field("lead").options) option.disabled = !!option.value && !managers.includes(option.value);
    if (!managers.includes(field("lead").value)) field("lead").value = "";
    body.querySelector(".tadvanced summary small").textContent = (managers.length ? ["term","review"] : ["term"])
      .map(k=>I18N.t(field(k).selectedOptions[0].textContent)).join(" · ");
  }

  const binding = (id, key) => {
    const info = recipientApproval(id,key);
    return {approval:info?.mode, revision:onHost()?groupRevision:undefined, write_revision:info?.remote_revision};
  };

  function save() {
    if (field("ignore") && !field("ignore").reportValidity()) return;
    const config = {members:{}, raw:$("#input").value.trim()};
    for (const k of ["structure","term","review","rule","lead","depth","rounds","budget"]) {
      const el = field(k);
      if (k === "rounds" && el.parentElement.hidden && !el.validity.valid) {
        config.rounds = Number(el.defaultValue);
        continue;
      }
      if (!el.checkValidity()) {
        body.querySelector(".tadvanced").open = true;
        if (el.closest("#teamLimits")?.hidden) {
          body.querySelector(".tlimits-toggle").setAttribute("aria-expanded", "true");
          showLimits(false);
        }
        el.reportValidity();
        return;
      }
      config[k] = el.type==="number" ? Number(el.value) : el.value;
    }
    if (field("structure").parentElement.hidden) config.structure = "peers";
    const rows = [...body.querySelectorAll(".tm-person")].filter(row=>row.querySelector("[name=joined]").checked);
    if (rows.length<2 || rows.length>8) throw Error("請選擇 2 至 8 位成員。");
    for (const row of rows) {
      const f = memberFields(row), id = row.dataset.id, key = row.dataset.key;
      const pm = f("pm").checked, work = f("work").checked;
      if (pm && config.structure==="areas" && !f("area").value.trim()) {
        body.querySelector(".tadvanced").open = true;
        f("area").focus();
        throw Error("請填寫每位 PM 負責的領域。");
      }
      const scopes = f("work").closest(".tm-detail").querySelectorAll("[name=scope]:checked");
      config.members[id] = {id, key, pm, work, write:f("write").checked,
        area:pm && config.structure === "areas" ? f("area").value.trim() : "",
        job:work ? f("job").value.trim() : "", ...binding(id,key), scope:[...scopes].filter(el=>!el.parentElement.hidden).map(el=>el.value)};
    }
    if (!field("lead").parentElement.hidden && !config.lead) {
      body.querySelector(".tadvanced").open = true;
      field("lead").focus();
      throw Error("請指定主 PM。");
    }
    if (!Object.values(config.members).some(m=>m.work)) {
      body.querySelector(".tadvanced").open = true;
      memberFields(rows[0])("work").focus();
      throw Error("請選擇參與實作的成員。");
    }
    parked = null;
    draft = config;
    participants = Object.keys(config.members);
    draftApproval = null;
    box.close();
    renderComposer();
    $("#input").focus();
  }

  function lineup(t) {
    const live = Object.values(t.active).map(i=>i.actor);
    return `<div class="tlineup">${Object.entries(t.members).map(([k,m]) =>
      `<span class="tperson${live.includes(k) ? " speaking" : ""}" style="--c:${color(k)}">
        ${face(k,m.pm,live.includes(k)?"busy":t.status==="done"?"happy":"ok")}
        <span class="no-i18n">${name(t,k)}</span></span>`).join("")}</div>`;
  }

  function summary(t, index=false) {
    const last = t.events.findLast(e=>e.kind!=="ask"), status = statuses[t.status];
    const resolution = t.events.findLast(e=>e.kind==="decision" || e.kind==="plan");
    const caption = t.status==="done" && resolution ? resolution.text : last.text;
    return `<button class="tcard" data-journal="${t.id}">
      <span class="tcaption"><b>會議日誌</b><span>${t.meetings ? t.meetings+" 場" : "直接指派"} · ${time(t.created)}</span>
        <strong data-status="${t.status}">${status}</strong></span>
      ${lineup(t)}
      <span class="tcaption"><span class="tclip no-i18n">${esc(index ? t.goal :
        t.status==="active" ? Object.values(t.active).map(i=>name(t,i.actor)+" · "+kinds[i.kind]).join("  ") || status : caption)}</span>
        <b>查看紀錄 ›</b></span></button>`;
  }

  function jobs(t, list) {
    return `<ol class="tjobs">${list.map(j=>`<li><b class="no-i18n">${name(t,j.actor)}</b>
      <span class="no-i18n">${esc(j.text)}${j.after?.length ?
        `<small>${I18N.t("等待完成")} · ${j.after.map(k=>name(t,k)).join("、")}</small>` : ""}</span>
      <small>${t.members[j.actor]?.write && j.kind==="work"?"可以改檔案":"只看"}</small></li>`).join("")}</ol>`;
  }

  function event(t,e) {
    const from = e.actor, member = t.members[from];
    const icon = member ? face(from,member.pm) : `<i>${from==="user"?"你":"✓"}</i>`;
    return `<li class="tentry" data-kind="${e.kind}" style="--c:${color(from)}">${icon}
      <div><div class="tcaption"><b class="no-i18n">${name(t,from)}${e.to?" → "+name(t,e.to):""}</b>
        <span>${kinds[e.kind]||""}</span>${e.choice!=null ? `<strong>${e.choice ? "方案 "+e.choice : "未同意"}</strong>`:""}<time>${time(e.ts)}</time></div>
        ${e.topic ? `<h4>${esc(e.text)}</h4>` : ""}
        ${e.topic === t.goal ? "" : `<p class="${member || e.topic || e.kind==="note"?"no-i18n":""}">${esc(e.topic||e.text)}</p>`}
        ${e.jobs?.length ? jobs(t,e.jobs) : ""}
        ${e.changed?.length ? `<p><b>檔案變更</b> · <span class="no-i18n">${esc(e.changed.join("、"))}</span></p>` : ""}
        ${e.unchecked?.length ? `<p class="no-i18n">${esc(e.unchecked.join("、"))}</p>` : ""}
        ${(e.conflicts||[]).map(c=>`<p><b>改檔衝突</b> · <span class="no-i18n">${esc(c.path)}</span><br>
          ${c.backup ? `<span>交接前副本</span> · <code class="no-i18n">${esc(c.backup)}</code>` : "<span>沒有可用副本</span>"}</p>`).join("")}
        ${e.choices ? `<details data-event="plans-${e.meeting}-${e.ts}"><summary>查看本輪方案</summary>
          ${e.choices.map((list,i)=>`<h4>方案 ${i+1}</h4>${jobs(t,list)}`).join("")}</details>` : ""}
      </div></li>`;
  }

  function show(id="index", meeting=0) {
    const t = tasks.find(x=>x.id===id);
    view = t ? t.id : "index";
    selectedMeeting = meeting;
    if (!t) {
      display("會議日誌", tasks.slice().reverse().map(t=>summary(t,true)).join("") || "<p>這個聊天室還沒有會議。</p>");
      return;
    }
    const active = t === current();
    const events = t.events.filter(e=>!meeting || e.meeting===meeting);
    const meetings = t.events.filter(e=>e.kind==="meeting");
    const filter = meetings.length>1 ? `<nav class="tfilter">${["全部",...meetings.map(e=>e.text)].map((n,i)=>
      `<button data-filter="${i}" aria-pressed="${i===meeting}">${i?i+" · ":""}${esc(n)}</button>`).join("")}</nav>`:"";
    const deciding = active && t.status === "decision";
    const work = [...Object.values(t.active),...t.pending,...(t.after||[])].filter(i=>i.kind==="work");
    const count = k=>events.filter(e=>e.kind===k).length;
    const overview = `<div class="tstats">${[["協商","round"],["決議",count("plan")?"plan":"decision"],
        ["工作回報","work"],["建議","suggest"]].map(([label,k])=>
        `<button type="button" data-jump="${k}"${count(k)?"":" disabled"}><b>${count(k)}</b>${label}</button>`).join("")}</div>`;
    let html = `<div class="tcaption"><strong data-status="${t.status}">${statuses[t.status]}</strong>
      <span>${new Date(t.created).toLocaleDateString()} · ${time(t.created)}${t.ended?" – "+time(t.ended):""}</span>
      <small>約 ${t.used.toLocaleString()} / ${t.options.budget.toLocaleString()} tokens</small></div>
      <h3 class="no-i18n">${esc(t.goal)}</h3>${lineup(t)}
      ${work.length ? `<h4>工作清單</h4>${jobs(t,work)}` : ""}`;
    if (deciding) {
      html += `<section class="tdecision"><h3>等你決定</h3><p>${esc(t.events.findLast(e=>e.kind==="decision_needed")?.text||"")}</p>
        ${t.choices.map((list,i)=>`<div><h4>方案 ${i+1}</h4>${jobs(t,list)}${button("choose","採用方案 "+(i+1),t.selected===i+1,`data-choice="${i+1}"`)}</div>`).join("")}
        ${t.failed ? `${jobs(t,t.failed)}<div class="tcaption">${button("retry","再試一次",true)}${button("skip","略過")}</div>`
          : t.conflict ? button("keep","已核對，保留目前版本並繼續") : t.meetings>1 ? button("skip","維持原計畫"):""}
        <details data-event="custom"><summary>改由我指派</summary>${select("actor","指派給",
          Object.fromEntries(Object.entries(t.members).filter(([,m])=>m.work).map(([k,m])=>[k,m.name])))}
          <textarea name="job" maxlength="2000" placeholder="保留原本指定的工作，再加上這一項">${esc(t.failed?.find(i=>i.kind==="work")?.text||"")}</textarea>${button("assign","確認指派")}</details></section>`;
    }
    html += filter + overview + `<ol class="ttimeline">${events.filter(e=>e.kind!=="goal").map(e=>event(t,e)).join("")}</ol>`;
    if (active) {
      html += `<section class="tintervene"><textarea name="note" maxlength="2000" placeholder="插話或提出議題"></textarea>
        ${button("note","加入討論")}${t.phase==="work" && Object.values(t.members).some(m=>m.pm) ? button("meet","召開會議"):""}
        <details data-event="access"><summary>管理指揮權</summary>${Object.entries(t.members).filter(([,m])=>m.pm).map(([k])=>
          button("revoke","撤銷 "+name(t,k)+" 的指揮權",false,`data-actor="${esc(k)}"`)).join("") || "本次沒有 PM"}</details></section>`;
    }
    const paused = t.status==="paused";
    const more = paused && overBudget(t);
    display("會議日誌",html,active ? button("stop","停止任務") + (deciding ? "" :
      button(paused?"resume":"pause", more?"增加預算並繼續":paused?"繼續":"暫停",false,more?'data-more="1"':"")) : "",true);
  }

  const overBudget = t => t.events.findLast(e=>!["note","suggest","ask"].includes(e.kind))?.kind==="limit";

  function update() {
    const t = current(), bar = $("#teamBar");
    $("#journalBtn").hidden = !tasks.length || !cur;
    bar.hidden = !cur || (!t && paired !== "team");
    if (bar.hidden) return;
    const members = t?.members || draft?.members || parked?.members || defaults.members || {};
    const pm = Object.keys(members).filter(a=>members[a].pm);
    const caption = pm.length ? pm.map(a=>esc(aname(a))).join(" · ")+" PM" : "由你指派";
    const quick = t?.failed ? ["retry","再試一次"] : t?.status==="paused" && !overBudget(t) ? ["resume","繼續"] : null;
    const html = `<span>${t ? statuses[t.status]+" · " : ""}${caption}</span>
      ${quick ? `<button class="tquick" data-quick="${quick[0]}">${quick[1]}</button>` : ""}
      ${t ? `<button data-journal="${t.id}">會議日誌 ›</button><button class="tstop" data-stop="${t.id}">停止</button>`
        : `<button data-edit>團隊設定 ›</button>`}`;
    // Only rewrite what changed, so a press on "stop" is never lost halfway.
    const key = html + t?.version;
    if (bar._key === key) return;
    bar._key = key;
    bar.innerHTML = html;
  }

  // The same people take the next message in this chat. Their jobs were for the last one, and asking first starts over.
  function next(config, id) {
    if (config.term === "task") return null;
    const {ask, ...rest} = structuredClone(config);
    for (const m of Object.values(rest.members)) m.job = "";
    return {...rest, raw:"", from:id};
  }

  const confirmStop = () => confirm(I18N.t("停止本次團隊任務？已完成的工作會保留。"));

  async function submit(text, files) {
    if (sending) return;
    if (!text.trim()) return toast("請輸入團隊目標。");
    if (!draft || (draft.raw !== text && (draft.raw || /[@＠]/.test(text)))) return edit();
    if (Object.values(draft.members).some(m=>m.key!==(AG[m.id]?.nickname_key||m.id))) {
      draft=null;
      return toast(recipientChanged);
    }
    if (draftApproval && draftApproval.revision !== chatPolicy?.revision) {
      draftApproval = null;
      return toast(policyChanged);
    }
    // Someone's connection changed since the last task: look the team over once more.
    if (draft.from && Object.values(draft.members).some(m=>Object.entries(binding(m.id,m.key)).some(([k,v])=>m[k]!==v))) return edit();
    const pid = cur.id, saved = draft;
    sending = true;
    toLatest();
    try {
      const started = await api(`/projects/${pid}/team`,{method:"POST",body:{action:"start",text,files,ui_language:I18N.lang,
        ...(saved.ask && {ask:saved.ask, confirmed:true}),
        expected_policy_revision:chatPolicy?.revision, team:{...saved,raw:undefined,ask:undefined,from:undefined,members:Object.values(saved.members)}}});
      if (pid===cur?.id && draft===saved) {
        draft = next(saved, started.id);
        if ($("#input").value.trim()===text) { $("#input").value=""; clearPending(); }
        draftApproval = null;
        autosize();
      }
    } catch (e) { toast(e.message); }
    finally { sending = false; }
  }

  async function action(b) {
    const op = b.dataset.action, t = current(), pid = cur.id;
    if (op==="save") return save();
    if (op!=="forget" && (!t || view!==t.id)) return;
    const request = {action:op,id:t?.id,version:t?.version};
    if (op==="choose") request.choice = Number(b.dataset.choice);
    if (op==="assign") { request.actor=field("actor").value; request.text=field("job").value; }
    if (op==="revoke") {
      if (!confirm(I18N.t("撤銷指揮權會停止本次任務並清除記住的團隊授權。確定繼續？"))) return;
      request.actor=b.dataset.actor;
    }
    if (op==="stop" && !confirmStop()) return;
    if (op==="note" || op==="meet") {
      request.text=field("note").value.trim();
      if (!request.text) return field("note").focus();
    }
    if (b.dataset.more) {
      const n = prompt(I18N.t("討論預算上限（估算 token）"),String(Math.min(200000,t.options.budget*2)));
      if (!n) return;
      request.budget = Number(n);
    }
    b.disabled=true;
    try {
      await api(`/projects/${pid}/team`,{method:"POST",body:request});
      if (pid!==cur?.id) return;
      if (op==="forget") { draft=parked=null;defaults={};edit(); }
      if (request.text && field("note")?.value.trim()===request.text) field("note").value="";
      if (["choose","assign","resume","retry","skip","keep"].includes(op)) box.close();
    } finally { b.disabled=false; }
  }

  // Changing a job revokes only that member's write grant. A new, explicit
  // check in the same edit session can grant it again.
  box.addEventListener("input", e => {
    if (view === "edit" && e.target.name === "job") {
      e.target.closest(".tmember").querySelector("[name=write]").checked = false;
    }
  });
  box.addEventListener("change",e=>{
    if (view!=="edit") return;
    if (["structure","rule"].includes(e.target.name)) delete field("rule").dataset.multi;
    if (e.target.name==="structure" && e.target.value==="lead") field("rule").value="lead";
    if (e.target.name==="rule" && e.target.value!=="lead" && field("structure").value==="lead") field("structure").value="peers";
    refreshForm();
  });
  box.addEventListener("click", async e=>{
    const b=e.target.closest("button");
    if (!b) return;
    if (b.hasAttribute("data-close")) box.close();
    else if (b.hasAttribute("data-back")) show();
    else if (b.dataset.jump) {
      const matches = [...body.querySelectorAll(`.tentry[data-kind="${b.dataset.jump}"]`)];
      const target = matches.at(-1);
      target?.scrollIntoView({block:"center",behavior:"instant"});
      target?.setAttribute("tabindex","-1");
      target?.focus({preventScroll:true});
    }
    else if (b.dataset.filter) show(view,Number(b.dataset.filter));
    else if (b.dataset.journal) show(b.dataset.journal);
    else if (b.matches(".tlimits-toggle")) {
      b.setAttribute("aria-expanded", b.getAttribute("aria-expanded") !== "true");
      showLimits(false);
    }
    else if (b.dataset.action==="clear-jobs") {
      for (const job of body.querySelectorAll("[name=job]")) job.value = "";
      for (const write of body.querySelectorAll("[name=write]")) write.checked = false;
      b.closest(".tm-recheck").remove();
      body.querySelector(".tmember:not([hidden]) [name=job]:not([hidden])")?.focus();
    }
    else if (b.dataset.action==="manual") {
      for (const el of body.querySelectorAll("[name=pm]")) el.checked = false;
      refreshForm();
    }
    else if (b.dataset.action) {
      try { await action(b); }
      catch (err) { foot.querySelector("[role=alert]").textContent=err.message; }
    }
  });
  document.querySelector("#journalBtn").onclick=()=>show();
  document.addEventListener("click", e=>{
    if (box.contains(e.target)) return;
    const open=e.target.closest("[data-journal]");
    if (open) show(open.dataset.journal);
    if (e.target.closest("[data-edit]")) edit();
    const quick=e.target.closest("[data-quick]"), t=current(), stop=e.target.closest("[data-stop]");
    if (stop && t?.id===stop.dataset.stop && confirmStop()) {
      stop.disabled=true;
      api(`/projects/${cur.id}/team`,{method:"POST",body:{action:"stop",id:t.id,version:t.version}})
        .catch(err=>{ toast(err.message, 5500); stop.disabled=false; });
    }
    if (quick && t) {
      quick.disabled=true;
      api(`/projects/${cur.id}/team`,{method:"POST",body:{action:quick.dataset.quick,id:t.id,version:t.version}})
        .catch(err=>{ toast(err.message, 5500); quick.disabled=false; });
    }
  });
  return {set, current, update, edit, submit, show, available:()=>choices().length>=2,
    leaveDraft() {
      if (!draft) return parked;
      // Remember the jobs for this composer only. Require fresh write consent on return.
      parked = structuredClone(draft);
      parked.raw ||= $("#input").value.trim();
      for (const m of Object.values(parked.members)) m.write = false;
      delete parked.ask;
      draft = null;
      return parked;
    },
    discardOtherDraft(text) {
      if (parked && paired !== "team" && text !== parked.raw) parked = null;
    },
    members:()=>Object.keys(current()?.members || draft?.members || parked?.members || defaults.members || {}),
    hasWriter:()=>Object.values(current()?.members || draft?.members || {}).some(m=>m.write),
    ask:()=>(current() ? current().ask?.mode : draft?.ask) || "manual",
    async setAsk(mode, id) {
      const t = current();
      if (t?.id !== id) throw Error("這次任務已結束。");
      if (t) await api(`/projects/${cur.id}/team`,{method:"POST",body:{action:"ask",id:t.id,version:t.version,mode,confirmed:mode!=="manual"}});
      else if (draft) { draft.ask = mode; renderComposer(); }
    },
    manager:k=>!!(current()?.members || draft?.members || parked?.members || defaults.members || {})[k]?.pm,
    card:id=>{const t=tasks.find(x=>x.id===id);return t?summary(t):"";}};
})();
