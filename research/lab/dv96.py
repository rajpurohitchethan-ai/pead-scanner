from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':844}, device_scale_factor=2)
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e))); pg.on('console', lambda m: errs.append(m.text) if m.type=='error' else None)
    pg.route('**/fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body='')); pg.route('**/fonts.gstatic.com/**', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8796/index.html'); pg.wait_for_timeout(5000)
    pg.locator('[data-tab="darvas"]').first.click(); pg.wait_for_timeout(1500)
    pg.screenshot(path='dv96_a.png'); pg.evaluate('window.scrollBy(0,800)'); pg.wait_for_timeout(300); pg.screenshot(path='dv96_b.png')
    pg.evaluate('window.scrollBy(0,800)'); pg.wait_for_timeout(300); pg.screenshot(path='dv96_c.png')
    print('errs',errs)
    b.close()
