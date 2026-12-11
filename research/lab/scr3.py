from playwright.sync_api import sync_playwright
SD='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':900}, device_scale_factor=2)
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e))); pg.on('console', lambda m: errs.append('console '+m.text) if m.type=='error' else None)
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(5000)
    pg.locator('[data-tab=screen]').first.click(); pg.wait_for_timeout(800)
    pg.select_option('select[data-scrsel=sec]', 'Textiles'); pg.wait_for_timeout(800)
    print('value', pg.locator('select[data-scrsel=sec]').input_value(), 'ind', pg.locator('select[data-scrsel=ind]').count())
    print(pg.locator('.scr-secnote').count()); print(pg.evaluate("document.querySelector('.scr-pick').parentElement.innerHTML.slice(0,200)")); print(pg.evaluate("(document.querySelector('.scr-pick').nextElementSibling||{}).outerHTML.slice(0,900)"))
    print('errs', errs)
