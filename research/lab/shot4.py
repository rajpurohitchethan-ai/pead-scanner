from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':900})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/live.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(7000)
    pg.locator('[data-tab=watch]').first.click(); pg.wait_for_timeout(1200)
    el=pg.locator('.prewatch')
    print(el.first.inner_text()[:900] if el.count() else 'no prewatch')
    print('errors',errs)
