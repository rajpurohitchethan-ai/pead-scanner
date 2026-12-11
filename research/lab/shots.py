import sys
from playwright.sync_api import sync_playwright
out=sys.argv[1]; w=int(sys.argv[2]) if len(sys.argv)>2 else 390
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={'width':w,'height':1600})
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html'); pg.wait_for_timeout(6000)
    for t in ('screen','radar','trades','sectors'):
        pg.locator(f'[data-tab={t}]').first.click(); pg.wait_for_timeout(1200)
        if t=='radar':
            r=pg.locator('.ledger > *').first
            if r.count(): r.click(); pg.wait_for_timeout(800)
        pg.screenshot(path=f'{out}/{t}.png')
    print('errors',errs)
