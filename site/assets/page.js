"use strict";
/* AgentRoom site. The monsters are the app's own rigs (web/cast.js, web/characters.js). */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/* ------------------------------------------------------------ monsters (copied from web/characters.js) */
const FACES = {
  claude: { name: "Claude", color: "#E08262" }, hermes: { name: "Hermes", color: "#9B82F3" },
  gemini: { name: "Antigravity", color: "#E5A23C" }, codex: { name: "Codex", color: "#71C9B2" },
  echo: { name: "Echo", color: "#7DBBEA" }, spark: { name: "Spark", color: "#F0647F" },
  atlas: { name: "Atlas", color: "#6FA872" }, cosmo: { name: "Cosmo", color: "#6C77CC" },
  iris: { name: "Iris", color: "#F08F7C" }, zephyr: { name: "Zephyr", color: "#8CD09C" },
};
const RIG = {
  claude: { sink: 30, hand: ["312px 318", "#B4512F", "#EE8159", "M306 322Q340 312 356 262"], side: "M326.5 290Q326.5 330 325 368" },
  hermes: { fly: 1, sink: 33 }, gemini: { fly: 1, sink: 31 },
  codex: { sink: 29, hand: ["1484px 330", "#1F6F78", "#48BDB8", "M1478 336Q1512 326 1526 278"] },
  echo: { fly: 1, sink: 25, lap: 226 }, spark: { k: .92, sink: 27 }, atlas: { k: .92, sink: 33 },
  cosmo: { k: .9, fly: 1, sink: 34 }, iris: { k: .92, sink: 37 }, zephyr: { k: .92, fly: 1, sink: 40 },
};
document.body.insertAdjacentHTML("afterbegin", `<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>${
  Object.entries(CAST).map(([id, v]) => {
    const image = (n, l) => `<image id="c-${id}-${n}" x="${l.x}" y="${l.y}" width="${l.w}" height="${l.h}" href="${l.src}"/>`;
    return image("body", v.body) + v.eyes.map((l, i) => image("eye" + i, l)).join("") +
      Object.entries(v.parts).map(([n, l]) => image(n, l)).join("");
  }).join("")}</defs></svg>`);

function character(face, state = "ok") {
  const v = CAST[face], r = RIG[face], k = r.k || 1, lid = r.lap || 206, order = Object.keys(CAST).indexOf(face);
  const use = (n) => `<use href="#c-${face}-${n}"/>`;
  const parts = (z) => Object.entries(v.parts).filter(([, p]) => p.z === z).map(([n, p]) =>
    `<g class="p p-${n.replace(/[LR]$/, "")} p-${n}" style="transform-origin:${p.px}px ${p.py}px;--s:${/R$/.test(n) ? -1 : 1}">${use(n)}</g>`).join("");
  const lids = (q) => v.eyes.map((o) => `<path class="line" style="stroke:${o.ink}" d="M${o.cx - 13} ${o.cy + (q < 0 ? 6 : -2)}q13 ${q} 26 0"/>`).join("");
  const hand = state === "ask" && r.hand;
  return `<svg class="ch ch-${face} is-${state}${r.fly ? " fly" : ""}" viewBox="0 0 270 300" style="--c:${FACES[face].color};--d:${(-order * 1.3).toFixed(1)}s" aria-hidden="true">` +
    (r.fly ? '<ellipse class="ground" cx="135" cy="292" rx="58" ry="7"/>' : "") +
    `<g class="jump"><g class="body"><g transform="translate(135 297) scale(${k}) translate(${-v.cx} ${-v.bottom})">` +
    (hand ? `<g class="hand" style="transform-origin:${hand[0]}px"><path d="${hand[3]}" stroke="${hand[1]}" stroke-width="41"/><path d="${hand[3]}" stroke="${hand[2]}" stroke-width="28"/></g>` : "") +
    parts("behind") + use("body") +
    `<g class="e-open">${v.eyes.map((o, n) => `<g class="blink" style="transform-origin:${o.cx}px ${o.cy}px">${use("eye" + n)}</g>`).join("")}</g>` +
    `<g class="e-sleep">${lids(14)}</g><g class="e-happy">${lids(-17)}</g>` + parts("front") +
    (hand && r.side ? `<path d="${r.side}" fill="none" stroke="${hand[1]}" stroke-width="6.5" stroke-linecap="round"/>` : "") + `</g>` +
    `<g class="lap"><rect class="lid" x="66" y="${lid}" width="138" height="${280 - lid}" rx="13"/><circle cx="135" cy="${(lid + 280) / 2}" r="8"/><rect class="base" x="50" y="278" width="170" height="13" rx="6.5"/></g></g></g>` +
    `<text class="zz" x="250" y="78">z</text><text class="zz z2" x="276" y="44">z</text></svg>`;
}
const draw = (el) => { el.innerHTML = character(el.dataset.face, el.dataset.state || "ok"); };
function mood(el, state) {
  if (!el || (el.dataset.state || "ok") === state) return;
  el.dataset.state = state; draw(el);
}
function cheer(el) {
  const g = el?.querySelector(".ch:not(.is-sleep) .jump");
  if (!g || calm() || g.getAnimations().length) return;
  g.animate([{ transform: "none" }, { transform: "translateY(5px) scale(1.06,.92)", offset: .18 },
    { transform: "translateY(-34px) scale(.96,1.05)", offset: .48 }, { transform: "translateY(3px) scale(1.04,.95)", offset: .78 },
    { transform: "none" }], { duration: 560, easing: "ease-in-out" });
}
/* a mood that wears off */
const timers = new WeakMap();
function moodFor(el, state, ms, after = "ok") {
  clearTimeout(timers.get(el)); mood(el, state); cheer(el);
  timers.set(el, setTimeout(() => mood(el, after), ms));
}

