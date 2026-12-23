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


def admin_check(url, password):
    """管理画面へのログインのみ。遷移先に管理者パスワードを送らない。"""
    from urllib.parse import urlsplit
    from playwright.sync_api import sync_playwright

    origin = urlsplit(url)
    if origin.scheme != "https" or not origin.hostname or origin.username or "/ords" not in origin.path:
        raise ValueError("ADB の管理画面 URL を確認できません")
    with sync_playwright() as engine:
        browser = engine.chromium.launch()
        try:
            page = browser.new_page()
            page.route("**/*", lambda route: route.continue_() if
                       urlsplit(route.request.url)[:2] == origin[:2] else route.abort())
            page.goto(url.split("/ords")[0] + "/ords/apex_admin")
            if urlsplit(page.url)[:2] != origin[:2]:
                raise ValueError("管理画面の接続先変更を検出しました")
            page.get_by_label("Username", exact=True).fill("ADMIN")
            page.locator('input[type="password"]:visible').fill(password)
            page.get_by_role("button", name="Sign In").click()
            page.get_by_text("Create Workspace", exact=True).first.wait_for()
        finally:
            browser.close()


def check_guide(page, plan):
    """同じページで質問の順番と表示結果を検査。実サービスの操作は行わない。"""
    from playwright.sync_api import expect

    buttons = page.get_by_role("button")
    expect(buttons).to_have_count(len(plan["steps"]))
    for index, step in enumerate(plan["steps"]):
        button = buttons.nth(index)
        expect(button).to_have_text(step["question"])
        button.click()
        detail = button.locator("..").locator("div").first
        expect(detail).to_be_visible()
        for term in step["expect"]:
            expect(detail).to_contain_text(str(term))
        expect(detail).to_contain_text("模擬一致")
