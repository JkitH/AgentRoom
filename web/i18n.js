/* UI labels are authored in Traditional Chinese. English uses a message
   catalog, Simplified Chinese uses phrase and character conversion. */
(function () {
  const P = [["改檔案", "改文件"], ["夥伴", "伙伴"], ["新手教學", "新手教程"], ["深淺色", "深浅色"], ["網頁", "网页"], ["跑了", "运行了"], ["試跑", "试运行"], ["代號", "代号"], ["待核准", "待批准"], ["獨立改檔", "独立改文件"], ["分別核准", "分别批准"], ["改檔", "修改文件"], ["寫入者", "写入者"], ["本輪", "本轮"], ["逐筆詢問", "逐项询问"], ["完整任務", "完整任务"], ["略過核准", "跳过批准"], ["無聊天室核准", "无聊天室批准"], ["直接改檔", "直接修改文件"], ["逐筆拒絕", "逐个拒绝"], ["舊版", "旧版"], ["回傳輸出", "返回输出"], ["執行指令", "执行命令"], ["本機目錄", "本机目录"], ["已允許本輪權限", "已允许本轮权限"], ["工具執行成功", "工具执行成功"], ["工具執行失敗", "工具执行失败"], ["本輪執行", "本轮执行"], ["檔案系統", "文件系统"], ["要求跨回合存取，僅可拒絕", "请求跨轮访问，仅可拒绝"], ["額外權限", "额外权限"], ["完整權限範圍", "完整权限范围"], ["存取權限", "访问权限"], ["允許本輪使用此權限", "允许本轮使用此权限"], ["網路存取涵蓋所有目的地", "网络访问涵盖所有目的地"], ["目前目的地的連線請求", "当前目的地的连接请求"], ["重新詢問", "重新询问"], ["僅限目前這次執行", "仅限本次运行"], ["等待操作核准", "等待操作批准"], ["等待核准", "等待批准"], ["核准", "批准"], ["拒絕", "拒绝"], ["檢視操作內容", "查看操作内容"], ["工作目錄", "工作目录"], ["這次都允許", "本次全部允许"], ["呼叫", "调用"], ["執行檔", "可执行文件"], ["暫存", "临时"], ["純文字", "纯文本"], ["自訂", "自定义"], ["參數", "参数"], ["身分", "身份"], ["獨立改檔", "独立改文件"], ["改檔", "改文件"], ["審查", "审查"], ["衝突", "冲突"], ["放棄", "放弃"], ["唯讀分析", "只读分析"], ["程式碼", "代码"], ["程式檔", "程序文件"], ["金鑰檔", "密钥文件"], ["隱藏檔", "隐藏文件"], ["終端機", "终端"], ["記憶體", "内存"], ["資料夾", "文件夹"], ["剪貼簿", "剪贴板"], ["最佳化", "优化"], ["伺服器", "服务器"], ["單檔", "单个文件"], ["選檔", "选文件"], ["附檔", "附文件"], ["讀檔", "读文件"], ["轉檔", "转格式"], ["筆電", "笔记本"], ["專案", "项目"], ["檔案", "文件"], ["檔名", "文件名"], ["登入", "登录"], ["登出", "退出登录"], ["貼上", "粘贴"], ["複製", "复制"], ["選單", "菜单"], ["回覆", "回复"], ["訊息", "消息"], ["連結", "链接"], ["載入", "加载"], ["建立", "创建"], ["金鑰", "密钥"], ["設定", "设置"], ["連線", "连接"], ["預設", "默认"], ["視窗", "窗口"], ["互動", "交互"], ["程式", "程序"], ["檢視", "查看"], ["搜尋", "搜索"], ["執行", "运行"], ["介面", "界面"], ["支援", "支持"], ["拖曳", "拖拽"], ["網路", "网络"], ["影片", "视频"], ["資訊", "信息"], ["帳號", "账号"], ["滑鼠", "鼠标"], ["匯入", "导入"], ["匯出", "导出"], ["硬碟", "硬盘"], ["列印", "打印"], ["線上", "在线"], ["迴紋針", "回形针"], ["網址列", "地址栏"], ["標題列", "标题栏"], ["儲存", "保存"], ["變數", "变量"], ["相容", "兼容"]];
  const C = {"學":"学","階":"阶","緒":"绪","採":"采","著":"着","淺":"浅","嗎":"吗","馬":"马","變":"变","屬":"属","條":"条","邊":"边","腦":"脑","幾":"几","夥":"伙","審":"审","達":"达","習":"习","歡":"欢","併":"并","產":"产","斷":"断","觀":"观","蓋":"盖","慣":"惯","衝":"冲","暫":"暂","參":"参","純":"纯","陣":"阵","欄":"栏","腳":"脚","盤":"盘","礎":"础","僅":"仅","離":"离","題":"题","並":"并","來":"来","個":"个","們":"们","備":"备","傳":"传","內":"内","兩":"两","別":"别","刪":"删","則":"则","剛":"刚","動":"动","務":"务","協":"协","問":"问","啟":"启","單":"单","圍":"围","圖":"图","執":"执","報":"报","壓":"压","壞":"坏","夾":"夹","實":"实","寫":"写","寬":"宽","專":"专","尋":"寻","對":"对","層":"层","帳":"帐","幫":"帮","後":"后","徑":"径","從":"从","態":"态","應":"应","換":"换","擇":"择","擋":"挡","據":"据","敗":"败","數":"数","時":"时","會":"会","標":"标","樣":"样","機":"机","檔":"档","檢":"检","權":"权","沒":"没","測":"测","準":"准","瀏":"浏","為":"为","狀":"状","現":"现","畫":"画","當":"当","發":"发","確":"确","碼":"码","稱":"称","筆":"笔","範":"范","簡":"简","紀":"纪","約":"约","終":"终","結":"结","絕":"绝","絡":"络","給":"给","統":"统","經":"经","網":"网","線":"线","縮":"缩","繼":"继","續":"续","脈":"脉","與":"与","舊":"旧","處":"处","號":"号","衛":"卫","裝":"装","裡":"里","製":"制","複":"复","見":"见","視":"视","覽":"览","訂":"订","訊":"讯","記":"记","設":"设","試":"试","話":"话","該":"该","認":"认","語":"语","誤":"误","說":"说","誰":"谁","調":"调","請":"请","證":"证","識":"识","讀":"读","讓":"让","費":"费","貼":"贴","資":"资","載":"载","輪":"轮","輸":"输","轉":"转","辦":"办","這":"这","連":"连","進":"进","過":"过","選":"选","還":"还","鈕":"钮","錄":"录","錯":"错","鐘":"钟","鑰":"钥","門":"门","閉":"闭","開":"开","間":"间","閱":"阅","關":"关","際":"际","隨":"随","隱":"隐","電":"电","頁":"页","預":"预","頭":"头","類":"类","顯":"显","驗":"验","驟":"骤","麼":"么","點":"点","無":"无","於":"于","須":"须","額":"额","編":"编","輯":"辑","暱":"昵","強":"强","遠":"远","詳":"详","細":"细","儲":"储","異":"异","齒":"齿","項":"项","負":"负","責":"责","構":"构","獨":"独","憶":"忆","較":"较","嚴":"严","謹":"谨","適":"适","決":"决","側":"侧","懸":"悬","綁":"绑","復":"复","響":"响","組":"组","許":"许","將":"将","長":"长","總":"总","帶":"带","歷":"历","佔":"占","滿":"满","體":"体","議":"议","護":"护"};
  const SKIP = ".body, .bubble, code:not(.ui-label), pre:not(.ui-label), [contenteditable], .proj .n, .att-img, .att-file span, .pend span, .tool span, .sk-desc, .no-i18n, script, style, svg";
  P.unshift(["修改檔案", "修改文件"], ["專案權限", "项目权限"], ["人工核准", "人工批准"], ["自動放行", "自动放行"],
    ["自動允許", "自动允许"], ["核准策略", "批准策略"], ["額外權限", "额外权限"],
    ["管理權限", "管理权限"], ["確認開啟", "确认开启"], ["依專案設定", "依项目设置"],
    ["目前適用的", "目前适用的"], ["日後新增符合條件的", "以后新增符合条件的"], ["也會套用", "也会应用"],
    ["授權", "授权"], ["逐次詢問", "逐次询问"], ["啟用", "启用"],
    ["依每次請求判斷", "按每次请求判断"], ["暫時無法使用", "暂时无法使用"],
    ["送達", "送达"], ["詢問", "询问"], ["變更", "变更"], ["合併", "合并"], ["條件", "条件"]);
  const KEY = "ar.lang";
  P.unshift(["遠端逐筆核准", "远程逐项批准"], ["執行帳號", "执行账号"], ["配對識別", "配对标识"],
    ["寫入者逐一核准", "逐个批准写入者"], ["多人唯讀", "多人只读"], ["衝突修正", "解决冲突"],
    ["只分析遠端專案，不會詢問改檔許可。", "只分析远程项目，不会询问修改文件的许可。"],
    ["同意後會直接修改遠端原專案。", "同意后会直接修改远程原项目。"],
    ["同意後各自修改遠端副本，合併由你決定。", "同意后各自修改远程副本，合并由你决定。"],
    ["會直接修改遠端原專案。只允許這位夥伴本輪改檔，過程中不再逐筆詢問。", "会直接修改远程原项目。只允许这位伙伴本轮修改文件，过程中不再逐项询问。"],
    ["只允許這位夥伴本輪修改遠端副本，過程中不再逐筆詢問。合併由你決定。", "只允许这位伙伴本轮修改远程副本，过程中不再逐项询问。合并由你决定。"],
    ["只有 Antigravity 詢問時才顯示卡片，已允許的操作可能直接改檔。", "只有 Antigravity 询问时才显示卡片，已允许的操作可能直接修改文件。"],
    ["遠端暫存目錄", "远程临时目录"], ["本機專案未同步。指令會在遠端暫存目錄執行，可能修改遠端檔案。", "本机项目未同步。命令会在远程临时目录执行，可能修改远程文件。"],
    ["只有 Hermes 詢問時才顯示卡片，已允許的操作可能直接改檔。", "只有 Hermes 询问时才显示卡片，已允许的操作可能直接修改文件。"],
    ["遠端專案", "远程项目"], ["工具目錄", "工具目录"], ["核對", "核对"], ["暫不支援", "暂不支持"],
    ["決策送達狀態未知", "决策送达状态未知"], ["執行結果未知", "执行结果未知"], ["協議", "协议"]);
  const languages = [
    { id: "zh-TW", tag: "zh-Hant", name: "繁體中文", short: "繁" },
    { id: "zh-CN", tag: "zh-Hans", name: "简体中文", short: "简" },
    { id: "en", tag: "en", name: "English", short: "EN" },
  ];
  const find = id => languages.find(l => l.id === id);
  function systemLanguage() {
    // The Mac app supplies its primary system language before WebKit loads the page.
    const native = find(window.AGENTROOM_SYSTEM_LANGUAGE);
    if (native) return native;
    try {
      const tag = navigator.language || navigator.languages?.[0] || "en";
      const locale = new Intl.Locale(tag.replace(/_/g, "-"));
      if (locale.language === "zh") {
        const script = locale.maximize().script;
        if (script === "Hant") return find("zh-TW");
        if (script === "Hans") return find("zh-CN");
      }
    } catch (e) { /* An unrecognized locale falls back to English. */ }
    return find("en");
  }
  let saved;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  const requested = find(new URLSearchParams(location.search).get("lang"));
  const preference = requested || find(saved);
  let current = preference || systemLanguage();

  function translate(t) {
    if (current.id === "zh-TW" || !t || !/[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]/.test(t)) return t;
    if (current.id === "en") return englishUI(t);
    for (const [a, b] of P) if (t.includes(a)) t = t.split(a).join(b);
    let o = "";
    for (const ch of t) o += C[ch] || ch;
    return o;
  }

  // Keep the original text only for translated nodes. If the app replaces a
  // label, its new value becomes the source for the next language change.
  const originals = new WeakMap();
  const ATTRS = ["title", "placeholder", "aria-label", "alt"];
  function source(node, attr, value) {
    const last = originals.get(node)?.[attr];
    return last && last.rendered === value ? last.original : value;
  }
  function localize(node, attr = "") {
    const value = attr ? node.getAttribute(attr) : node.nodeValue;
    const original = source(node, attr, value);
    const rendered = translate(original);
    if (original !== rendered) {
      if (!originals.has(node)) originals.set(node, {});
      originals.get(node)[attr] = { original, rendered };
    } else if (originals.has(node)) delete originals.get(node)[attr];
    if (value === rendered) return;
    if (attr) node.setAttribute(attr, rendered);
    else node.nodeValue = rendered;
  }
  function walk(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      if (node.parentElement && !node.parentElement.closest(SKIP + ", #pname, input, textarea")) localize(node);
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE || node.closest(SKIP)) return;
    for (const a of ATTRS) if (node.hasAttribute(a)) localize(node, a);
    // Only translate the placeholders and labels on fields, never their contents.
    if (!node.matches("input, textarea")) for (const child of node.childNodes) walk(child);
  }
  const observer = new MutationObserver(records => {
    for (const m of records) {
      if (m.type === "childList") m.addedNodes.forEach(walk);
      else if (m.type === "characterData") walk(m.target);
      else if (!m.target.closest(SKIP)) localize(m.target, m.attributeName);
    }
  });

  function languageButtons(container) {
    const compact = container.id === "setupLanguages";
    for (const l of languages) {
      const button = document.createElement("button");
      button.type = "button";
      button.lang = l.tag;
      button.className = compact ? "btn bare sm no-i18n" : "sp-pill no-i18n";
      button.textContent = compact ? l.short : l.name;
      if (compact) {
        button.dataset.lang = l.id;
        button.setAttribute("aria-label", l.name);
      } else button.dataset.spLang = l.id;
      button.onclick = () => set(l.id);
      container.append(button);
    }
    updateButtons(container);
  }
  function updateButtons(root) {
    for (const b of root.querySelectorAll("button[data-lang]")) b.hidden = b.dataset.lang === current.id;
    for (const b of root.querySelectorAll("[data-sp-lang]")) {
      const active = b.dataset.spLang === current.id;
      b.classList.toggle("on", active);
      b.setAttribute("aria-pressed", active);
    }
  }
  function apply(automatic = false) {
    observer.disconnect();
    document.documentElement.lang = current.tag;
    updateButtons(document);
    walk(document.body);
    if (current.id !== "zh-TW") observer.observe(document.body, {
      subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS
    });
    window.webkit?.messageHandlers?.agentroom?.postMessage({ action: "language", lang: current.id, automatic });
  }
  function remember() {
    try { localStorage.setItem(KEY, current.id); return true; } catch (e) { return false; }
  }
  function set(id) {
    const next = find(id);
    if (!next || next === current) return;
    const previous = current;
    current = next;
    const u = new URL(location.href);
    if (remember()) u.searchParams.delete("lang");
    else u.searchParams.set("lang", id);
    if (u.href !== location.href) {
      try { history.replaceState(history.state, "", u); } catch (e) { /* Keep the in-page choice. */ }
    }
    // Leave the DOM intact so drafts, current step, and active requests survive.
    const compact = document.activeElement?.matches("[data-lang]:focus-visible");
    apply();
    if (compact) document.querySelector(`#setupLanguages [data-lang="${previous.id}"]`)?.focus();
  }
  for (const f of ["alert", "confirm", "prompt"]) {
    const orig = window[f].bind(window);
    window[f] = (msg, ...rest) => orig(translate(msg), ...rest);
  }
  window.I18N = {
    get lang() { return current.id; },
    t: translate, set, languageButtons,
    sourceAttribute: (el, attr) => source(el, attr, el.getAttribute(attr)),
  };
  if (requested) remember();
  languageButtons(document.getElementById("setupLanguages"));
  apply(!preference);
})();
