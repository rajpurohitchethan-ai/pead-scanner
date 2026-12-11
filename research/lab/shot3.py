from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':900})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/live.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(7000)
    pg.locator('text=Screener').first.click(); pg.wait_for_timeout(1000)
    pg.locator('.scr-row').first.click(); pg.wait_for_timeout(1000)
    print(pg.locator('.smart').first.inner_text() if pg.locator('.smart').count() else 'no smart line')
    print(pg.locator('.scr-chip').all_inner_texts())
    print('errors',errs)