/* the crew and the footer row are built from the cast */
const order = Object.keys(FACES);
$("#cast").innerHTML = order.map((f) =>
  `<button class="pal" type="button" style="--k:${FACES[f].color}" data-f="${f}"><span class="face" data-face="${f}"${f === "zephyr" ? ' data-state="sleep"' : ""}></span><span>${FACES[f].name}</span></button>`).join("");
$("#peek").innerHTML = ["spark", "codex", "iris", "hermes", "claude", "cosmo", "gemini", "atlas", "echo", "zephyr"]
  .map((f) => `<span class="face" data-face="${f}"></span>`).join("");
$$("[data-face]").forEach(draw);

/* hop on hover, eyes follow the pointer */
document.addEventListener("pointerover", (e) => {
  const t = e.pointerType !== "touch" && e.target.closest?.(".mate, .pal, .peek .face, .seat .face, .task .face, .logo, .mini, #apFace");
  if (t && !t.contains(e.relatedTarget)) cheer(t.matches(".face, .mini") ? t : t.querySelector(".face") || t);
});
let gaze = 0;
document.addEventListener("pointermove", (e) => {
  if (gaze || e.pointerType === "touch" || calm()) return;
  gaze = requestAnimationFrame(() => {
    gaze = 0;
    for (const c of $$(".ch")) {
      const r = c.getBoundingClientRect();
      if (!r.width || r.bottom < 0 || r.top > innerHeight) continue;
      const dx = e.clientX - r.left - r.width / 2, dy = e.clientY - r.top - r.height / 2;
      const d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 160);
      c.style.setProperty("--lx", (dx / d * 9 * k).toFixed(1) + "px");
      c.style.setProperty("--ly", (dy / d * 7 * k).toFixed(1) + "px");
    }
  });
});

