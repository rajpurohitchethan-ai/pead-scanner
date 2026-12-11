from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':900})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/live.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html#trades'); pg.wait_for_timeout(6000)
    for t in pg.locator('text=My trades').all()[:1]: t.click()
    pg.wait_for_timeout(1500)
    print('errors',errs)
    for sel in ('.heat','.journal'):
        el=pg.locator(sel).first
        print(sel, el.count(), el.inner_text()[:600] if el.count() else '')
    pg.locator('.heat').first.screenshot(path='../heat.png'); pg.locator('.journal').first.screenshot(path='../journal.png')
