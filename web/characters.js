"use strict";
/* The characters that stand for the agents. An agent's character can be changed in settings,
   and the server keeps every character with one agent at a time (server/faces.py). */
const FACES = {
  claude: { name: "Claude", color: "#E08262" }, hermes: { name: "Hermes", color: "#9B82F3" },
  gemini: { name: "Antigravity", color: "#E5A23C" }, codex: { name: "Codex", color: "#71C9B2" },
  echo: { name: "Echo", color: "#7DBBEA" }, spark: { name: "Spark", color: "#F0647F" },
  atlas: { name: "Atlas", color: "#6FA872" }, cosmo: { name: "Cosmo", color: "#6C77CC" },
  iris: { name: "Iris", color: "#F08F7C" }, zephyr: { name: "Zephyr", color: "#8CD09C" },
};
let faceMap = {};  // agent id → character, as the server last said
const faceOf = (a) => (a in faceMap ? faceMap[a] : FACES[a] ? a : "");

/* hand: raised when asking [pivot, outline, fill, path]; k: scale; fly: floats;
   sink: how deep (%) it stands behind the bench while nobody picked it */
const RIG = {
  claude: { sink: 30, hand: ["312px 318", "#B4512F", "#EE8159", "M306 322Q340 312 356 262"], side: "M326.5 290Q326.5 330 325 368" },
  hermes: { fly: 1, sink: 33 }, gemini: { fly: 1, sink: 31 },
  codex: { sink: 29, hand: ["1484px 330", "#1F6F78", "#48BDB8", "M1478 336Q1512 326 1526 278"] },
  echo: { fly: 1, sink: 25, lap: 226 }, spark: { k: .92, sink: 27 }, atlas: { k: .92, sink: 33 },
  cosmo: { k: .9, fly: 1, sink: 34 }, iris: { k: .92, sink: 37 }, zephyr: { k: .92, fly: 1, sink: 40 },
};

/* every picture is in the page once; each appearance refers to it with <use> */
document.body.insertAdjacentHTML("afterbegin", `<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>${
  Object.entries(CAST).map(([id, v]) => {
    const image = (n, l) => `<image id="c-${id}-${n}" x="${l.x}" y="${l.y}" width="${l.w}" height="${l.h}" href="${l.src}"/>`;
    return image("body", v.body) + v.eyes.map((l, i) => image("eye" + i, l)).join("") +
      Object.entries(v.parts).map(([n, l]) => image(n, l)).join("");
  }).join("")}</defs></svg>`);