/* ------------------------------------------------------------ language */
const WORDS = {
  zh: {
    title: "AgentRoom — 四位 AI 夥伴，同一間房", lang: "EN", langLabel: "Switch to English", readme: "README.zh-TW.md",
    ask: { claude: "請 Codex 修好壞掉的測試，修完幫我看 diff。", hermes: "整理這週的 issue，挑出最急的三個。",
      gemini: "看一下首頁在手機上哪裡跑版。", codex: "跑一次測試，把失敗的那個修好。" },
    working: "回覆中…", done: "回覆好了", picked: "換成",
    task: { wait: "等前一位做完", run: "進行中…", done: "做完了", pass: "做完了，結果交給下一位" },
    look: { claude: "問題在 session 過期時沒有處理。", codex: "測試沒有固定時間，午夜前後才會壞。", gemini: "我會先檢查 middleware 的順序。", hermes: "上週也壞過一次，原因一樣。" },
    lookNote: "每則回覆各自串流、各有停止鍵，重新整理也接得回來。",
    makeNote: "每位夥伴各改一份副本，包含已存檔但還沒提交的變更。看過差異再選一版套用，其他版本可留作備份。",
    verdict: { once: "已允許一次，Claude 繼續工作。", deny: "已拒絕，Claude 帶著拒絕繼續。", run: "這次都允許，下一則訊息會重新問你。" },
  },
  en: {
    title: "AgentRoom — Four AI agents, one room", lang: "中文", langLabel: "切換成中文", readme: "README.md",
    ask: { claude: "Ask Codex to fix the failing test, then review the diff.", hermes: "Sort this week's issues and pick the three most urgent.",
      gemini: "Find where the home page breaks on mobile.", codex: "Run the tests and fix the one that fails." },
    working: "Replying…", done: "Reply ready", picked: "Now talking to",
    task: { wait: "Waiting for the one before", run: "Working…", done: "Done", pass: "Done. Result handed on" },
    look: { claude: "Expired sessions aren't handled.", codex: "The test doesn't pin the clock, so it fails near midnight.", gemini: "I'd check the middleware order first.", hermes: "This broke last week for the same reason." },
    lookNote: "Each reply streams on its own, has its own Stop button, and reconnects after a refresh.",
    makeNote: "Each agent edits a copy of your saved files, including uncommitted changes. Review the differences, choose one version to apply and keep the others as backups.",
    verdict: { once: "Allowed once. Claude carries on.", deny: "Denied. Claude continues with the refusal.", run: "Allowed for this run. Your next message asks again." },
  },
};
let lang = "zh";
const W = () => WORDS[lang];
function setLang(l, hop) {
  lang = l;
  document.documentElement.lang = l === "en" ? "en" : "zh-Hant";
  for (const el of $$("[data-en]")) {
    if (!("zh" in el.dataset)) el.dataset.zh = el.innerHTML;
    el.innerHTML = l === "en" ? el.dataset.en : el.dataset.zh;
  }
  for (const el of $$("[data-en-label]")) {
    if (!("zhLabel" in el.dataset)) el.dataset.zhLabel = el.getAttribute("aria-label");
    el.setAttribute("aria-label", l === "en" ? el.dataset.enLabel : el.dataset.zhLabel);
  }
  document.title = W().title;
  $("#lang").textContent = W().lang;
  $("#lang").setAttribute("aria-label", W().langLabel);
  $("#readme").href = "https://github.com/JkitH/AgentRoom/blob/main/" + W().readme;
  typeAsk(); taskText(); roomText(); verdictText(); knob();
  try { localStorage.setItem("agentroom-lang", l); } catch {}
  if (hop) $$(".mate .face, .peek .face").forEach((f, i) => setTimeout(() => cheer(f), i * 60));
  window.ScrollTrigger?.refresh();
}
$("#lang").addEventListener("click", () => {
  setLang(lang === "en" ? "zh" : "en", true);
  const u = new URL(location.href); u.searchParams.set("lang", lang); history.replaceState(null, "", u);
});

