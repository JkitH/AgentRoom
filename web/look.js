"use strict";
/* Light or dark. Loaded in <head> so the page never flashes the other one first. */
const Look = (function look() {
  const system = matchMedia("(prefers-color-scheme: dark)");
  const saved = { follow: true, manual: "light" };
  try { Object.assign(saved, JSON.parse(localStorage.getItem("ar.look") || "{}")); } catch (e) {}
  const listeners = [];
  const now = () => (saved.follow ? (system.matches ? "dark" : "light") : saved.manual === "dark" ? "dark" : "light");

  function paint() {
    document.documentElement.dataset.theme = now();
    // the Mac window follows too (title bar, menus, native dialogs)
    const bridge = window.webkit?.messageHandlers?.agentroom;
    if (bridge) bridge.postMessage({ action: "look", follow: saved.follow, dark: now() === "dark" });
    listeners.forEach((f) => f());
  }
  function set(change) {
    Object.assign(saved, change);
    try { localStorage.setItem("ar.look", JSON.stringify(saved)); } catch (e) {}
    paint();
  }
  system.addEventListener("change", () => saved.follow && paint());
  paint();
  return {
    get follow() { return saved.follow; },
    get dark() { return now() === "dark"; },
    get systemDark() { return system.matches; },
    set,
    onchange(f) { listeners.push(f); },
  };
})();
