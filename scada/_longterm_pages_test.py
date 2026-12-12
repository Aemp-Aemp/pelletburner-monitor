"""The Long term cards on /home -> History (1.1.0) in a real browser (headless Chromium, Playwright): the three cards
draw in English and Danish, light and dark, on a desktop (1366 px) and a phone (390 px), with a full made-up data set
and with 5 weeks of data (a new monitor; also before the normal winter is fetched). Checks: no console errors, every
card shows its chart or its plain "not yet" line and its list, no "NaN" / "undefined" / {placeholder} on the page,
nothing wider than the phone, the switches and the month click work, the earlier-years form in Settings saves.
The page is the real program replaying synthetic data (scada/_synth.py); /api/longterm is a made-up answer
(_synth.longterm_demo). Nothing is sent anywhere: every request that is not a GET to the replay is blocked (the
earlier-years form's save is answered here, made up).

    py scada/_longterm_pages_test.py            the checks
    py scada/_longterm_pages_test.py --shots D  also save a picture of each card into folder D

Skips (exit 0, line "SKIP") when Playwright is not installed in this Python."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _synth

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("SKIP: Playwright is not installed (pip install playwright; playwright install chromium)")
    sys.exit(0)

FAILED = 0
PORT = 8817


def shot(pg, sel, path):
    """A picture of one card (once more if the page drew the tab again just then: it does so every minute)."""
    for _ in range(3):
        try:
            return pg.locator(sel).screenshot(path=path)
        except Exception:
            pg.wait_for_timeout(500)
SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
VIEWS = {"desktop": {"width": 1366, "height": 900}, "phone": {"width": 390, "height": 844}}
DATA = {k: _synth.longterm_demo(k) for k in ("full", "weeks5", "weeks5_nonormal")}
CARDS = ("ltPel", "ltHouse", "ltBurn")


def check(name, cond):
    global FAILED
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    FAILED += 0 if cond else 1


LOOK = """()=>{const ids=["ltPel","ltHouse","ltBurn"], c=ids.map(i=>document.getElementById(i));
  const txt=c.map(e=>e?e.innerText.trim():"");
  return {txt, svg:c.map(e=>e?e.querySelectorAll("svg.lt-chart").length:0), empty:c.map(e=>e?e.querySelectorAll(".lt-empty").length:0),
    list:c.map(e=>e?e.querySelectorAll(".lt-list li").length:0), head:c.map(e=>((e&&e.querySelector(".lt-head"))||{}).textContent||""),
    wide:document.documentElement.scrollWidth>window.innerWidth+1,
    out:c.some(e=>e&&[...e.querySelectorAll("*")].some(x=>x.getBoundingClientRect().right>e.getBoundingClientRect().right+1)),
    bad:txt.some(s=>/NaN|undefined|Infinity|\\{\\w+\\}|null/.test(s)), err:document.documentElement.getAttribute("data-jserr")};}"""

with _synth.Replay(PORT) as rp, sync_playwright() as pw:
    br = pw.chromium.launch()
    for kind, data in DATA.items():
        for lang in ("en", "da"):
            for theme in ("light", "dark"):
                for view, vp in VIEWS.items():
                    tag = f"[{kind} {lang} {theme} {view}]"
                    ctx = br.new_context(locale="da-DK" if lang == "da" else "en-GB", viewport=vp,
                                         color_scheme=theme, device_scale_factor=1)
                    ctx.add_init_script(f"try{{localStorage.setItem('burner_lang','{lang}');}}catch(e){{}}")
                    blocked = []

                    def guard(route, _req=None, blocked=blocked):
                        q = route.request
                        if q.method != "GET" or not q.url.startswith(rp.base + "/"):
                            blocked.append(f"{q.method} {q.url}")
                            return route.abort()
                        route.continue_()
                    ctx.route("**/*", guard)
                    body = json.dumps(data)
                    ctx.route("**/api/longterm", lambda route, _req=None, b=body: route.fulfill(status=200, content_type="application/json", body=b))
                    pg, errs = ctx.new_page(), []
                    pg.on("console", lambda m, e=errs: m.type == "error" and e.append(m.text))
                    pg.on("pageerror", lambda x, e=errs: e.append("pageerror: " + str(x)))
                    pg.goto(f"{rp.base}/home?replaybanner=0&theme={theme}#history", wait_until="load")
                    pg.wait_for_selector("#ltPel .lt-list li", timeout=20000)
                    pg.wait_for_timeout(400)
                    at = pg.evaluate(LOOK)
                    check(f"{tag} no console errors" + (f" {errs[:2]}" if errs else ""), not errs and not at["err"])
                    check(f"{tag} three cards, each with a headline and a list ({at['list']})",
                          all(len(h) > 8 for h in at["head"]) and all(n >= 3 for n in at["list"]))
                    check(f"{tag} each card shows a chart or its plain 'not yet' line ({at['svg']}, {at['empty']})",
                          all(a + b >= 1 for a, b in zip(at["svg"], at["empty"])))
                    check(f"{tag} no NaN, undefined, null or {{placeholder}} in the cards", not at["bad"])
                    check(f"{tag} nothing wider than the screen or the card", not at["wide"] and not at["out"])
                    if kind == "full":
                        check(f"{tag} full data: every card has its chart", at["svg"] == [1, 1, 1])
                        want = {"en": "than last season so far", "da": "end sidste sæson indtil nu"}[lang]
                        check(f"{tag} full data: the season against last season ({at['head'][0]})", want in at["head"][0]
                              or "About the same" in at["head"][0] or "Omtrent som" in at["head"][0])
                    else:
                        want = {"en": " since ", "da": " siden "}[lang]
                        check(f"{tag} 5 weeks: 'kg since <first day>', no comparison with a season it does not have ({at['head'][0]})",
                              want in at["head"][0] and "%" not in at["head"][0])
                        check(f"{tag} 5 weeks: last season's total is 'not known' with a way to type it in",
                              pg.evaluate("!!document.querySelector('#ltPel a[href=\"#settings/pellets\"]')"))
                        if kind == "weeks5_nonormal":
                            check(f"{tag} no normal yet: it says so plainly", "internet" in at["txt"][0] and "internet" in at["txt"][1])
                    if theme == "light" and lang == "en":
                        # the switches: added up, then a month's days and back; the burner's three views
                        pg.click("#ltPel [data-ltmode=total]")
                        pg.wait_for_timeout(150)
                        tot = pg.evaluate("({p:!!document.querySelector('#ltPel .ltCum'),w:document.documentElement.scrollWidth>window.innerWidth+1})")
                        check(f"{tag} 'Added up' draws the season line", tot["p"] and not tot["w"])
                        if SHOTS:
                            shot(pg, "#ltPel", os.path.join(SHOTS, f"pellets-total-{kind}-{view}.png"))
                        pg.click("#ltPel [data-ltmode=month]")
                        pg.wait_for_timeout(150)
                        bars = pg.locator("#ltPel svg.lt-chart rect[role=button][aria-label$='days']")
                        n = bars.count()
                        if n:
                            bars.nth(n - 1).click()
                            pg.wait_for_timeout(150)
                            dd = pg.evaluate("({nav:document.querySelectorAll('#ltNav .lt-btn').length,h:document.querySelector('#ltPelHead').textContent})")
                            check(f"{tag} a month opens its days, with a way back ({dd['h'][:50]})", dd["nav"] >= 1 and "kg" in dd["h"])
                            if SHOTS:
                                shot(pg, "#ltPel", os.path.join(SHOTS, f"pellets-days-{kind}-{view}.png"))
                            pg.click("#ltNav .lt-btn")
                            pg.wait_for_timeout(150)
                            check(f"{tag} back to all months", pg.evaluate("document.querySelectorAll('#ltNav .lt-btn').length") == 0)
                        else:
                            check(f"{tag} the months can be clicked", False)
                        for bm in ("hours", "flame", "starts"):
                            pg.click(f"#ltBurn [data-ltbm={bm}]")
                            pg.wait_for_timeout(120)
                            r = pg.evaluate("({s:document.querySelectorAll('#ltBurn svg.lt-chart').length+document.querySelectorAll('#ltBurn .lt-empty').length,"
                                            "w:document.documentElement.scrollWidth>window.innerWidth+1})")
                            check(f"{tag} the burner's year: {bm}", r["s"] == 1 and not r["w"])
                            if SHOTS and bm == "flame":
                                shot(pg, "#ltBurn", os.path.join(SHOTS, f"burner-flame-{kind}-{view}.png"))
                        # a hover tip on the month bars
                        ch = pg.locator("#ltPel svg.lt-chart")
                        ch.scroll_into_view_if_needed()
                        box = ch.bounding_box()
                        ch.hover(position={"x": box["width"] * 0.42, "y": box["height"] * 0.6})
                        pg.wait_for_timeout(150)
                        check(f"{tag} a tip shows on hover", pg.evaluate("(()=>{const e=document.querySelector('.lt-tip');return !!e&&e.style.display==='block'&&e.textContent.length>5})()"))
                        pg.mouse.move(2, 2)
                    if SHOTS:
                        for c in CARDS:
                            shot(pg, "#" + c, os.path.join(SHOTS, f"{c}-{kind}-{lang}-{theme}-{view}.png"))
                    check(f"{tag} the page sends nothing on its own" + (f" {blocked[:2]}" if blocked else ""), not blocked)
                    pg.close()
                    ctx.close()
    # ---- Settings → Pellets & ash: "Pellets bought in earlier years" (the save is answered here, made up)
    for view, vp in VIEWS.items():
        ctx = br.new_context(locale="en-GB", viewport=vp)
        ctx.add_init_script("try{localStorage.setItem('burner_lang','en');}catch(e){}")
        sent = []

        def settings(route):
            if route.request.method == "POST":
                body = json.loads(route.request.post_data or "{}")
                sent.append(body)
                cur = rp.get("/api/settings")["settings"]
                cur["pellets"]["earlier"] = {k: v for k, v in body["pellets"]["earlier"].items() if v is not None}
                return route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "msg": "saved", "settings": cur}))
            route.continue_()
        ctx.route("**/api/settings", settings)
        ctx.route("**/api/longterm", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(DATA["weeks5"])))
        pg, errs = ctx.new_page(), []
        pg.on("console", lambda m, e=errs: m.type == "error" and e.append(m.text))
        pg.goto(f"{rp.base}/home?replaybanner=0#settings/pellets", wait_until="load")
        pg.wait_for_selector("#ltEarly input[data-ltearly]", timeout=20000)
        pg.wait_for_timeout(300)
        f = pg.evaluate("""()=>({n:document.querySelectorAll('#ltEarly input[data-ltearly]').length, first:document.querySelector('#ltEarly input').dataset.ltearly,
            text:document.querySelector('#ltEarly').innerText, wide:document.documentElement.scrollWidth>window.innerWidth+1})""")
        cur = DATA["weeks5"]["season"]
        check(f"[{view}] settings: the form has this season (before the monitor) and 10 before it ({f['n']})",
              f["n"] == 11 and f["first"] == str(cur) and "Pellets bought in earlier years" in f["text"] and not f["wide"])
        inp = pg.locator(f"#ltEarly input[data-ltearly='{cur - 1}']")
        inp.fill("12x")
        inp.press("Enter")
        pg.locator("#ltEarly .f-row").first.click()
        pg.wait_for_timeout(200)
        check(f"[{view}] settings: a wrong number says what is wrong, nothing is sent",
              not sent and "whole number" in pg.evaluate(f"document.querySelector('[data-fmsg=\"earlier.{cur - 1}\"]').textContent"))
        inp = pg.locator(f"#ltEarly input[data-ltearly='{cur - 1}']")
        inp.fill("3 200".replace(" ", ""))
        pg.locator("#ltEarly .f-row").first.click()
        pg.wait_for_timeout(600)
        check(f"[{view}] settings: a season's kg is saved alone ({sent[-1:]})", sent and sent[-1] == {"pellets": {"earlier": {str(cur - 1): 3200}}})
        check(f"[{view}] settings: no console errors" + (f" {errs[:2]}" if errs else ""), not errs)
        if SHOTS:
            shot(pg, "#ltEarly", os.path.join(SHOTS, f"settings-earlier-{view}.png"))
        ctx.close()
    br.close()

print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
