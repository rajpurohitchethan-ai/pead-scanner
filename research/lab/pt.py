from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':1400})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(6000)
    pg.locator('[data-tab=radar]').first.click(); pg.wait_for_timeout(1000)
    pg.locator('.ledger > *').first.click(); pg.wait_for_timeout(800)
    d=pg.locator('details.pretrade').first
    if d.count():
        d.locator('summary').click(); pg.wait_for_timeout(300); print(d.inner_text()); d.screenshot(path='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/pretrade.png')
    q=pg.locator('.smart').all_inner_texts(); print(q[:4])
    print('errors',errs)
