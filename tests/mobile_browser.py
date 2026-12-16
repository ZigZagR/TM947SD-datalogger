"""Teste opcional via Playwright e Edge em rede de loopback."""
from pathlib import Path

from playwright.sync_api import sync_playwright

from tests.test_mobile import publish
from tm947sd.mobile import MobileServer


def run():
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="msedge", headless=True)
        server = MobileServer("127.0.0.1")
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            publish(server)
            page.goto(server.url)
            page.locator("article").first.wait_for(timeout=6000)
            assert page.locator("article").count() == 4
            assert page.get_by_text("52,4 °C", exact=True).count() == 1
            assert page.get_by_text("Muito quente", exact=True).count() == 1
            assert page.get_by_text("Lote A-012", exact=True).count() == 1
            assert page.get_by_text("Sem sensor", exact=True).count() == 1
            assert page.locator("article svg.chart").count() == 3
            colors = page.locator("article .band").evaluate_all(
                "items => items.map(el => getComputedStyle(el).color)")
            assert len(set(colors)) == 4
            assert "#" not in page.url
            for w in (320, 390, 768):
                page.set_viewport_size({"width": w, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                if w == 390:
                    Path("build").mkdir(exist_ok=True)
                    page.screenshot(path="build/mobile-preview.png", full_page=True)
            server.latest = (0, b"")
            page.get_by_text("Sem conexão").wait_for(timeout=6000)
            assert not page.locator("article").count()
            assert not errors, errors
            print("OK: 320, 390, 768 px, quatro canais e perda de conexão")
        finally:
            browser.close()
            server.close()


if __name__ == "__main__":
    run()