/* ------------------------------------------------------------ hero: pick a mate, press send */
const stage = $("#stage");
let pick = "claude", typing = 0;
function typeAsk() {
  const el = $("#typed"), text = W().ask[pick];
  clearInterval(typing);
  if (calm()) { el.textContent = text; return; }
  let i = 0; el.textContent = "";
  const chars = [...text];
  typing = setInterval(() => { el.textContent = chars.slice(0, ++i).join(""); if (i >= chars.length) clearInterval(typing); }, lang === "en" ? 24 : 55);
}
function choose(a, hop = true) {
  pick = a;
  stage.dataset.has = "";
  document.documentElement.style.setProperty("--c", FACES[a].color);
  $$(".mate").forEach((m) => {
    const on = m.dataset.agent === a;
    m.setAttribute("aria-pressed", on);
    const f = $(".face", m);
    if (!on && f.dataset.state !== "busy") mood(f, "ok");
  });
  $$(".tab").forEach((t) => t.setAttribute("aria-selected", t.dataset.agent === a));
  $("#status").textContent = "";
  if (hop) cheer($(`.mate[data-agent="${a}"] .face`));
  typeAsk();
}
$$(".mate, .tab").forEach((b) => b.addEventListener("click", () => choose(b.dataset.agent)));
$("#send").addEventListener("click", () => {
  const f = $(`.mate[data-agent="${pick}"] .face`), s = $("#status");
  clearTimeout(timers.get(f)); clearInterval(typing);
  $("#typed").textContent = "";
  mood(f, "busy"); s.textContent = W().working;
  timers.set(f, setTimeout(() => {
    moodFor(f, "happy", 1600); s.textContent = W().done;
    setTimeout(() => { if (pick === f.closest(".mate").dataset.agent) typeAsk(); }, 1600);
  }, 2200));
});

/* motes drifting behind the hero */
$(".motes").innerHTML = Array.from({ length: 22 }, (_, i) => {
  const k = Object.values(FACES)[i % 10].color, s = 4 + (i * 7) % 7;
  return `<i style="left:${(i * 37) % 100}%;top:${(i * 53) % 90 + 4}%;--s:${s}px;--k:${k};--t:${6 + i % 5}s;--w:${-i * .7}s;--dx:${(i % 2 ? 1 : -1) * (8 + i % 12)}px"></i>`;
}).join("");

/* ------------------------------------------------------------ assign: set the access, press send, they go in order */
const tasks = $$(".task");
function taskText() {
  for (const t of tasks) $("small", t).textContent = W().task[t.dataset.now] || "";
}
function taskNow(at) {
  tasks.forEach((t, i) => {
    t.dataset.now = i < at ? (i < tasks.length - 1 ? "pass" : "done") : i === at ? "run" : "wait";
    const f = $(".face", t);
    if (i === at) mood(f, "busy"); else if (i === at - 1) moodFor(f, "happy", 1500); else if (i > at) mood(f, "ok");
  });
  taskText();
}
$$(".access button").forEach((b) => b.addEventListener("click", () =>
  $$("button", b.parentNode).forEach((x) => x.setAttribute("aria-pressed", x === b))));
$("#assignSend").addEventListener("click", (e) => {
  const send = e.currentTarget, locked = [send, ...$$(".access button")];
  locked.forEach((b) => { b.disabled = true; });
  let at = 0; taskNow(0);
  const t = setInterval(() => {
    taskNow(++at);
    if (at < tasks.length) return;
    clearInterval(t); locked.forEach((b) => { b.disabled = false; });
  }, 1900);
});

