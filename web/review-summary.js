"use strict";

// Extract the agent's own statements. Verification comes only from this version's tool records.
function reportedChanges(reply) {
  const results = new Set();
  const zhAction = /^(?:(?:我[們们]?)?已(?:經|经)?\s*)?(?:修[正復复補补改]|解[決决]|新增|增加|加入|加上|[補补]上|改善|[調调]整|[優优]化|更新|移除|[刪删]除|完成|改[寫写用為为成]|整合|[簡简]化|支[援持]|避免|防止|建立|[實实][作現现]|恢[復复]|重[構构]|[統统]一|[讓让])/;
  const enAction = /^(?:(?:I|we)(?:'ve| have)?\s+)?(?:added|fixed|resolved|updated|replaced|removed|changed|improved|enabled|implemented|prevented|created|simplified|restored|moved|made|refactored)\b/i;
  const otherSection = /計畫|计划|建議|建议|待辦|待办|待完成|後續|后续|下一步|未完成|測試|测试|驗證|验证|todo|next steps?|planned|follow.up|tests?|verification/i;
  const future = /未[來来][規规][劃划]|[預预]定工作|待[確确][認认]|[後后][續续][規规][劃划]|\b(?:future (?:plans?|work)|planned work|upcoming|roadmap|proposed changes)\b/i;
  const incomplete = /尚未|未(?:能|完成|[執执]行|[實实][作現现]|做|處理|处理|開始|开始|套用|修正)|還沒|还没|失[敗败](?![時时]|的(?:提示|原因|訊息|信息))|預計|预计|待(?:辦|办|處理|处理|完成|[執执]行|[實实]作)|\b(?:failed|to[ -]?do|not (?:yet|done|implemented|completed|started|executed)|pending|remaining|unfinished|in progress|unimplemented)\b/i;
  const testClaim = /(?:測試|测试|驗證|验证).*(?:過|过|成功)|(?:通過|通过).*(?:測試|测试)|\b(?:pass(?:ed|ing)?|tests?\s+(?:ok|succeeded)|\d+\s+tests?)\b/i;
  let fence = "", skip = false, excludedLevel = 0;
  for (const raw of reply.split(/\r?\n/)) {
    const line = raw.trim();
    const marker = line.match(/^(`{3,}|~{3,})/);
    if (marker) {
      if (!fence) fence = marker[1];
      else if (line.startsWith(fence)) fence = "";
      continue;
    }
    if (fence || !line || /^[>|]/.test(line) || /^(?:\t| {4})/.test(raw)) continue;
    const plain = line.replace(/\*\*|`/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
    const level = plain.match(/^#+/)?.[0].length || 0;
    if (excludedLevel && (!level || level > excludedLevel)) continue;
    const unfinished = incomplete.test(plain) || future.test(plain);
    if (level || /[：:]$/.test(plain) || (plain.length < 32 && unfinished && !/^[-*+•]/.test(plain) && !zhAction.test(plain))) {
      skip = otherSection.test(plain) || unfinished;
      excludedLevel = skip ? level : 0;
      continue;
    }
    if (skip || /^[-*+]\s+\[ \]/.test(plain)) continue;
    const content = plain.replace(/^(?:[-*+•]|\d+[.)、])\s*/, "");
    const checked = /^(?:\[x\]|[✓✔✅])/i.test(content);
    const text = content.replace(/^(?:\[x\]|[✓✔✅])\s*/i, "");
    for (const part of text.split(/(?<=[。！？])|(?<=\.)\s+/)) {
      const item = part.trim();
      if (item.length < 4 || item.length > 160 || /[?？]$/.test(item)) continue;
      if (!zhAction.test(item) && !enAction.test(item) && !(checked && text.startsWith(item))) continue;
      if (incomplete.test(item) || future.test(item) || testClaim.test(item)) continue;
      results.add(item.replace(/[。.]$/, ""));
      if (results.size === 3) return [...results];
    }
  }
  return [...results];
}