/* state: ok | busy | ask | happy | sleep | missing */
function character(face, state = "ok") {
  const v = CAST[face];
  if (!v) {  // all ten are taken: a plain stand-in
    return `<svg class="ch ch-none is-${state}" viewBox="0 0 270 300" style="--sink:30%" aria-hidden="true"><g class="jump"><g class="body">` +
      `<rect x="45" y="95" width="180" height="200" rx="84" fill="#8E97A8" stroke="#5D6678" stroke-width="8"/>` +
      `<g class="e-open"><ellipse cx="106" cy="190" rx="10" ry="17" fill="#2F3540"/><ellipse cx="164" cy="190" rx="10" ry="17" fill="#2F3540"/></g></g></g></svg>`;
  }
  const r = RIG[face], k = r.k || 1, lid = r.lap || 206, order = Object.keys(CAST).indexOf(face);
  const use = (n) => `<use href="#c-${face}-${n}"/>`;
  const parts = (z) => Object.entries(v.parts).filter(([, p]) => p.z === z).map(([n, p]) =>
    `<g class="p p-${n.replace(/[LR]$/, "")} p-${n}" style="transform-origin:${p.px}px ${p.py}px;--s:${/R$/.test(n) ? -1 : 1}">${use(n)}</g>`).join("");
  const lids = (q) => v.eyes.map((o) => `<path class="line" style="stroke:${o.ink}" d="M${o.cx - 13} ${o.cy + (q < 0 ? 6 : -2)}q13 ${q} 26 0"/>`).join("");
  const hand = state === "ask" && r.hand;
  return `<svg class="ch ch-${face} is-${state}${r.fly ? " fly" : ""}" viewBox="0 0 270 300" style="--c:${FACES[face].color};--d:${(-order * 1.3).toFixed(1)}s;--sink:${r.sink}%" aria-hidden="true">` +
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
const portrait = (a, state) => character(faceOf(a), state);

/* a hop when pointed at or picked */
const calm = () => document.documentElement.classList.contains("reduce-motion") || matchMedia("(prefers-reduced-motion:reduce)").matches;
function cheer(svg) {
  const g = svg && !svg.matches(".is-sleep,.is-missing") && svg.querySelector(".jump");
  if (!g || calm() || g.getAnimations().length) return;
  g.animate([{ transform: "none" }, { transform: "translateY(5px) scale(1.06,.92)", offset: .18 },
    { transform: "translateY(-34px) scale(.96,1.05)", offset: .48 }, { transform: "translateY(3px) scale(1.04,.95)", offset: .78 },
    { transform: "none" }], { duration: 560, easing: "ease-in-out" });
}
document.addEventListener("pointerover", (e) => {
  const t = e.pointerType !== "touch" && e.target.closest?.(".pill[data-a], .crew button, .cast button, .face:not(:disabled), button.seat");
  if (t && !t.contains(e.relatedTarget)) cheer(t.querySelector(".ch"));
});

/* eyes follow the pointer */
let gaze = 0;
document.addEventListener("pointermove", (e) => {
  if (gaze || e.pointerType === "touch" || calm()) return;
  gaze = requestAnimationFrame(() => {
    gaze = 0;
    for (const c of document.querySelectorAll(".bench .ch, .crew .ch, .cast .ch, .seat .ch, .live .ch")) {
      const r = c.getBoundingClientRect();
      if (!r.width) continue;
      const dx = e.clientX - r.left - r.width / 2, dy = e.clientY - r.top - r.height / 2;
      const d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 160);
      c.style.setProperty("--lx", (dx / d * 9 * k).toFixed(1) + "px");
      c.style.setProperty("--ly", (dy / d * 7 * k).toFixed(1) + "px");
    }
  });
});

/* A small ? for what most people don't need to read. The text shows on hover, focus or tap. */
const explain = (text) => {
  const t = text.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  return `<button type="button" class="explain" data-tip="${t}" aria-label="${t}">?</button>`;
};

/* Short explanations on hover. Any title= becomes one, so nothing waits for the browser's slow tooltip. */
(function tips() {
  let tip, timer, tapped, before;
  const hide = () => { clearTimeout(timer); tip?.remove(); tip = tapped = null; };
  function take(el) {
    if (el?.hasAttribute("title")) {
      const t = I18N.sourceAttribute(el, "title");
      el.removeAttribute("title");
      el.dataset.tip = t;
      if (t && !el.getAttribute("aria-label") && !el.textContent.trim()) el.setAttribute("aria-label", t);
    }
    return el?.dataset.tip ? el : null;
  }
  function show(el) {
    hide();
    if (!el.isConnected || !el.dataset.tip) return;
    tip = document.createElement("div");
    tip.className = "tip no-i18n"; tip.setAttribute("role", "tooltip");
    tip.textContent = window.I18N ? window.I18N.t(el.dataset.tip) : el.dataset.tip;
    (el.closest("dialog[open]") || document.body).append(tip);
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    const right = el.closest("#side") && innerWidth > 760;
    tip.style.left = (right ? r.right + 8 : Math.max(8, Math.min(innerWidth - w - 8, r.left + (r.width - w) / 2))) + "px";
    tip.style.top = (right ? Math.max(8, r.top + (r.height - h) / 2) : r.top - h - 8 > 8 ? r.top - h - 8 : r.bottom + 8) + "px";
  }
  const near = (e) => e.target.closest?.("[title], [data-tip]");
  document.addEventListener("pointerover", (e) => {
    if (e.pointerType === "touch") return;
    const el = take(near(e));
    clearTimeout(timer);
    if (!el) return hide();
    timer = setTimeout(() => show(el), 260);
  });
  document.addEventListener("focusin", (e) => { const el = take(near(e)); el?.matches(":focus-visible") ? show(el) : hide(); });
  document.addEventListener("pointerdown", () => { before = tapped; hide(); });
  document.addEventListener("click", (e) => {
    const el = e.target.closest?.(".explain");
    if (!el) return;
    if (before === el) before = null;  // a second tap puts it away
    else { show(el); tapped = el; }
  });
  document.addEventListener("keydown", (e) => e.key === "Escape" && hide());
})();
