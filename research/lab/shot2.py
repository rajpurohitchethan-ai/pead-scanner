from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':390,'height':900})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/live.json', lambda r: r.fulfill(status=404, body=''))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(7000)
    for name in ('Sectors','Screener','Scorecard'):
        t=pg.get_by_role('tab', name=name)
        if t.count()==0: t=pg.locator(f'text={name}').first
        t.first.click(); pg.wait_for_timeout(1200)
        print(name, pg.locator('main').first.inner_text()[:400].replace('\n',' | ') if pg.locator('main').count() else pg.inner_text('body')[:300])
    pg.locator('text=Sectors').first.click(); pg.wait_for_timeout(800)
    pg.locator('.heatmap').first.screenshot(path='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/heatmap.png')
    print('errors',errs)
