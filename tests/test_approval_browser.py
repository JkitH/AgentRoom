"""Approval cards through the real HTTP/SSE service and a deterministic stdio peer."""
from pathlib import Path
import re
import shutil
import time
import unittest

from test_project_locations import ProjectService
from test_hermes_approvals import setup_hermes

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class ApprovalBrowser(ProjectService):
    def test_legacy_handoff_shows_route_and_stops_before_launch(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "claude", "allow_handoff": True, "text": "HANDOFF_LEGACY_TEST"})
            card = page.locator(".approval")
            expect(card.locator(".approval-place")).to_contain_text("Claude 交給它的工作", timeout=20_000)
            expect(card.locator(".approval-preview")).to_contain_text("Please inspect the checkout.")
            expect(page.locator("#approvalHint")).to_contain_text("接手前會先問你")
            expect(card.locator(".approval-scope")).to_contain_text("不會再問你")
            page.get_by_role("button", name="停止整條交接").click()
            expect(page.locator(".approval-log")).to_contain_text("已取消")
            self.assertTrue(self.wait_done(pid)["stopped"])
            self.assertFalse((self.project / "legacy-started").exists())
            browser.close()

    def test_independent_writer_cards_and_mobile_navigation(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(base + "repository", {})
        self.api(f"agents/refresh?pid={pid}", {})
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            expect(page.locator('[data-a="claude"]')).to_have_attribute("aria-pressed", "true")
            page.locator("#modeBtn").click()
            page.locator(".worktree-toggle").click()
            expect(page.locator("#approvalHint")).to_contain_text("每位動手前都會先問你")
            page.locator("#input").fill("@claude @codex WORKTREE_TEST HOLD_WRITER <img src=x onerror=window.injected=true>")
            page.locator("#sendBtn").click()
            queue = page.locator("#approvalQueue")
            expect(queue.locator("button")).to_have_count(2, timeout=20_000)
            cards = self.pending_writers(pid, ["claude", "codex"])
            page.reload()
            expect(queue.locator("button")).to_have_count(2, timeout=30_000)
            expect(page.locator("#sendBtn")).to_have_text("在等你決定")
            expect(page.locator("#input")).to_have_attribute("placeholder", "Claude、Codex 在等你決定…")
            self.assertFalse(page.evaluate("!!window.injected"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            for agent, decision in [("codex", "allow_run"), ("claude", "deny")]:
                card = cards[agent]
                queue.locator(f'button[data-run="{card["run_id"]}"]').click()
                panel = page.locator(f'.approval[data-approval="{card["approval_id"]}"]')
                expect(panel).to_be_focused()
                # A late review response or SSE sync redraws the room while
                # the user is inspecting a different writer's pending card.
                page.evaluate("render()")
                expect(panel).to_be_focused()
                expect(panel).to_contain_text("想開始改自己的那一版")
                expect(panel).to_contain_text("從哪裡開始")
                expect(panel).to_contain_text(card["cwd"])
                expect(panel.locator("[data-decision]")).to_have_count(2)
                panel.locator(f'[data-decision="{decision}"]').click()
                expect(panel).to_have_count(0)
                if agent == "codex":
                    expect(queue.locator("button")).to_have_count(1)
                    expect(page.locator("#sendBtn")).to_have_text("改檔中")
                    expect(page.locator("#input")).to_have_attribute("placeholder", "Codex 正在忙…")
                    (self.root / "release").touch()
                    expect(page.locator(".review")).to_contain_text("codex.txt", timeout=20_000)
                    expect(page.locator("#sendBtn")).to_have_text("在等你決定")
            expect(queue).to_be_hidden()
            self.wait_done(pid)
            expect(page.locator(".approval-log[data-status=denied]")).to_have_count(1)
            expect(page.locator(".review")).to_have_count(1)
            browser.close()

    def test_snapshot_preview_isolated_and_test_count_matches_this_version(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(base + "repository", {})
        self.api(f"agents/refresh?pid={pid}", {})
        agents = ["claude", "codex"]
        sent = self.api(base + "send", {"mode": "worktree", "agents": agents,
                                       "text": "WORKTREE_TEST REVIEW_PAGE REVIEW_EVIDENCE"})
        self.allow_writers(pid, agents)
        self.wait_done(pid)
        rid = sent["message"]["worktrees"]["codex"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844})
            attempts = []
            page.route("https://example.invalid/**", lambda r: (attempts.append(r.request.url), r.abort()))
            page.goto(self.url + "/?lang=zh-TW")
            card = page.locator(f'.review[data-review="{rid}"]')
            expect(card.locator(".review-check")).to_have_text("9 項測試通過", timeout=30_000)
            expect(card.locator(".review-summary li")).to_have_text(["修正結帳時的重複扣款", "新增付款確認提示"])
            full = card.locator('[data-part="reply"]')
            expect(full.locator(".body")).to_be_hidden()
            full.locator("summary").click()
            expect(full.locator(".body")).to_contain_text("99 項測試通過")
            expect(full.locator(".body")).to_contain_text("新增退款頁面")
            full.locator("summary").click()
            card.locator('[data-decision="preview"]').click()
            frame = card.frame_locator(".snapshot-frame")
            expect(frame.locator("h1")).to_have_text("Review only", timeout=30_000)
            expect(frame.locator("h1")).to_have_css("color", "rgb(10, 20, 30)")
            expect(frame.locator("a[href], script, meta[http-equiv=refresh]")).to_have_count(0)
            expect(card.locator("iframe")).to_have_attribute("sandbox", "")
            snippet = card.locator('[data-part="snippet"]')
            snippet.locator("summary").click()
            expect(snippet.locator("pre")).to_contain_text("<h1>Review only</h1>")
            self.assertFalse((self.project / "page.html").exists())
            card.locator("[data-preview-file]").select_option(label="note.md")
            expect(frame.locator("h3")).to_have_text("Summary", timeout=30_000)
            page.evaluate("I18N.set('en')")
            expect(card.locator(".review-check")).to_have_text("9 tests passed")
            expect(card.locator(".review-summary b")).to_have_text("Reported changes")
            expect(card.locator(".review-summary li").last).to_have_text("新增付款確認提示")
            self.assertEqual(attempts, [])
            browser.close()

    def test_review_after_a_late_edit_keeps_old_results_only_in_the_log(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        self.api(f"projects/{pid}/repository", {})
        self.api(f"agents/refresh?pid={pid}", {})
        agents = ["claude", "codex"]
        sent = self.api(f"projects/{pid}/send", {"mode":"worktree", "agents":agents,
                        "text":"WORKTREE_TEST REVIEW_PAGE REVIEW_EVIDENCE EDIT_AFTER_TEST"})
        self.allow_writers(pid, agents)
        self.wait_done(pid)
        rid = sent["message"]["worktrees"]["codex"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.goto(self.url + "/?lang=zh-TW")
            card = page.locator(f'.review[data-review="{rid}"]')
            expect(card.locator(".review-check")).to_have_text("改檔後尚未驗證", timeout=30_000)
            card.locator('[data-part="log"] summary').click()
            expect(card.locator('[data-part="log"]')).to_contain_text("改檔前")
            expect(card.locator('[data-part="log"]')).to_contain_text("9 項測試通過")
            page.evaluate("I18N.set('en')")
            expect(card.locator(".review-check")).to_have_text("Not verified since the last edit")
            browser.close()

    def test_review_preview_and_evidence_follow_the_approved_version(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        base = f"projects/{pid}/"
        self.api(base + "repository", {})
        self.api(f"agents/refresh?pid={pid}", {})
        agents = ["claude", "codex"]
        sent = self.api(base + "send", {"mode": "worktree", "agents": agents, "text": "WORKTREE_TEST REVIEW_EVIDENCE"})
        self.allow_writers(pid, agents)
        self.wait_done(pid)
        ids = sent["message"]["worktrees"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844})
            reads, errors = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: reads.append(r.url) if "/reviews/" in r.url and "path=" in r.url else None)
            page.goto(self.url + "/?lang=zh-TW")
            a, b = [page.locator(f'.review[data-review="{ids[k]}"]') for k in agents]
            expect(b.locator('[data-decision="merge"]')).to_be_enabled(timeout=30_000)
            expect(a.locator(".review-check")).to_have_text("尚未驗證")
            expect(b.locator(".review-check")).to_have_text("測試指令成功")
            expect(b.locator(".review-files")).to_be_hidden()
            self.assertEqual(reads, [])
            expect(b.locator(".review-summary li")).to_have_text("已新增 codex.txt")
            examples = page.evaluate(r"""id => {
                const m = msgs.find(m => m.review?.id === id);
                function summary(reply, commit=m.review.commit, extra={}) {
                    const el = document.createElement("div");
                    el.innerHTML = reviewHTML(id, m.agent, {...m, ...extra, review:{...m.review, commit}}, "", reply);
                    if (el.querySelector(".review-summary img")) throw Error("Unescaped summary");
                    return [...el.querySelectorAll(".review-summary li")].map(x => x.textContent.trim());
                }
                return [
                    summary("## Changes\n- Fixed duplicate billing.\n- Updated cart.\n- Added help.\n- Created files."),
                    summary("```js\nAdded fake\n```\n- [ ] Fixed item. Updated help\n- ✅ All 99 tests pass\n## Next steps\n- Added tracking"),
                    summary("已修改訂單\n- 新增說明", "older"),
                    summary("Updated an old version.", undefined, {stopped:true}),
                    summary("修复登录问题。新增安全提示。"),
                    summary("## 已完成\n- 已調整首頁文字。\n## 尚未執行\n### 付款\n- 新增退款按鈕"),
                    summary("## 待處理\n- 修正付款流程\n## 已完成\n- 新增登入說明\n- 新增退款功能（未實作）"),
                    summary("## Not implemented\n- Added payments\n## Changes\n- Fixed sign-in."),
                    summary("## 已完成\n- 修正登入失敗時的提示\n## 未來規劃\n- 新增訂單頁"),
                    summary("预定工作\n- 新增退款按钮\n## 已完成\n- 修复登录失败时的提示"),
                    summary("## Future work\n### Cart\n- Added checkout.\n## Updates\n- Fixed billing."),
                    summary("## 預定工作\n- 新增訂單頁\n## 待確認\n- 新增身份驗證"),
                    summary("Added <img src=x onerror=alert(1)>")
                ];
            }""", ids["codex"])
            self.assertEqual(examples, [
                ["Fixed duplicate billing", "Updated cart", "Added help"],
                ["已新增 codex.txt"], ["已新增 codex.txt"], ["已新增 codex.txt"],
                ["修复登录问题", "新增安全提示"], ["已調整首頁文字"], ["新增登入說明"],
                ["Fixed sign-in"], ["修正登入失敗時的提示"], ["修复登录失败时的提示"],
                ["Fixed billing"], ["已新增 codex.txt"], ["Added <img src=x onerror=alert(1)>"]])
            # Neither the reply nor a stale, incomplete or failing command can establish success.
            states = page.evaluate("""id => {
                const m = msgs.find(m => m.review?.id === id);
                const result = (commit, test_runs) => {
                    const html = reviewHTML(id, m.agent, {...m, review: {...m.review, commit}, test_runs},
                        "", "12 tests passed");
                    const el = document.createElement("div");
                    el.innerHTML = html;
                    return el.querySelector(".review-check").textContent;
                };
                return [result("older", m.test_runs), result(m.review.commit, [{runner: "pytest"}]),
                    result(m.review.commit, [...m.test_runs, {runner: "pytest", exit_code: 1}])];
            }""", ids["codex"])
            self.assertEqual(states, ["尚未驗證", "尚未驗證", "測試指令失敗"])
            b.locator('[data-decision="preview"]').click()
            expect(b.locator(".review-preview pre")).to_have_text("codex")
            expect(b.locator(".review-patch")).to_be_hidden()
            self.assertFalse((self.project / "codex.txt").exists())
            b.locator('[data-part="diff"] summary').click()
            expect(b.locator(".review-patch")).to_contain_text("+codex")
            b.locator('[data-part="log"] summary').click()
            page.evaluate("render()")
            expect(b.locator('[data-part="log"] code').first).to_contain_text("python3 -m pytest · exit 0")
            self.assertEqual(len(reads), 1)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            b.locator('[data-decision="merge"]').click()
            expect(b.locator("header")).to_contain_text("已採用", timeout=20_000)
            self.assertEqual((self.project / "codex.txt").read_text(), "codex")
            a.locator('[data-decision="discard"]').click()
            a.locator('[data-part="backup"] summary').click()
            expect(a.locator('[data-part="backup"] code')).to_contain_text("git branch")
            self.assertFalse((self.project / "claude.txt").exists())
            page.reload()
            expect(a.locator("header")).to_contain_text("沒有採用", timeout=30_000)
            expect(b.locator(".review-check")).to_have_text("測試指令成功")
            self.assertEqual(errors, [])
            browser.close()

    def test_antigravity_batch_previews_every_edit_on_one_card(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        (self.project / "d4-mode").write_text("multi-edit")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "gemini", "text": "check"})
            card = page.locator(".approval")
            expect(card.locator("h3")).to_contain_text("sample.txt", timeout=20_000)
            expect(card.locator(".was-now pre")).to_have_text(["demo", "done", "<remove>"])
            expect(card.locator(".was-now small")).to_have_text(["原本", "改成", "會刪掉"])
            card.locator('[data-decision="allow_once"]').click()
            self.assertEqual(self.wait_done(pid)["text"], "done")
            browser.close()

    def test_antigravity_command_on_mobile_after_reload(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        (self.project / "d4-mode").write_text("deny")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-CN")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "gemini", "text": "check"})
            card = page.locator(".approval")
            expect(card.locator("h3")).to_contain_text("Antigravity", timeout=20_000)
            aid = card.get_attribute("data-approval")
            page.reload()
            expect(card).to_have_attribute("data-approval", aid, timeout=30_000)
            expect(card.locator(".approval-preview")).to_contain_text("繁體檔名")
            expect(card.locator(".approval-cwd code")).to_have_text([str(self.project / "sub"), str(self.project)])
            self.assertFalse(page.evaluate("!!window.injected"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            card.get_by_role("button", name="拒绝").click()
            expect(page.locator(".approval-log")).to_contain_text("已拒绝")
            self.assertEqual(self.wait_done(pid)["approvals"][0]["tool_outcome"], "declined")
            browser.close()

    def test_hermes_docker_instance_and_mapped_path_after_reload(self):
        pid = setup_hermes(self)
        (self.project / "d3-mode").write_text("restricted")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            desktop = browser.new_page()
            mobile = browser.new_page(viewport={"width":390, "height":844}, is_mobile=True)
            desktop.goto(self.url + "/?lang=zh-TW")
            expect(desktop.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"hermes", "instance":"box", "text":"check"})
            card = desktop.locator(".approval")
            expect(card.locator("h3")).to_contain_text("小紫")
            expect(card.locator(".approval-cwd code")).to_have_text(["小紫 · Docker · hermes:box", "/workspace", str(self.project)])
            mobile.goto(self.url + "/?lang=zh-CN")
            mobile.reload()
            copy = mobile.locator(".approval")
            expect(copy).to_have_attribute("data-approval", card.get_attribute("data-approval"), timeout=30_000)
            expect(copy.locator(".approval-preview")).to_contain_text("<img src=x")
            expect(copy.locator(".approval-preview")).to_contain_text("繁體檔名")
            expect(copy).to_contain_text("这台电脑上的文件夹")
            expect(copy.locator("[data-decision]")).to_have_count(2)
            self.assertFalse(mobile.evaluate("!!window.injected"))
            self.assertTrue(mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            copy.get_by_role("button", name="拒绝").click()
            expect(desktop.locator(".approval-log")).to_contain_text("已拒絕")
            self.assertEqual(self.wait_done(pid)["approvals"][0]["status"], "denied")
            browser.close()

    def open_scenario(self, scenario):
        binary = self.root / "approval-cli"
        shutil.copyfile(Path(__file__).with_name("approval_cli.py"), binary)
        binary.chmod(0o700)
        self.cfg["agents"]["claude"]["bin"] = str(binary)
        self.configure()
        (self.project / "scenario").write_text(scenario)
        return self.api("projects", {"host":"local", "path":str(self.project)})["project"]["id"]

    def test_mobile_decision_syncs_tabs_and_preserves_literal_input(self):
        pid = self.open_scenario("browser")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            desktop = browser.new_page()
            mobile = browser.new_page(viewport={"width":390, "height":844}, is_mobile=True)
            desktop.goto(self.url + "/?lang=zh-TW")
            expect(desktop.locator("#pname")).to_have_text("demo", timeout=30_000)
            # Observe the first paint even if a slow test runner polls after the guard has expired.
            desktop.evaluate("""() => {
                const watch = new MutationObserver(() => {
                    const buttons = document.querySelectorAll(".approval [data-decision]");
                    if (!buttons.length) return;
                    window.initiallyHeld = [...buttons].every(b => b.disabled);
                    watch.disconnect();
                });
                watch.observe(document.querySelector("#msgs"), {childList: true, subtree: true});
            }""")
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"test"})
            card = desktop.locator(".approval")
            expect(card).to_be_visible()
            self.assertTrue(desktop.evaluate("window.initiallyHeld"))
            expect(card.locator("[data-decision]").first).to_be_enabled()
            aid = card.get_attribute("data-approval")
            mobile.goto(self.url + "/?lang=zh-CN")
            mobile.reload()
            copy = mobile.locator(".approval")
            expect(copy).to_have_attribute("data-approval", aid, timeout=30_000)
            # What will be written is in sight without opening anything.
            text = copy.locator(".now pre")
            expect(text).to_contain_text("<img src=x")
            expect(text).to_contain_text("繁體檔名")
            self.assertFalse(mobile.evaluate("!!window.injected"))
            self.assertTrue(mobile.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            expect(copy.locator("[data-decision]")).to_have_count(3)
            copy.get_by_role("button", name="拒绝").click()
            expect(desktop.locator(".approval-log")).to_contain_text("已拒絕")
            self.assertEqual(self.wait_done(pid)["approvals"][0]["status"], "denied")
            self.assertFalse((self.project / "file-1").exists())
            browser.close()

    def answer(self, pid, decision, seen):
        """Answer the next card nobody has answered yet."""
        for _ in range(400):
            for run in self.api(f"projects/{pid}/messages")["runs"]:
                for card in run["approvals"]:
                    if card["status"] == "pending" and card["approval_id"] not in seen:
                        seen.add(card["approval_id"])
                        return self.api(f'projects/{pid}/runs/{card["run_id"]}/approvals/{card["approval_id"]}',
                                        {"decision": decision})
            time.sleep(.025)
        self.fail("No pending request")

    def test_everything_on_the_way_is_one_line_showing_the_newest(self):
        pid, seen = self.open_scenario("mixed"), set()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1180, "height": 820})
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "claude", "text": "test"})
            live = page.locator(".m.live")
            cards, line = live.locator(".approval"), live.locator(".thought")
            # An answer goes into the one line, which shows only the newest. The next card waits below it.
            self.answer(pid, "allow_once", seen)
            expect(cards.last.locator("h3")).to_contain_text("file-2", timeout=20_000)
            expect(line.locator("summary")).to_have_text(re.compile(r"^思考\s*你同意了 1 件$"))
            expect(line).not_to_have_attribute("open", re.compile(".*"))
            expect(live.locator(".live-approvals .approval-log")).to_have_count(0)
            self.answer(pid, "allow_once", seen)
            expect(line.locator("summary")).to_have_text(re.compile(r"^思考\s*你同意了 2 件$"), timeout=20_000)
            expect(cards).to_have_count(1)
            self.assertTrue(page.evaluate("""() => {
                const line = document.querySelector('.m.live .thought'), card = document.querySelector('.m.live .approval');
                return !!(line.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING);
            }"""))
            # It opens by hand, and stays open for the one reading it while more comes in.
            line.locator("summary").click()
            expect(line.locator(".approval-log").nth(1)).to_be_visible()
            self.answer(pid, "deny", seen)
            expect(line.locator(".approval-log")).to_have_count(3, timeout=20_000)
            expect(line.locator(".approval-log").nth(2)).to_contain_text("已拒絕")
            expect(line.locator(".approval-log").nth(2)).to_be_visible()
            expect(cards).to_have_count(1)
            self.answer(pid, "allow_once", seen)
            self.wait_done(pid)
            reply = page.locator(".m.agent").last
            expect(reply.locator(".thought > summary")).to_have_text(re.compile(r"^思考\s*你同意了 3 件，拒絕了 1 件$"), timeout=15_000)
            expect(reply.locator(".approval-log")).to_have_count(4)
            expect(reply.locator(".approval-log").first).to_be_hidden()
            page.goto(self.url + "/?lang=en")
            expect(page.locator(".m.agent").last.locator(".thought > summary")).to_have_text(
                re.compile(r"^Thinking\s*Allowed by you: 3, Denied: 1$"), timeout=30_000)
            browser.close()

    def test_antigravity_steps_without_names_show_one_count(self):
        pid, seen = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"], set()
        (self.project / "d4-mode").write_text("grant")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1180, "height": 820})
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent": "gemini", "text": "check"})
            live = page.locator(".m.live")
            expect(live.locator(".approval")).to_be_visible(timeout=20_000)
            # Its newest step doesn't say which command, so the line counts them. Nothing below repeats 跑.
            line = live.locator(".thought > summary")
            expect(line).to_have_text(re.compile(r"^思考\s*跑了 1 個指令$"))
            expect(live.locator(".tool")).to_have_count(0)
            # "Allow this run" also covers the file it writes next.
            self.answer(pid, "allow_run", seen)
            expect(live.locator(".approval h3")).to_contain_text("想使用一個工具", timeout=20_000)
            expect(line).to_have_text(re.compile(r"^思考\s*你同意了 2 件$"))
            self.answer(pid, "deny", seen)
            self.assertEqual([a["decision_source"] for a in self.wait_done(pid)["approvals"]], ["manual", "run", "manual"])
            # Done: its words on the way are the line; the steps and answers wait inside.
            reply = page.locator(".m.agent").last
            expect(reply.locator(".thought > summary")).to_have_text(re.compile(r"^思考\s*Please ignore this progress message$"), timeout=15_000)
            expect(reply.locator(".tools-sum")).to_have_text("跑了 1 個指令")
            expect(reply.locator(".tool")).to_have_count(0)
            expect(reply.locator(".approval-log")).to_have_count(3)
            # A step that names its command shows it in the line; steps that name things open into rows.
            self.assertIn("npm test", page.evaluate("processLine('', [{name: 'Bash', detail: 'npm test'}], [], 'step')"))
            self.assertEqual(page.evaluate("(stepsHTML([{name: 'Bash', detail: 'ls'}, {name: 'Read', detail: ''}]).match(/class=\"tool\"/g) || []).length"), 2)
            # Words a step leaves behind came before it; words written after an answer, then left behind, are the newest.
            self.assertEqual(page.evaluate("""() => {
                const r = {text: "", tools: [], approvals: [], thought_end: 0}, seen = [];
                const line = () => processLine(r.text.slice(0, charsEnd(r.text, r.thought_end)), r.tools, r.approvals.filter(settled), r.latest);
                takeStep(r, {type: "delta", text: "先寫檔。", thought_end: 0});
                takeStep(r, {type: "tool", tool: {name: "Write", detail: "a.txt"}, thought_end: 4}); seen.push(r.latest);
                takeApproval(r, {approval: {approval_id: "1", status: "pending"}, thought_end: 4});
                takeApproval(r, {approval: {approval_id: "1", status: "allowed"}, thought_end: 4}); seen.push(r.latest);
                takeStep(r, {type: "delta", text: "\\n\\n寫好了。", thought_end: 4}); seen.push(r.latest);
                takeStep(r, {type: "delta", text: "\\n\\n接著跑測試。", thought_end: 10}); seen.push(r.latest, line().includes("寫好了。"));
                return seen;
            }"""), ["step", "answer", "answer", "note", True])
            # When another reply starts, the server sends every live run again: this one still shows its newest.
            self.assertEqual(page.evaluate("""() => {
                const saved = runs, step = {name: "Bash", detail: "npm test"};
                runs = [{run_id: "r1", text: "", thought_end: 0, tools: [step], approvals: [], latest: "step"}];
                const same = liveRuns([{run_id: "r1", text: "", thought_end: 0, tools: [step], approvals: []}])[0].latest;
                const missed = liveRuns([{run_id: "r1", text: "後來的話", thought_end: 4, tools: [step], approvals: []}])[0].latest;
                runs = saved;
                return [same, missed ?? null];
            }"""), ["step", None])
            # Answers in a row that would read the same are one line with a count.
            lines = page.evaluate("""() => {
                const a = (id, status) => ({approval_id: id, status, decision: "allow_run", decision_source: "run", operation_type: "bash", tool_outcome: "completed"});
                const box = document.createElement("div");
                box.innerHTML = answersHTML([a("1", "allowed"), a("2", "allowed"), a("3", "allowed"), a("4", "denied")]);
                return [...box.querySelectorAll(".approval-log")].map((l) => l.textContent);
            }""")
            self.assertEqual(len(lines), 2)
            self.assertTrue(lines[0].endswith("×3"), lines)
            for language, steps in (("en", "Commands: 1"), ("zh-CN", "运行了 1 个指令")):
                page.goto(self.url + "/?lang=" + language)
                expect(page.locator(".m.agent").last.locator(".tools-sum")).to_have_text(steps, timeout=30_000)
            browser.close()

    def test_mcp_and_unknown_tool_cards_show_identity_and_parameters(self):
        pid = self.open_scenario("tool_cards")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.goto(self.url + "/?lang=zh-TW")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"claude", "text":"test"})
            for name in ("mcp__docs__read_file", "mcp__docs__archive_file", "Lookup"):
                card = page.locator(".approval").filter(has_text=name)
                expect(card.locator(".approval-preview")).to_have_text(f"{name} file_path: shared.txt label: A & B", timeout=20_000)
                card.get_by_role("button", name="拒絕").click()
                expect(card).to_have_count(0)  # The other cards hold for a second once this one is answered.
            self.assertEqual([a["status"] for a in self.wait_done(pid)["approvals"]], ["denied"] * 3)
            browser.close()

    def test_codex_patch_and_network_scopes(self):
        (self.project / "d2-mode").write_text("cards")
        pid = self.api("projects", {"host":"local", "path":str(self.project)})["project"]["id"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width":390, "height":844}, is_mobile=True)
            page.goto(self.url + "/?lang=zh-CN")
            expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
            self.api(f"projects/{pid}/send", {"agent":"codex", "text":"check"})
            card = page.locator(".approval")
            expect(card).to_contain_text("Codex", timeout=20_000)
            expect(card.locator("h3")).to_contain_text("想改 2 个文件")
            files = card.locator("details:not(.approval-more)")
            expect(files.locator("summary code")).to_have_text(["report", "other"])
            expect(files.locator("pre")).to_have_text(["+<p>測試 & demo</p>"] * 2)
            expect(files.first.locator("pre")).to_be_visible()  # the first one is already open
            files.last.locator("summary").click()
            expect(files.last.locator("pre")).to_be_visible()
            card.locator('[data-decision="deny"]').click()
            expect(card).to_contain_text("可以连到任何网站")
            expect(card.locator("h3")).to_contain_text("想多要一些权限")
            expect(card.locator("[data-decision]")).to_have_count(2)
            expect(card.locator('[data-decision="allow_permissions"]')).to_have_text("这次先给它")
            card.locator('[data-decision="deny"]').click()
            expect(card).to_contain_text("http · localhost · 8000")
            expect(card.locator('[data-decision="allow_run"]')).to_have_count(0)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            card.locator('[data-decision="deny"]').click()
            expect(card.locator(".approval-preview")).to_have_text("echo " + "long-preview-" * 35 + "end")
            # Long text starts short and says that there is more.
            short = card.locator(".approval-preview").bounding_box()["height"]
            card.get_by_role("button", name="看全部").click()
            self.assertGreater(card.locator(".approval-preview").bounding_box()["height"], short)
            card.locator('[data-decision="deny"]').click()
            msg = self.wait_done(pid)
            self.assertEqual([a["status"] for a in msg["approvals"]], ["denied"] * 4)
            self.assertEqual(msg["approvals"][0]["tool_outcome"], "declined")
            self.assertTrue(all(not (self.project / path).exists() for path in ("report", "other")))
            browser.close()
