from playwright.sync_api import sync_playwright
SD='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':1300}, device_scale_factor=2)
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(5000)
    pg.locator('[data-tab=trades]').first.click(); pg.wait_for_timeout(1000)
    pg.locator('.blotter').scroll_into_view_if_needed(); pg.wait_for_timeout(300)
    pg.locator('.blotter').screenshot(path=SD+'/blotter287.png')
    pg.locator('#t-GROWW').screenshot(path=SD+'/groww287.png')
    print(pg.locator('#t-DCI .smart').all_inner_texts())
    print('errors',errs)
