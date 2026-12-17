"""APEX Accounts にログインし、DB 照合とは別にブラウザーで表示内容を照合する。"""


def verify(url, password, count, evidence_count, screenshot):
    import re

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
                has=page.get_by_role("columnheader", name="調査候補（件）", exact=True)
            )
            expect(kpi.get_by_role("cell", name=str(count), exact=True)).to_be_visible(timeout=45000)
            if evidence_count:
                # APEX の改ページがない MVP の先頭50件を確認。後続ページも順にたどる。
                page.get_by_role("link", name=re.compile(r"^TEST-BURST-")).first.click()
                region = page.locator("#demo-evidence")
                found = []
                while True:
                    ids = region.locator(
                        "table.t-Report-report tbody tr td:nth-child(2)"
                    ).all_text_contents()
                    found.extend(v.strip() for v in ids if v.strip())
                    if len(found) >= evidence_count:
                        break
                    nxt = region.locator("a.t-Report-paginationLink--next, a[rel=next]")
                    if not nxt.count():
                        break
                    first = found[-1] if found else None
                    nxt.first.click()
                    if first:
                        expect(region.get_by_text(first, exact=True)).to_have_count(0)
                if sorted(found) != [f"TEST-BURST-{i:04}" for i in range(evidence_count)]:
                    raise ValueError("APEX の根拠取引 ID と ADB が一致しません")
            else:
                expect(
                    page.locator("#demo-evidence").get_by_text("該当する取引はありません")
                ).to_be_visible()
            page.screenshot(path=str(screenshot), full_page=True)
        finally:
            browser.close()
