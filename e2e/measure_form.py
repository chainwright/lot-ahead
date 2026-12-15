"""Browser check: the "Got a jacket that fits you?" form stays up while she types the three lines.
Before the fix the 3 s poll hid it after the first number (a slow typist could never enter length and sleeve).
Run: SELLER_TOKEN=x python3 -m lotahead.server shows/demo.json 8091 &  then  python3 e2e/measure_form.py
Needs Python Playwright and Chrome. Exit 1 on failure."""
import sys
from playwright.sync_api import sync_playwright
B="http://127.0.0.1:8091"
with sync_playwright() as p:
    b=p.chromium.launch(channel="chrome",headless=True)
    pg=b.new_context(viewport={"width":390,"height":844},is_mobile=True,has_touch=True).new_page()
    pg.goto(B+"/"); pg.wait_for_timeout(2500)
    pg.click("article[data-lot=lot1] button.heart"); pg.wait_for_timeout(1000)
    pg.click("#sample"); pg.wait_for_timeout(1500)
    pg.click("article[data-lot=lot2] button.heart"); pg.wait_for_timeout(8000)
    vis=lambda: pg.evaluate("(()=>{const u=document.querySelector('#usual-ask');return !!u && !u.hidden && !!u.offsetParent})()")
    for i in range(40):
        if vis(): break
        pg.wait_for_timeout(2000)
    print("form visible before:",vis(), "after", i*2, "s")
    if not pg.evaluate("document.querySelector('#usual-ask details').open"): pg.click("#usual-ask summary")
    pg.locator('#usual-ask input[data-mine="pit to pit"]').type("21",delay=120)
    pg.wait_for_timeout(7000)
    still=vis(); print("form visible 7s after first number:",still)
    if not still: sys.exit(1)
    pg.locator('#usual-ask input[data-mine="length"]').type("25",delay=120)
    pg.locator('#usual-ask input[data-mine="sleeve"]').type("24",delay=120)
    pg.click("#usual-ask .ua-done"); pg.wait_for_timeout(4000)
    print("form visible after Compare:",vis())
    t=pg.evaluate("document.querySelector('#pieces').innerText")
    tags=[x for x in ("Longer on you","Fits like yours","Short sleeves") if x in t]
    print(tags)
    b.close()
    ok = tags and True
    sys.exit(0 if ok else 1)
