"use strict";
/* "@name task @name task": find the names in one message and what each of them was given.
   Pure text in, plain data out. app.js decides who the names are and what they may do. */
const Assign = (() => {
  // Same length as the original, so positions stay valid. An @ inside code is never a name.
  const hideCode = (text) => text.replace(/```[\s\S]*?(?:```|$)|`[^`\n]*`/g, (s) => "\0".repeat(s.length));
  // user@host, https://host/@user and \@ are not names either.
  const joined = /[A-Za-z0-9_%+\-\/\\@＠]/;

  function ends(name, rest) {
    if (!rest) return true;
    // Chinese often has no space after a name. Latin letters running on make a different word.
    if (/\w$/.test(name) && /^[\w@＠]/.test(rest)) return false;
    return !/^[.\-\/'’]\w/.test(rest);  // @claude-code, @claude.md, @claude's
  }

  /* Every @ in reading order. `name` is the matched entry of `names` ({name, ...}), or null when nobody is called that.
     Package scopes and paths such as @types/node are ordinary text and are left out. */
  function scan(text, names) {
    const safe = hideCode(text), sorted = [...names].sort((a, b) => b.name.length - a.name.length);
    const found = [];
    for (let i = 0; i < safe.length; i++) {
      if (!/[@＠]/.test(safe[i]) || (i && joined.test(safe[i - 1]))) continue;
      const rest = safe.slice(i + 1), lower = rest.toLowerCase();
      const name = sorted.find((n) => lower.startsWith(n.name.toLowerCase()) && ends(n.name, rest.slice(n.name.length)));
      if (name) {
        found.push({ at: i, end: i + 1 + name.name.length, name });
        i += name.name.length;
        continue;
      }
      const word = /^[^\s@＠,，.。:：;；、!！?？()（）「」\0]*/.exec(rest)[0];
      if (word && /^['’.\-\/]\w/.test(rest.slice(word.length))) continue;
      if (/^[\w-]+[\/'’]/.test(word)) continue;
      found.push({ at: i, end: i + 1 + word.length, name: null, word });
    }
    return found;
  }

  const trimTask = (s) => s.replace(/^[\s,，:：、;；]+|[\s,，、;；]+$/g, "")
    .replace(/(^|[\s,，。.;；、!！?？])(?:(?:and|then|然後|然后|接著|接着|最後|最后|再)\s*)*(?:請|请|please)?$/i, "$1").replace(/[\s,，、;；]+$/, "");
  const link = /^(?:和|跟|與|与|及|、|and|&|\+)?$/i;

  /* Split one message into steps. Returns null when it is not a list of different jobs:
     fewer than two names, or only names side by side at the very start ("@a @b question"),
     which asks everyone the same thing. A custom companion can't join that, so it gets a step. */
  function split(text, names, plain = new Set()) {
    const all = scan(text, names);
    const known = all.filter((x) => x.name);
    if (known.length < 2) return null;
    const between = known.map((x, i) => text.slice(x.end, known[i + 1]?.at ?? text.length));
    const together = !text.slice(0, known[0].at).trim() && between.slice(0, -1).every((s) => !s.replace(/[\s,，:：]+/g, ""));
    if (together && !known.some((x) => x.name.custom)) return null;
    let context = trimTask(text.slice(0, known[0].at));
    const steps = known.map((x, i) => ({ name: x.name, text: trimTask(between[i]) }));
    // "@a 和 @b 一起看": names joined without a job of their own share the next one.
    for (let i = steps.length - 1; i >= 0; i--) {
      if (link.test(steps[i].text)) steps[i].text = steps[i + 1]?.text || "";
    }
    // "看一下這個資料夾 @a @b": the only job comes first.
    if (context && steps.every((s) => !s.text)) {
      steps.forEach((s) => { s.text = context; });
      context = "";
    }
    return { context, steps, unknown: all.filter((x) => !x.name && !plain.has(x.word)) };
  }

  /* What the user typed, regardless of who the names point to right now. */
  function shape(text, names) {
    const parts = split(text, names);
    return (parts ? "steps" : "") + "\n" + scan(text, names).filter((x) => x.name).map((x) => x.name.name.toLowerCase()).join("\n");
  }

  /* The @word being typed at the caret, for the name menu. */
  function typing(text, caret) {
    const m = /(^|[\s\S])[@＠]([^\s@＠]{0,32})$/.exec(hideCode(text.slice(0, caret)));
    if (!m || (m[1] && joined.test(m[1]))) return null;
    return { at: caret - m[2].length - 1, query: m[2] };
  }

  return { scan, split, shape, typing };
})();
