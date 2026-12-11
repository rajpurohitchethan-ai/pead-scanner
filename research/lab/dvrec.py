from playwright.sync_api import sync_playwright
SD='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':1000}, device_scale_factor=2)
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(5000)
    pg.locator('[data-tab=darvas]').first.click(); pg.wait_for_timeout(1000)
    rec=pg.locator('.dv-rec'); rec.scroll_into_view_if_needed(); rec.screenshot(path=SD+'/dv_record.png')
    print(rec.inner_text()[:600])
    print('errors',errs)
