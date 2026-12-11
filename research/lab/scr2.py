from playwright.sync_api import sync_playwright
SD='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':900}, device_scale_factor=2)
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(6000)
    pg.locator('[data-tab=screen]').first.click(); pg.wait_for_timeout(800)
    print(pg.locator('select[data-scrsel=sec] option').all_inner_texts()[:10])
    pg.select_option('select[data-scrsel=sec]', 'Textiles'); pg.wait_for_timeout(1200)
    print('errs now', errs); print(pg.locator('.scr-pick').inner_text()[:200]); print(pg.locator('.scr-secnote').inner_text(timeout=3000))
    pg.locator('.scr-pick').scroll_into_view_if_needed()
    pg.screenshot(path=SD+'/scr_strength.png')
    print('errors',errs)
