"""First launch, characters and appearance in the real page."""
import json
import re
import unittest

from test_project_locations import ProjectService

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as exc:
    if exc.name != "playwright":
        raise
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class CompanionsBrowser(ProjectService):
    def setUp(self):
        super().setUp()
        self.pw = sync_playwright().start()
        self.addCleanup(self.pw.stop)
        self.browser = self.pw.chromium.launch(channel="chrome")
        self.addCleanup(self.browser.close)

    def open(self, **options):
        page = self.browser.new_page(viewport={"width": 1180, "height": 800}, **options)
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.goto(self.url + "/?lang=zh-TW")
        return page

    def first_run(self):
        self.stop_service()
        self.cfg["onboarded"] = False
        self.configure()
        self.start_service()

    def test_first_launch_goes_straight_to_chat_after_choosing_a_folder(self):
        self.first_run()
        page = self.open()
        setup, steps = page.locator("#setup"), page.locator(".step")
        expect(setup).to_be_visible(timeout=30_000)
        expect(steps).to_have_count(2)
        expect(steps.first).to_contain_text("已經準備好了", timeout=30_000)
        expect(steps.last.locator("[data-do=folder]")).to_be_visible()
        expect(steps.last.locator("[data-do=remote]")).to_be_visible()
        page.evaluate("path => window.onNativeFolder(path)", str(self.project))
        expect(setup).to_be_hidden(timeout=10_000)
        expect(page.locator("#pname")).to_have_text("demo")
        page.locator('.pill[data-a="hermes"]').click()
        expect(page.locator("#approvalHint")).to_contain_text("不會先問你")
        page.locator('.pill[data-a="claude"]').click()
        page.locator("#input").fill("ANALYSIS_TEST hello")
        page.locator("#sendBtn").click()
        expect(page.locator(".bubble")).to_have_text("ANALYSIS_TEST hello")
        page.reload()
        expect(page.locator("#pname")).to_have_text("demo", timeout=30_000)
        expect(setup).to_be_hidden()
        self.assertTrue(json.loads((self.data / "config.json").read_text())["onboarded"])
        self.assertEqual(self.errors, [])

    def test_setup_only_requires_one_ready_agent_and_keeps_install_and_login(self):
        self.first_run()
        page = self.open()
        setup = page.locator("#setup")
        expect(setup.locator("[data-do=folder]")).to_be_visible(timeout=30_000)
        page.evaluate("""() => {
            for (const a of agentOrder) allAgents[a].state = "missing";
            selectAgentStatuses(); Setup.draw();
        }""")
        expect(setup.locator(".step-in a").first).to_be_visible()
        expect(setup.locator("[data-do=folder]")).to_be_hidden()
        page.evaluate('allAgents.claude.state = "login"; Setup.draw()')
        expect(setup.locator("[data-login=claude]")).to_be_visible()
        page.evaluate('allAgents.codex.state = "ok"; Setup.draw()')
        expect(setup.locator("summary")).to_contain_text("Codex 已經準備好了")
        expect(setup.locator("[data-do=folder]")).to_be_visible()
        expect(setup.locator("[data-login=claude]")).to_be_hidden()
        setup.locator("summary").click()
        expect(setup.locator("[data-login=claude]")).to_be_visible()
        setup.locator("[data-do=scan]").click()
        expect(setup.locator("summary")).to_contain_text("Claude", timeout=30_000)
        self.assertEqual(self.errors, [])

    def test_first_launch_can_be_skipped_and_replayed(self):
        self.first_run()
        page = self.open()
        page.locator("#setupSkip").click(timeout=30_000)
        expect(page.locator("#empty")).to_be_visible()
        page.reload()
        expect(page.locator("#empty")).to_be_visible(timeout=30_000)
        expect(page.locator("#setup")).to_be_hidden()
        page.locator("#settingsBtn").click()
        page.get_by_role("button", name="重看新手教學").click()
        expect(page.locator("#setup")).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_default_language_uses_primary_locale_until_overridden(self):
        for locale, expected in [("zh-TW", "zh-Hant"), ("zh-HK", "zh-Hant"), ("zh-MO", "zh-Hant"),
                                 ("zh-CN", "zh-Hans"), ("zh-SG", "zh-Hans"),
                                 ("zh-Hant-CN", "zh-Hant"), ("zh-Hans-TW", "zh-Hans"),
                                 ("en-US", "en"), ("ja-JP", "en"), ("fr-TW", "en")]:
            with self.subTest(locale=locale):
                page = self.browser.new_page(locale=locale)
                try:
                    page.goto(self.url)
                    expect(page.locator("html")).to_have_attribute("lang", expected)
                    self.assertIsNone(page.evaluate("localStorage.getItem('ar.lang')"))
                finally:
                    page.close()

        # WebKit may report a different browser locale from the Mac's primary language.
        page = self.browser.new_page(locale="en-US")
        page.add_init_script("window.AGENTROOM_SYSTEM_LANGUAGE = 'zh-CN'")
        page.goto(self.url)
        expect(page.locator("html")).to_have_attribute("lang", "zh-Hans")
        page.evaluate("I18N.set('zh-TW')")
        page.reload()
        expect(page.locator("html")).to_have_attribute("lang", "zh-Hant")
        page.goto(self.url + "/?lang=en")
        expect(page.locator("html")).to_have_attribute("lang", "en")

    def test_english_setup_preserves_step_and_first_message(self):
        self.first_run()
        page = self.open()
        page.set_viewport_size({"width": 460, "height": 620})
        page.locator("body").evaluate("el => el.classList.add('native')")
        setup = page.locator("#setup")
        english = setup.get_by_role("button", name="English")
        expect(english).to_have_text("EN", timeout=30_000)
        english.click()
        expect(page.locator("html")).to_have_attribute("lang", "en")
        expect(page.locator("#setupTitle")).to_have_text("Welcome to AgentRoom")
        expect(setup.locator("summary")).to_contain_text("Ready to work with", timeout=30_000)
        self.assertTrue(page.locator(".win-bar").evaluate("el => el.scrollWidth <= el.clientWidth"))
        expect(setup.locator(".now [data-do=folder]")).to_have_text("Choose a folder")
        page.evaluate("path => window.onNativeFolder(path)", str(self.project))
        expect(setup).to_be_hidden()
        page.set_viewport_size({"width": 1180, "height": 800})
        page.locator("#settingsBtn").click()
        page.locator(".sp-guide").click()
        field = setup.get_by_role("textbox", name="First message")
        field.fill("設定")
        setup.locator('[data-seat="hermes"]').click()
        expect(setup.locator(".risk")).to_be_visible()
        setup.locator('[data-seat="claude"]').click()
        expect(setup.locator(".risk")).to_be_hidden()
        setup.locator("[data-do=change]").click()
        setup.locator("[data-do=keep]").click()
        expect(field).to_have_value("設定")
        setup.get_by_role("button", name="简体中文").click()
        expect(page.locator("html")).to_have_attribute("lang", "zh-Hans")
        expect(setup.locator(".first input")).to_have_value("設定")
        setup.get_by_role("button", name="繁體中文").click()
        expect(page.locator("#setupTitle")).to_have_text("歡迎來到 AgentRoom")
        expect(setup.locator(".now .step-h")).to_contain_text("說第一句話")
        english.click()
        expect(field).to_have_value("設定")
        expect(field).to_have_attribute("placeholder", re.compile("Message .+…"))
        self.assertNotIn("lang=zh-TW", page.url)
        page.reload()
        expect(page.locator("html")).to_have_attribute("lang", "en")
        expect(setup).to_be_hidden()
        self.assertEqual(self.errors, [])

    def test_language_switch_in_settings_keeps_data_and_draft(self):
        folder = self.home / "設定"
        folder.mkdir()
        self.api("projects", {"host": "local", "path": str(folder)})
        page = self.open()
        expect(page.locator("#pname")).to_have_text("設定", timeout=30_000)
        page.locator("#input").fill("送出")
        page.locator("#settingsBtn").click()
        page.locator('[data-sp-jump="sp-look"]').click()
        page.locator('[data-sp-lang="en"]').click()
        expect(page.locator("#settingsTitle")).to_have_text("Settings")
        expect(page.locator('#settingsLanguages [aria-pressed="true"]')).to_have_text("English")
        expect(page.locator("#sp-look")).to_contain_text("Language")
        expect(page.locator("#input")).to_have_attribute("aria-label", "Message")
        expect(page.locator("#input")).to_have_value("送出")
        expect(page.locator("#pname")).to_have_text("設定")
        expect(page.locator(".hello")).to_have_text("What would you like to do in 設定 today?")
        expect(page.locator("#sendBtn")).to_have_text("Send")
        page.locator('[data-sp-lang="zh-CN"]').click()
        expect(page.locator("#settingsTitle")).to_have_text("设置")
        expect(page.locator("#input")).to_have_value("送出")
        page.locator('[data-sp-lang="zh-TW"]').click()
        expect(page.locator("#settingsTitle")).to_have_text("設定")
        expect(page.locator("#sendBtn")).to_have_text("送出")
        page.goto(self.url + "/?lang=en")
        expect(page.locator("#settingsBtn")).to_have_text("Settings", timeout=30_000)
        page.goto(self.url)
        expect(page.locator("html")).to_have_attribute("lang", "en")
        self.assertEqual(self.errors, [])

    def test_reply_language_follows_the_interface_in_a_resumed_chat(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        page = self.open()
        page.locator('[data-a="codex"]').click()
        for lang, text in [("zh-TW", "先看一下"), ("en", "What could we improve?"), ("zh-CN", "继续")]:
            with self.subTest(lang=lang):
                page.evaluate("lang => I18N.set(lang)", lang)
                page.locator("#input").fill(text)
                with page.expect_response(f"{self.url}/api/projects/{pid}/send") as sent:
                    page.locator("#sendBtn").click()
                self.assertEqual(sent.value.json()["message"]["text"], text)
                self.assertNotIn("error", self.wait_done(pid))
                expect(page.locator(".live")).to_have_count(0)
                request = json.loads(self.cli.with_suffix(".turn-args").read_text())
                self.assertEqual(request["method"], "thread/start" if lang == "zh-TW" else "thread/resume")
                prompt = request["turn"]["input"][0]["text"]
                self.assertEqual("Use English for progress updates and the final reply" in prompt, lang == "en")
                self.assertEqual("使用者的語言回覆" in prompt, lang != "en")
        self.assertEqual(self.errors, [])

    def test_four_settings_groups_keep_every_section_on_mobile(self):
        self.api("projects", {"host": "local", "path": str(self.project)})
        page = self.open()
        page.locator("#settingsBtn").click(timeout=30_000)
        page.set_viewport_size({"width": 390, "height": 844})
        nav = page.locator(".sp-nav button")
        expect(nav).to_have_text(["夥伴", "對話與權限", "外觀與語言", "連線與系統"])
        for group, sections in [(0, ["sp-agents"]), (1, ["sp-policy", "sp-behavior"]),
                                (3, ["sp-machines", "sp-system"]), (2, ["sp-look"])]:
            nav.nth(group).click()
            expect(nav.nth(group)).to_have_attribute("aria-current", "true")
            for section in sections:
                expect(page.locator("#" + section)).to_be_visible()
            self.assertTrue(page.locator(".sp-nav").evaluate("el => el.scrollWidth <= el.clientWidth"))
        page.locator("#spReduceMotion").check()
        self.assertTrue(page.evaluate("calm()"))
        page.locator("#spCharacters").click()
        expect(page.locator(".face-sec .faces")).to_be_visible()
        for target in ("sp-custom", "sp-hermes", "sp-agents"):
            page.locator(f'.sp-agent-nav [aria-controls="{target}"]').click()
            expect(page.locator("#" + target)).to_be_visible()
            expect(nav.first).to_have_attribute("aria-current", "true")
        page.set_viewport_size({"width": 320, "height": 568})
        page.evaluate("I18N.set('en')")
        expect(nav.last).to_have_text("Connections & system")
        self.assertTrue(nav.evaluate_all("items => items.every(el => el.scrollWidth <= el.clientWidth)"))
        page.reload()
        expect(page.locator("html")).to_have_class(re.compile("reduce-motion"))
        self.assertEqual(self.errors, [])

    def test_character_change_shows_everywhere_and_taken_ones_are_locked(self):
        self.api("projects", {"host": "local", "path": str(self.project)})
        page = self.open()
        pill = page.locator('.pill[data-a="claude"] svg')
        expect(pill).to_have_class("ch ch-claude is-ok", timeout=30_000)
        page.locator("#settingsBtn").click()
        faces = page.locator('[data-faces="claude"]')
        expect(faces).to_be_hidden()
        expect(page.locator('#sp-agent-claude .pop-st')).to_be_visible()
        expect(page.locator('[data-sp-model="claude"]').first).to_be_visible()
        page.locator(".face-sec summary").click()
        expect(faces.locator('[data-face="codex"]')).to_be_disabled()
        faces.locator('[data-face="iris"]').click()
        expect(faces.locator('[data-face="iris"]')).to_have_attribute("aria-checked", "true")
        expect(pill).to_have_class("ch ch-iris is-ok")
        page.locator('[data-cast="codex"]').click()
        faces = page.locator('[data-faces="codex"]')
        expect(faces).to_be_hidden()
        page.locator(".face-sec summary").click()
        expect(faces.locator('[data-face="iris"]')).to_be_disabled()
        expect(faces.locator('[data-face="claude"]')).to_be_enabled()
        self.assertEqual(self.errors, [])

    def test_a_fifth_companion_is_awake_and_clear_of_the_mode_button(self):
        self.stop_service()
        self.cfg["custom_agents"] = [{"id": "cli-helper", "enabled": True, "name": "小幫手",
                                      "command": "/bin/echo", "args": [], "output": "text"}]
        self.configure()
        self.start_service()
        self.api("projects", {"host": "local", "path": str(self.project)})
        page = self.open()
        pill = page.locator('.pill[data-a="cli-helper"]')
        expect(pill.locator("svg")).to_have_class(re.compile("is-ok"), timeout=30_000)
        for width in (1180, 760, 390):
            page.set_viewport_size({"width": width, "height": 820})
            name, mode = pill.locator(".nm").bounding_box(), page.locator("#modeBtn").bounding_box()
            apart = (name["x"] + name["width"] <= mode["x"] + 1 or mode["x"] + mode["width"] <= name["x"] + 1
                     or name["y"] + name["height"] <= mode["y"] + 1 or mode["y"] + mode["height"] <= name["y"] + 1)
            self.assertTrue(apart, (width, name, mode))
        self.assertEqual(self.errors, [])

    def test_home_shows_new_chat_only_with_history_and_keeps_the_mode_choices(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        page = self.open()
        mode, reset = page.locator("#modeBtn"), page.locator("#resetBtn")
        expect(mode).to_have_text("多人協作", timeout=30_000)
        expect(reset).to_be_hidden()
        expect(page.locator("#previewBtn")).to_be_visible()
        expect(page.locator("#agentStatus button")).to_have_text(["設定"])
        expect(page.locator("#approvalHint")).to_contain_text("一律詢問")
        mode.click()
        expect(page.locator("#modeMenu [data-mode] b")).to_have_text(["一起討論", "分工合作", "各做一版"])
        expect(page.locator("#modeMenu [aria-checked=true]")).to_have_count(0)
        page.keyboard.press("Escape")
        page.locator("#input").fill("draft")
        expect(mode).to_have_text("一位回答")
        page.locator("#input").fill("")
        expect(mode).to_have_text("多人協作")
        self.send(pid, "Hello")
        self.wait_done(pid)
        expect(reset).to_be_visible(timeout=15_000)
        page.reload()
        expect(reset).to_be_visible(timeout=30_000)
        page.once("dialog", lambda d: d.dismiss())
        reset.click()
        expect(reset).to_be_visible()
        page.once("dialog", lambda d: d.accept())
        reset.click()
        expect(page.locator(".hello")).to_be_visible()
        expect(reset).to_be_hidden()
        self.assertEqual(self.api(f"projects/{pid}/messages")["messages"], [])
        self.assertEqual(self.errors, [])

    def test_more_menu_keeps_attachments_skills_and_keyboard_access(self):
        self.api("projects", {"host": "local", "path": str(self.project)})
        page = self.open()
        more, menu = page.locator("#composerMore"), page.locator("#composerMenu")
        expect(more).to_be_visible(timeout=30_000)
        more.click()
        expect(page.locator("#attachBtn")).to_be_focused()
        expect(page.locator("#quotaOption")).to_be_hidden()
        page.keyboard.press("ArrowUp")
        expect(page.locator("#notesBtn")).to_be_focused()
        page.keyboard.press("ArrowUp")
        expect(page.locator("#skillsBtn")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#skillsBox")).to_be_visible()
        expect(menu).to_be_hidden()
        page.keyboard.press("Escape")
        expect(more).to_be_focused()
        page.locator("#input").fill("/")
        expect(page.locator("#slashMenu")).to_be_visible(timeout=15_000)
        page.keyboard.press("Escape")
        page.locator("#input").fill("keep this draft")
        for width, height in ((390, 844), (320, 568)):
            page.set_viewport_size({"width": width, "height": height})
            more.click()
            expect(menu).to_be_visible()
            expect(page.locator("#quotaOption")).to_be_visible()
            self.assertTrue(menu.evaluate("""el => {
                const r = el.getBoundingClientRect();
                return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight;
            }"""))
            page.keyboard.press("Escape")
            expect(more).to_be_focused()
        more.click()
        page.locator("#input").click()
        expect(menu).to_be_hidden()
        expect(more).to_have_attribute("aria-expanded", "false")
        more.click()
        with page.expect_file_chooser() as chooser:
            page.locator("#attachBtn").click()
        chooser.value.set_files({"name": "sample.txt", "mimeType": "text/plain", "buffer": b"hello"})
        expect(menu).to_be_hidden()
        expect(page.locator("#pending .pend")).to_contain_text("sample.txt")
        expect(page.locator("#input")).to_have_value("keep this draft")
        self.assertEqual(self.errors, [])

    def test_skills_still_open_before_a_folder_is_selected(self):
        page = self.open()
        expect(page.locator("#empty")).to_be_visible(timeout=30_000)
        page.locator("#settingsBtn").click()
        page.locator(".sp-skills").click()
        expect(page.locator("#skillsBox")).to_be_visible()
        page.locator('#skillsBox [data-tab="list"]').click()
        expect(page.locator('#skillsBox [data-pane="list"]')).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".sp-skills")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator('#skillsBox [data-tab="list"]')).to_be_focused()
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        expect(page.locator("#settingsPage")).to_be_hidden()
        self.assertEqual(self.errors, [])

    def test_appearance_follows_the_system_until_switched(self):
        self.api("projects", {"host": "local", "path": str(self.project)})
        page = self.open(color_scheme="dark")
        root = page.locator("html")
        expect(root).to_have_attribute("data-theme", "dark")
        page.emulate_media(color_scheme="light")
        expect(root).to_have_attribute("data-theme", "light")
        page.locator("#settingsBtn").click(timeout=30_000)
        page.locator('[data-sp-jump="sp-look"]').click()
        page.locator('[data-look="dark"]').click()
        expect(page.locator("#spFollow")).not_to_be_checked()
        expect(root).to_have_attribute("data-theme", "dark")
        page.reload()
        expect(root).to_have_attribute("data-theme", "dark")
        page.locator("#settingsBtn").click(timeout=30_000)
        page.locator('[data-sp-jump="sp-look"]').click()
        page.locator("#spFollow").check()
        expect(root).to_have_attribute("data-theme", "light")
        page.keyboard.press("Control+Shift+l")
        expect(root).to_have_attribute("data-theme", "dark")
        expect(page.locator("#spFollow")).not_to_be_checked()
        page.keyboard.press("Escape")
        page.keyboard.press("Meta+Shift+l")
        expect(root).to_have_attribute("data-theme", "light")
        self.assertEqual(self.errors, [])

    def test_streamed_words_go_beside_the_character_not_into_it(self):
        pid = self.api("projects", {"host": "local", "path": str(self.project)})["project"]["id"]
        page = self.open()
        expect(page.locator(".hello")).to_be_visible(timeout=30_000)
        self.api(f"agents/refresh?pid={pid}", {})  # Returns once both are known to be ready.
        self.api(f"projects/{pid}/send", {"agents": ["claude", "hermes"], "mode": "analysis", "text": "ANALYSIS_TEST"})
        live = page.locator(".live").first
        expect(live.locator(".said > .body")).to_contain_text("Claude started", timeout=20_000)
        expect(live.locator(".av svg .p, .av svg image").first).to_be_attached()
        expect(live.locator(".av svg p")).to_have_count(0)
        (self.project / "release").touch()
        self.assertEqual(self.errors, [])

    def test_warning_beside_the_send_button_never_moves_the_desk(self):
        self.api("projects", {"host": "local", "path": str(self.project)})
        page = self.open()
        expect(page.locator(".hello")).to_be_visible(timeout=30_000)
        hint = page.locator("#approvalHint")
        places = set()
        for size in ({"width": 1180, "height": 800}, {"width": 390, "height": 844}):
            page.set_viewport_size(size)
            for agent in ("claude", "hermes", "gemini", "codex"):
                page.evaluate("a => pick(a)", agent)
                if agent == "hermes":
                    expect(hint).to_contain_text("不會先問你")
                places.add((size["width"], *page.evaluate(
                    "['.bench', '.box', '#ideas'].map(q => Math.round(document.querySelector(q).getBoundingClientRect().top))")))
        self.assertEqual(len(places), 2, places)
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
