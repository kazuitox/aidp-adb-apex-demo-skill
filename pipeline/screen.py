"""APEX Accounts にログインし、DB 照合とは別にブラウザーで表示内容を照合する。"""


def verify(url, password, details, screenshot):
    count = len(details)

    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as engine:
        browser = engine.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded")
            page.locator("#P9999_USERNAME").fill("DEMO_VIEWER")
            page.locator("#P9999_PASSWORD").fill(password)
            page.get_by_role("button", name="Sign In").click()
            kpi = page.locator("table").filter(
                has=page.get_by_role("columnheader", name="要確認対象（件）", exact=True)
            )
            expect(kpi.locator("tbody tr td:first-child").first).to_have_text(str(count), timeout=45000)
            region = page.locator("#demo-evidence")
            if details:
                for key, detail in details.items():
                    page.get_by_role("link", name=key, exact=True).click()
                    cells = region.locator("table.t-Report-report tbody tr td:nth-child(2)")
                    expect(cells).to_have_text([detail])
            else:
                expect(region.get_by_text("該当する対象はありません")).to_be_visible()
            page.screenshot(path=str(screenshot), full_page=True)
        finally:
            browser.close()
