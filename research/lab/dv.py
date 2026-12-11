from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':1700})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(6000)
    pg.locator('[data-tab=darvas]').first.click(); pg.wait_for_timeout(1200)
    pg.screenshot(path='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/darvas.png')
    print(pg.locator('#view').inner_text()[:900]); print('errors',errs)
