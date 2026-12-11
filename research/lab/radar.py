import asyncio,sys
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path='/opt/pw-browsers/chromium')
        pg=await b.new_page(viewport={'width':390,'height':1400})
        errs=[]; pg.on('pageerror',lambda e: errs.append(str(e)))
        await pg.goto('http://localhost:8765/index.html?x=1'); await pg.wait_for_timeout(3000)
        await pg.click('button[data-tab=radar]'); await pg.wait_for_timeout(1500)
        await pg.screenshot(path=sys.argv[1]+'/radar.png')
        t=await pg.inner_text('body'); i=t.find('Target 1'); print(t[max(0,i-400):i+700]); print('ERR',errs)
        sw=await pg.evaluate('document.documentElement.scrollWidth'); print('scrollWidth',sw)
        await b.close()
asyncio.run(main())
