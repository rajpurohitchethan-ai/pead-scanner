from playwright.sync_api import sync_playwright
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={'width': 390, 'height': 900}, device_scale_factor=1)
    errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.on('console', lambda m: errs.append('console ' + m.text) if m.type == 'error' else None)
    pg.route('**/fonts.googleapis.com/**', lambda r: r.fulfill(status=200, body=''))
    pg.route('**/fonts.gstatic.com/**', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html')
    pg.wait_for_timeout(6000)
    body = pg.inner_text('body')
    print('page version line:', [l for l in body.split('\n') if '2.9.' in l][:2])
    print('Edge mentions on first view:', body.count('Edge'))
    tabs = pg.eval_on_selector_all('[data-tab]', 'els => els.map(e => e.dataset.tab)')
    print('tabs', tabs)
    for t in tabs:
        try:
            pg.locator(f'[data-tab="{t}"]').first.click()
            pg.wait_for_timeout(900)
            txt = pg.inner_text('body')
            print(t, 'Edge count', txt.count('Edge'), '| edge lines', [l[:140] for l in txt.split('\n') if l.startswith('Edge')][:3])
        except Exception as e:
            print(t, 'click failed', type(e).__name__)
    # Screener chip
    try:
        pg.locator('[data-tab="screen"]').first.click(); pg.wait_for_timeout(800)
        chip = pg.locator('text=Edge 2+').first
        print('chip present', chip.count())
        chip.click(); pg.wait_for_timeout(800)
        rows = pg.locator('table tbody tr').count()
        print('screener rows after Edge 2+', rows)
    except Exception as e:
        print('screener check failed', e)
    pg.screenshot(path=SD + '/edge_screen.png', full_page=False)
    print('errs', errs[:10])
    b.close()
