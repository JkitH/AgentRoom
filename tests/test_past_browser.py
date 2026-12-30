"""Looking for an old conversation, carrying on with it, and writing down what to remember."""
from urllib.parse import quote

from test_assign import BROWSER, sync_playwright
from test_live_plan_browser import RoomBrowser as Browser

if sync_playwright:
    from playwright.sync_api import expect


@BROWSER
class PastBrowser(Browser):
    def talk(self, text):
        (self.project / "d2-mode").write_text("work")
        (self.project / "d2-items").write_text("[]")
        self.api(self.base + "send", {"agent": "codex", "text": text})
        return self.wait_done(self.pid, 15)

    def test_find_an_old_chat_and_carry_on(self):
        self.talk("首頁的標題改大一點")
        self.open()
        box = self.page.locator("#pastBox")
        expect(self.page.locator("#pastBtn")).to_be_hidden()  # nothing was put away yet
        self.page.once("dialog", lambda d: d.accept())
        self.page.locator("#resetBtn").click()
        expect(self.page.locator("#pastBtn")).to_be_visible()
        expect(self.page.locator("#msgs .bubble")).to_have_count(0)
        self.talk("<b>付款</b> 頁面壞了")
        self.page.locator("#pastBtn").click()
        expect(self.page.locator("#pastFind")).to_be_focused()
        expect(box.locator("li")).to_have_count(1)
        expect(box.locator("li")).to_contain_text("Codex")

        def search(text):
            with self.page.expect_response(self.url + "/api/" + self.base + "past?q=" + quote(text), timeout=20_000) as response:
                self.page.locator("#pastFind").fill(text)
            self.assertEqual(response.value.status, 200)

        search("付款")
        expect(box.locator(".none")).to_have_text("找不到，換個字試試。")
        search("標題")
        expect(box.locator("li mark")).to_have_text("標題")
        box.locator("li button").click()
        expect(box.locator(".bubble")).to_have_text("首頁的標題改大一點")
        expect(box.locator(".said > .body")).to_have_text("finished")
        self.page.keyboard.press("Escape")  # back to the list first
        expect(box.locator("li button")).to_be_focused()
        box.locator("li button").click()
        self.page.locator("#pastGo").click()
        expect(box).to_be_hidden()
        expect(self.page.locator("#msgs .bubble")).to_have_text("首頁的標題改大一點")
        expect(self.page.locator("#toast")).to_have_text("換回來了。剛才那段也收進「以前的對話」。")
        self.page.locator("#pastBtn").click()
        expect(box.locator("li b")).to_have_text("<b>付款</b> 頁面壞了")
        self.page.keyboard.press("Escape")
        expect(box).to_be_hidden()
        self.talk("再大一點")
        expect(self.page.locator("#msgs .bubble")).to_have_count(2)

    def test_things_to_remember(self):
        self.open()
        box, text = self.page.locator("#notesBox"), self.page.locator("#notesText")
        def show():
            self.page.locator("#composerMore").click()
            self.page.locator("#notesBtn").click()
            expect(text).to_be_focused()
        show()
        text.fill("密碼是 hunter2222")
        self.page.locator("#notesSave").click()
        expect(self.page.locator("#notesWhy")).to_have_text("看起來有密碼或金鑰，請拿掉再存。")
        text.fill("用繁體中文\n\n不要動 old")
        self.page.locator("#notesSave").click()
        expect(box).to_be_hidden()
        kept = self.api(self.base + "notes")
        self.assertEqual(kept["notes"], ["用繁體中文", "不要動 old"])
        show()
        expect(text).to_have_value("用繁體中文\n不要動 old")
        # Someone wrote another one from a phone meanwhile. Neither is lost.
        self.api(self.base + "notes", {"notes": kept["notes"] + ["手機寫的"], "revision": kept["revision"]})
        text.fill("用繁體中文\n這裡寫的")
        self.page.locator("#notesSave").click()
        expect(text).to_have_value("用繁體中文\n這裡寫的\n不要動 old\n手機寫的")
        self.page.locator("#notesSave").click()
        expect(box).to_be_hidden()
        self.assertEqual(len(self.api(self.base + "notes")["notes"]), 4)
        self.open("en")
        show()
        expect(box.locator("h2")).to_have_text("Things to remember")
        self.page.once("dialog", lambda d: d.dismiss())
        text.fill("")
        self.page.keyboard.press("Escape")
        expect(box).to_be_visible()
        box.get_by_role("button", name="Cancel").click()
        expect(box).to_be_hidden()