/* ------------------------------------------------------------ modes */
let mode = "look", roomTimer = [];
function knob() {
  const b = $(`.seg [data-mode="${mode}"]`), k = $(".seg .knob");
  k.style.width = b.offsetWidth + "px"; k.style.transform = `translateX(${b.offsetLeft}px)`;
}
const DIFF = { claude: "+18 −4", codex: "+9 −2", gemini: "+31 −12", hermes: "+12 −5" };
function roomText(animate = false) {
  roomTimer.forEach(clearTimeout); roomTimer = [];
  $("#roomNote").textContent = mode === "look" ? W().lookNote : W().makeNote;
  $$(".seat").forEach((s, i) => {
    const a = s.dataset.agent, p = $(".say p", s), f = $(".face", s);
    if (mode === "make") {
      const [add, del] = DIFF[a].split(" ");
      p.innerHTML = `<span class="diff">worktree/<wbr>${a}<br><span class="add">${add}</span> <span class="del">${del}</span></span>`;
      mood(f, "busy");
      if (animate && !calm()) roomTimer.push(setTimeout(() => moodFor(f, "happy", 1500), 1600 + i * 450));
      return;
    }
    mood(f, "ok");
    const text = W().look[a];
    if (!animate || calm()) { p.textContent = text; return; }
    const chars = [...text], speed = (lang === "en" ? 18 : 42) + i * 14;
    p.textContent = "";
    roomTimer.push(setTimeout(() => {
      let n = 0; cheer(f);
      const t = setInterval(() => { p.textContent = chars.slice(0, ++n).join(""); if (n >= chars.length) clearInterval(t); }, speed);
      roomTimer.push(t);
    }, 150 + i * 260));
  });
  const tree = $("#tree");
  tree.style.transition = "opacity .4s";
  tree.style.opacity = mode === "make" ? 1 : .0;
  $$("path", tree).forEach((p, i) => {
    const L = p.getTotalLength();
    p.style.strokeDasharray = L;
    p.style.transition = "none";
    p.style.strokeDashoffset = mode === "make" && animate && !calm() ? L : 0;
    if (mode === "make" && animate && !calm()) requestAnimationFrame(() => requestAnimationFrame(() => {
      p.style.transition = `stroke-dashoffset .9s var(--ease) ${i * .12}s`; p.style.strokeDashoffset = 0;
    }));
  });
}
$$(".seg button").forEach((b) => b.addEventListener("click", () => {
  if (mode === b.dataset.mode) return;
  mode = b.dataset.mode;
  $$(".seg button").forEach((x) => x.setAttribute("aria-selected", x === b));
  knob(); roomText(true);
}));
// Either label can change the selected tab's position when fonts or translations load.
const modeSizes = new ResizeObserver(knob);
$$(".seg button").forEach(b => modeSizes.observe(b, { box: "border-box" }));

/* the SSH ferry follows the wire, scaled to the drawing */
function ferry() {
  const k = $(".link").clientWidth / 600, P = (x, y) => `${(x * k).toFixed(1)} ${((y - 34) * k).toFixed(1)}`;
  $(".flyer").style.offsetPath = `path("M${P(120, 210)} C ${P(230, 60)}, ${P(370, 60)}, ${P(480, 210)}")`;
}
ferry(); addEventListener("resize", ferry);

/* ------------------------------------------------------------ approvals */
let verdict = "";
function verdictText() { $("#verdict").textContent = verdict ? W().verdict[verdict] : ""; }
$$("#apCard .acts button").forEach((b) => b.addEventListener("click", () => {
  verdict = b.dataset.v; verdictText();
  $("#apCard").classList.add("done");
  const f = $("#apFace");
  mood(f, verdict === "deny" ? "ok" : "happy"); cheer(f);
  $("#again").focus({ preventScroll: true });
}));
$("#again").addEventListener("click", () => {
  verdict = ""; $("#apCard").classList.remove("done"); mood($("#apFace"), "ask");
  $("#apCard .yes").focus({ preventScroll: true });
});

/* ------------------------------------------------------------ crew */
$$(".pal").forEach((b) => b.addEventListener("click", () => {
  const f = $(".face", b);
  if (f.dataset.state === "sleep") { moodFor(f, "happy", 1800, "sleep"); return; }
  moodFor(f, "happy", 1400);
}));

