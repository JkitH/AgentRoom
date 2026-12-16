/* 繁 → 简: the page is written in Traditional Chinese; when the viewer picks 简体, text the page itself
   shows is converted as it appears (Taiwan terms first, then character by character). What people and agents
   wrote — messages, replies, code, file and project names — is left exactly as written. */
(function () {
  const P = [["改檔案", "改文件"], ["夥伴", "伙伴"], ["新手教學", "新手教程"], ["深淺色", "深浅色"], ["網頁", "网页"], ["跑了", "运行了"], ["試跑", "试运行"], ["代號", "代号"], ["待核准", "待批准"], ["獨立改檔", "独立改文件"], ["分別核准", "分别批准"], ["改檔", "修改文件"], ["寫入者", "写入者"], ["本輪", "本轮"], ["逐筆詢問", "逐项询问"], ["完整任務", "完整任务"], ["略過核准", "跳过批准"], ["無聊天室核准", "无聊天室批准"], ["直接改檔", "直接修改文件"], ["逐筆拒絕", "逐个拒绝"], ["舊版", "旧版"], ["回傳輸出", "返回输出"], ["執行指令", "执行命令"], ["本機目錄", "本机目录"], ["已允許本輪權限", "已允许本轮权限"], ["工具執行成功", "工具执行成功"], ["工具執行失敗", "工具执行失败"], ["本輪執行", "本轮执行"], ["檔案系統", "文件系统"], ["要求跨回合存取，僅可拒絕", "请求跨轮访问，仅可拒绝"], ["額外權限", "额外权限"], ["完整權限範圍", "完整权限范围"], ["存取權限", "访问权限"], ["允許本輪使用此權限", "允许本轮使用此权限"], ["網路存取涵蓋所有目的地", "网络访问涵盖所有目的地"], ["目前目的地的連線請求", "当前目的地的连接请求"], ["重新詢問", "重新询问"], ["僅限目前這次執行", "仅限本次运行"], ["等待操作核准", "等待操作批准"], ["等待核准", "等待批准"], ["核准", "批准"], ["拒絕", "拒绝"], ["檢視操作內容", "查看操作内容"], ["工作目錄", "工作目录"], ["這次都允許", "本次全部允许"], ["呼叫", "调用"], ["執行檔", "可执行文件"], ["暫存", "临时"], ["純文字", "纯文本"], ["自訂", "自定义"], ["參數", "参数"], ["身分", "身份"], ["獨立改檔", "独立改文件"], ["改檔", "改文件"], ["審查", "审查"], ["衝突", "冲突"], ["放棄", "放弃"], ["唯讀分析", "只读分析"], ["程式碼", "代码"], ["程式檔", "程序文件"], ["金鑰檔", "密钥文件"], ["隱藏檔", "隐藏文件"], ["終端機", "终端"], ["記憶體", "内存"], ["資料夾", "文件夹"], ["剪貼簿", "剪贴板"], ["最佳化", "优化"], ["伺服器", "服务器"], ["單檔", "单个文件"], ["選檔", "选文件"], ["附檔", "附文件"], ["讀檔", "读文件"], ["轉檔", "转格式"], ["筆電", "笔记本"], ["專案", "项目"], ["檔案", "文件"], ["檔名", "文件名"], ["登入", "登录"], ["登出", "退出登录"], ["貼上", "粘贴"], ["複製", "复制"], ["選單", "菜单"], ["回覆", "回复"], ["訊息", "消息"], ["連結", "链接"], ["載入", "加载"], ["建立", "创建"], ["金鑰", "密钥"], ["設定", "设置"], ["連線", "连接"], ["預設", "默认"], ["視窗", "窗口"], ["互動", "交互"], ["程式", "程序"], ["檢視", "查看"], ["搜尋", "搜索"], ["執行", "运行"], ["介面", "界面"], ["支援", "支持"], ["拖曳", "拖拽"], ["網路", "网络"], ["影片", "视频"], ["資訊", "信息"], ["帳號", "账号"], ["滑鼠", "鼠标"], ["匯入", "导入"], ["匯出", "导出"], ["硬碟", "硬盘"], ["列印", "打印"], ["線上", "在线"], ["迴紋針", "回形针"], ["網址列", "地址栏"], ["標題列", "标题栏"], ["儲存", "保存"], ["變數", "变量"], ["相容", "兼容"]];
  const C = {"學":"学","階":"阶","緒":"绪","採":"采","著":"着","淺":"浅","嗎":"吗","馬":"马","變":"变","屬":"属","條":"条","邊":"边","腦":"脑","幾":"几","夥":"伙","審":"审","達":"达","習":"习","歡":"欢","併":"并","產":"产","斷":"断","觀":"观","蓋":"盖","慣":"惯","衝":"冲","暫":"暂","參":"参","純":"纯","陣":"阵","欄":"栏","腳":"脚","盤":"盘","礎":"础","僅":"仅","離":"离","題":"题","並":"并","來":"来","個":"个","們":"们","備":"备","傳":"传","內":"内","兩":"两","別":"别","刪":"删","則":"则","剛":"刚","動":"动","務":"务","協":"协","問":"问","啟":"启","單":"单","圍":"围","圖":"图","執":"执","報":"报","壓":"压","壞":"坏","夾":"夹","實":"实","寫":"写","寬":"宽","專":"专","尋":"寻","對":"对","層":"层","帳":"帐","幫":"帮","後":"后","徑":"径","從":"从","態":"态","應":"应","換":"换","擇":"择","擋":"挡","據":"据","敗":"败","數":"数","時":"时","會":"会","標":"标","樣":"样","機":"机","檔":"档","檢":"检","權":"权","沒":"没","測":"测","準":"准","瀏":"浏","為":"为","狀":"状","現":"现","畫":"画","當":"当","發":"发","確":"确","碼":"码","稱":"称","筆":"笔","範":"范","簡":"简","紀":"纪","約":"约","終":"终","結":"结","絕":"绝","絡":"络","給":"给","統":"统","經":"经","網":"网","線":"线","縮":"缩","繼":"继","續":"续","脈":"脉","與":"与","舊":"旧","處":"处","號":"号","衛":"卫","裝":"装","裡":"里","製":"制","複":"复","見":"见","視":"视","覽":"览","訂":"订","訊":"讯","記":"记","設":"设","試":"试","話":"话","該":"该","認":"认","語":"语","誤":"误","說":"说","誰":"谁","調":"调","請":"请","證":"证","識":"识","讀":"读","讓":"让","費":"费","貼":"贴","資":"资","載":"载","輪":"轮","輸":"输","轉":"转","辦":"办","這":"这","連":"连","進":"进","過":"过","選":"选","還":"还","鈕":"钮","錄":"录","錯":"错","鐘":"钟","鑰":"钥","門":"门","閉":"闭","開":"开","間":"间","閱":"阅","關":"关","際":"际","隨":"随","隱":"隐","電":"电","頁":"页","預":"预","頭":"头","類":"类","顯":"显","驗":"验","驟":"骤","麼":"么","點":"点","無":"无","於":"于","須":"须","額":"额","編":"编","輯":"辑","暱":"昵","強":"强","遠":"远","詳":"详","細":"细","儲":"储","異":"异","齒":"齿","項":"项","負":"负","責":"责","構":"构","獨":"独","憶":"忆","較":"较","嚴":"严","謹":"谨","適":"适","決":"决","側":"侧","懸":"悬","綁":"绑","復":"复","響":"响","組":"组","許":"许","將":"将","長":"长","總":"总","帶":"带","歷":"历","佔":"占","滿":"满","體":"体","議":"议","護":"护"};
  const SKIP = ".body, .bubble, code, pre, textarea, input, [contenteditable], #pname, #ppath, .proj .n, .atts, .tool span, .no-i18n";
  const KEY = "ar.lang";
  let lang = "zh-TW";
  try { lang = localStorage.getItem(KEY) || ""; } catch (e) {}
  const q = new URLSearchParams(location.search).get("lang");  // ?lang=zh-CN or ?lang=zh-TW picks and remembers
  if (q === "zh-CN" || q === "zh-TW") { lang = q; try { localStorage.setItem(KEY, q); } catch (e) {} }
  if (!lang) lang = /^zh-(CN|SG|Hans)/i.test(navigator.language || "") ? "zh-CN" : "zh-TW";

  function s(t) {
    if (lang !== "zh-CN" || !t || !/[\u3400-\u9fff]/.test(t)) return t;
    for (const [a, b] of P) if (t.includes(a)) t = t.split(a).join(b);
    let o = "";
    for (const ch of t) o += C[ch] || ch;
    return o;
  }
  const ATTRS = ["title", "placeholder", "aria-label", "alt"];
  function skip(el) { return el && el.closest && el.closest(SKIP); }
  function walk(root) {
    if (lang !== "zh-CN" || !root) return;
    if (root.nodeType === 3) { if (!skip(root.parentElement)) { const v = s(root.nodeValue); if (v !== root.nodeValue) root.nodeValue = v; } return; }
    if (root.nodeType !== 1) return;
    const field = /^(INPUT|TEXTAREA)$/.test(root.tagName);  // what is typed stays as it is; its placeholder is ours
    if (field ? root.closest(".no-i18n") : skip(root)) return;
    for (const a of ATTRS) if (root.hasAttribute(a)) { const v = root.getAttribute(a), w = s(v); if (w !== v) root.setAttribute(a, w); }
    if (!field) for (const c of root.childNodes) walk(c);
  }
  const obs = new MutationObserver((ms) => {
    for (const m of ms) {
      if (m.type === "childList") m.addedNodes.forEach(walk);
      else if (m.type === "characterData") walk(m.target);
      else if (m.type === "attributes") walk(m.target);
    }
  });
  function start() {
    document.documentElement.lang = lang === "zh-CN" ? "zh-Hans" : "zh-Hant";
    const b = document.getElementById("langBtn");
    if (b) {
      b.textContent = lang === "zh-CN" ? "繁" : "简";
      b.title = lang === "zh-CN" ? "切换到繁体中文" : "切換到簡體中文";
      b.onclick = () => window.I18N.set(lang === "zh-CN" ? "zh-TW" : "zh-CN");
    }
    if (lang !== "zh-CN") return;
    walk(document.body);
    obs.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }
  for (const f of ["alert", "confirm", "prompt"]) {
    const orig = window[f].bind(window);
    window[f] = (msg, ...rest) => orig(s(msg), ...rest);
  }
  window.I18N = {
    get lang() { return lang; },
    t: s,
    set(l) {
      try { localStorage.setItem(KEY, l); } catch (e) {}
      const u = new URL(location.href); u.searchParams.delete("lang"); location.replace(u.href);
    },
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
