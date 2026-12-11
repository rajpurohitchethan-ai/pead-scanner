from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b=p.chromium.launch(); ctx=b.new_context(viewport={'width':390,'height':1200}, accept_downloads=True); pg=ctx.new_page()
    errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
    pg.route('**/page-more.json', lambda r: r.fulfill(status=404, body=''))
    pg.goto('http://localhost:8765/index.html')
    pg.evaluate("""()=>{for (const [k,v] of Object.entries({GROWW:750,SEJALLTD:83,BHAGERIA:422,HCLTECH:114,PREMIERPOL:500,ORIENTELEC:300,TIPSMUSIC:207})) localStorage.setItem('qty:'+k, v)}""")
    pg.reload(); pg.wait_for_timeout(6000)
    pg.locator('[data-tab=trades]').first.click(); pg.wait_for_timeout(1200)
    m=pg.locator('.money').first; print(m.inner_text()); m.screenshot(path='/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/money.png')
    with pg.expect_download() as dl: pg.locator('[data-act=export-trades]').click()
    path=dl.value.path(); print(open(path,encoding='utf-8-sig').read()[:1500])
    print('errors',errs)
