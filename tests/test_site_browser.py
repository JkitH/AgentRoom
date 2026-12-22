"""Exercise the static download page without downloading or installing the app."""
from pathlib import Path
import unittest

from test_companions_browser import sync_playwright


@unittest.skipUnless(sync_playwright, "Browser tests require Python Playwright and Google Chrome")
class SiteBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel="chrome")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(reduced_motion="reduce", viewport={"width": 390, "height": 844})
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        site = Path(__file__).resolve().parents[1] / "site" / "index.html"
        self.page.goto(site.as_uri() + "?lang=zh")

    def test_downloads_and_approval_demo_in_both_languages(self):
        page = self.page
        for language, label, guide, verdict in [
            ("zh-Hant", "下載 Mac 版", "README.zh-TW.md", "下一則訊息"),
            ("en", "Download for Mac", "README.md", "next message"),
        ]:
            self.assertEqual(page.locator("html").get_attribute("lang"), language)
            for section in (".hero", "#start"):
                link = page.locator(section).get_by_role("link", name=label)
                self.assertEqual(link.get_attribute("href"),
                                 "https://github.com/JkitH/AgentRoom/releases/latest/download/AgentRoom-universal.dmg")
            self.assertTrue(page.locator("#readme").get_attribute("href").endswith("/" + guide))
            page.locator('[data-v="run"]').click()
            self.assertIn(verdict, page.locator("#verdict").inner_text())
            page.locator("#again").click()
            page.locator("#lang").click()
        self.assertFalse(self.errors)

    def test_switching_language_keeps_modes_aligned_and_characters_visible(self):
        page = self.page

        def check_highlight():
            page.wait_for_function("""() => {
                const tab = document.querySelector('.seg [aria-selected="true"]').getBoundingClientRect();
                const knob = document.querySelector('.seg .knob').getBoundingClientRect();
                return Math.abs(tab.left - knob.left) <= 1 && Math.abs(tab.width - knob.width) <= 1;
            }""")

        for width in (320, 521, 1280):
            page.set_viewport_size({"width": width, "height": 844})
            check_highlight()
            for mode in ("make", "look"):
                selected = page.locator(f'.seg [data-mode="{mode}"]')
                selected.click()
                for _ in range(2):
                    page.locator("#lang").click()
                    self.assertEqual(selected.get_attribute("aria-selected"), "true")
                    check_highlight()
                    self.assertTrue(page.locator(".seat .say p").evaluate_all(
                        "bubbles => bubbles.length === 4 && bubbles.every(p => p.scrollWidth <= p.clientWidth + 1)"))
            self.assertTrue(page.locator(".pal .face").evaluate_all(
                "faces => faces.length === 10 && faces.every(f => getComputedStyle(f).overflow === 'visible')"))
        self.assertFalse(self.errors)