/* ------------------------------------------------------------ start language, then motion */
const asked = new URLSearchParams(location.search).get("lang");
let saved = null; try { saved = localStorage.getItem("agentroom-lang"); } catch {}
const first = asked ? (asked.startsWith("zh") ? "zh" : "en") : saved || ((navigator.languages?.[0] || navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
choose("claude", false); delete stage.dataset.has;
setLang(first);

if (window.gsap && window.ScrollTrigger) {
  gsap.registerPlugin(ScrollTrigger);
  gsap.to(".thread", { scaleX: 1, ease: "none", scrollTrigger: { start: 0, end: "max", scrub: .3 } });
  const mm = gsap.matchMedia();

  mm.add("(prefers-reduced-motion: no-preference)", () => {
    /* hero: words rise, mates pop up behind the box one after another */
    const tl = gsap.timeline({ defaults: { ease: "power3.out" } });
    tl.from("#h1 .mask > span", { yPercent: 110, duration: .9, stagger: .12 })
      .from(".hero .lead, .hero .cta, .hero .fine", { y: 24, opacity: 0, duration: .8, stagger: .08 }, "-=.55")
      .from(".box", { y: 40, opacity: 0, duration: .9 }, "-=.6")
      .from(".mate .face", { yPercent: 105, duration: .9, ease: "back.out(1.6)", stagger: .11 }, "-=.45")
      .from(".hint", { opacity: 0, duration: .6 }, "-=.2");

    /* headings rise from their mask, once */
    $$(".sec .big .mask > span").forEach((el) => gsap.from(el, { yPercent: 110, duration: .9, ease: "power3.out", scrollTrigger: { trigger: el, start: "top 88%", once: true } }));
    $$(".sec .kick, .sec .lead").forEach((el) => gsap.from(el, { y: 20, opacity: 0, duration: .8, ease: "power3.out", scrollTrigger: { trigger: el, start: "top 90%", once: true } }));

    /* assign: the plan fills in, one job at a time */
    gsap.from(".task", { x: -28, opacity: 0, duration: .7, stagger: .14, ease: "power3.out", scrollTrigger: { trigger: "#tasks", start: "top 80%", once: true } });
    /* modes: the four walk in, then start talking */
    gsap.from(".seat", { y: 60, opacity: 0, duration: .8, ease: "back.out(1.4)", stagger: .08,
      scrollTrigger: { trigger: "#room", start: "top 80%", once: true, onEnter: () => setTimeout(() => roomText(true), 500) } });
    /* approvals: the card lands with weight, Claude raises a hand */
    gsap.from("#apCard", { y: -60, rotation: -2, opacity: 0, duration: .9, ease: "back.out(1.3)", scrollTrigger: { trigger: "#apCard", start: "top 85%", once: true } });
    gsap.from("#apFace", { yPercent: 40, opacity: 0, duration: .8, ease: "back.out(1.8)", delay: .2, scrollTrigger: { trigger: "#apCard", start: "top 85%", once: true } });
    gsap.from(".facts li", { x: -20, opacity: 0, duration: .6, stagger: .08, ease: "power3.out", scrollTrigger: { trigger: ".facts", start: "top 88%", once: true } });
    /* crew: they pop out one by one */
    gsap.from(".pal", { y: 50, scale: .6, opacity: 0, duration: .7, ease: "back.out(2)", stagger: .06, scrollTrigger: { trigger: "#cast", start: "top 85%", once: true } });
    gsap.from(".places li", { y: 24, opacity: 0, duration: .7, stagger: .08, ease: "power3.out", scrollTrigger: { trigger: ".places", start: "top 88%", once: true } });
    /* start: the line draws, the steps land on it */
    gsap.fromTo("#trail", { "--draw": 0 }, { "--draw": 1, duration: 1.1, ease: "power2.inOut", scrollTrigger: { trigger: "#trail", start: "top 82%", once: true } });
    gsap.from("#trail li", { y: 30, opacity: 0, duration: .7, stagger: .15, ease: "back.out(1.4)", scrollTrigger: { trigger: "#trail", start: "top 82%", once: true } });
    gsap.from("#trail b", { scale: 0, duration: .6, stagger: .15, ease: "back.out(2.4)", scrollTrigger: { trigger: "#trail", start: "top 82%", once: true } });
    /* footer: everyone peeks up */
    gsap.from(".peek .face", { yPercent: 100, duration: .8, stagger: .05, ease: "back.out(1.6)", clearProps: "transform", scrollTrigger: { trigger: ".peek", start: "top 98%", once: true } });

    /* relay: one pinned scene, scroll moves the work from Claude to Codex and back */
    const scene = $("#scene"), cl = $("#rClaude .face"), cx = $("#rCodex .face");
    /* how far a card travels: to the other mate, never past the scene's edge */
    const reach = (el) => Math.max(0, Math.min(scene.clientWidth * .5, scene.clientWidth - el.offsetWidth - el.offsetLeft));
    const b1 = $("#baton1"), b2 = $("#baton2"), lift = () => -scene.clientHeight * .2;
    const across = () => reach(b1), back = () => reach(b2);
    gsap.set(["#baton1", "#baton2", "#bTerm", "#bRev", "#bTerm div"], { opacity: 0 });
    const r = gsap.timeline({ defaults: { ease: "none" }, scrollTrigger: {
      trigger: "#relay", start: "top top", end: () => "+=" + innerHeight * (innerWidth < 860 ? 2 : 2.6), pin: ".relay-pin", scrub: .6, invalidateOnRefresh: true,
      onUpdate: (st) => {
        const p = st.progress;
        mood(cl, p < .2 ? "ask" : p > .84 ? "happy" : "ok");
        mood(cx, p > .44 && p < .7 ? "busy" : p >= .7 && p < .84 ? "happy" : "ok");
        $("#rCodex").classList.toggle("idle", p < .18);
        const n = p < .4 ? 0 : p < .76 ? 1 : 2;
        $$(".step").forEach((s, i) => s.classList.toggle("on", i === n));
      } } });
    r.to({}, { duration: .8 })
      .to("#baton1", { opacity: 1, duration: .3 }, 1.6)
      .to("#baton1", { keyframes: { x: [0, () => across() / 2, across], y: [0, lift, 0], rotation: [0, -14, 5] }, duration: 2.4, ease: "power2.in" }, 1.8)
      .to("#rCodex", { y: 12, scaleY: .94, transformOrigin: "50% 100%", duration: .25, ease: "power2.out" }, 4.1)
      .to("#rCodex", { y: 0, scaleY: 1, duration: .5, ease: "back.out(3)" }, 4.35)
      .to("#spot", { x: () => scene.clientWidth * .48, "--k": "#71C9B2", duration: 2.4, ease: "power1.inOut" }, 1.8)
      .to("#baton1", { opacity: 0, scale: .6, duration: .4 }, 4.2)
      .to("#bTerm", { opacity: 1, duration: .4 }, 4.6)
      .from("#bTerm", { y: 24, scale: .92, duration: .6, ease: "back.out(1.6)" }, 4.6)
      .to("#bTerm .t1", { opacity: 1, duration: .3 }, 5)
      .to("#bTerm .t2", { opacity: 1, duration: .3 }, 5.7)
      .to("#bTerm .t3", { opacity: 1, duration: .3 }, 6.4)
      .set("#baton2", { x: back }, 6.9)
      .to("#baton2", { opacity: 1, duration: .3 }, 7)
      .to("#baton2", { keyframes: { x: [back, () => back() / 2, 0], y: [0, lift, 0], rotation: [0, 14, -5] }, duration: 1.4, ease: "power2.in" }, 7.1)
      .to("#rClaude", { y: 12, scaleY: .94, transformOrigin: "50% 100%", duration: .25, ease: "power2.out" }, 8.45)
      .to("#rClaude", { y: 0, scaleY: 1, duration: .5, ease: "back.out(3)" }, 8.7)
      .to("#spot", { x: 0, "--k": "#E08262", duration: 1.4, ease: "power1.inOut" }, 7.1)
      .to("#baton2", { opacity: 0, scale: .6, duration: .25 }, 8.45)
      .to("#bYou", { opacity: 0, y: -16, duration: .35 }, 7.2)
      .to("#bTerm", { opacity: .3, duration: .4 }, 8.4)
      .to("#bRev", { opacity: 1, duration: .35 }, 8.75)
      .from("#bRev", { x: 40, scale: .9, duration: .6, ease: "back.out(1.6)" }, 8.75)
      .to({}, { duration: .8 });
    return () => { mood(cl, "ask"); mood(cx, "ok"); };
  });

  /* reduced motion: the relay shows its last frame, all steps readable */
  mm.add("(prefers-reduced-motion: reduce)", () => {
    $$(".step").forEach((s) => s.classList.add("on"));
    gsap.set(["#baton1", "#baton2", "#bYou"], { opacity: 0 });
    mood($("#rClaude .face"), "happy"); $("#rCodex").classList.remove("idle");
    roomText();
  });
} else {
  roomText();
}
