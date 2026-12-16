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
                            nn = {"en": "not fetched yet", "da": "ikke hentet endnu"}[lang]
                            check(f"{tag} no normal yet: it says so plainly", nn in at["txt"][0] and nn in at["txt"][1])
                        # 5 weeks of November and December: every heating day cold, so the house's line is rough
                        rough, hot = {"en": ("Rough so far", "(rough)", "needs some mild days"),
                                      "da": ("Groft indtil nu", "(groft)", "kræver nogle milde dage")}[lang], at["txt"][1]
                        check(f"{tag} 5 weeks, all cold: the house's line says it is rough, no hot-water number",
                              rough[0] in at["head"][1] and rough[2] in hot and "kg a day" not in hot and "kg om dagen" not in hot)
                        if kind == "weeks5":
                            check(f"{tag} 5 weeks: 'on pace for' and the normal winter are marked rough",
                                  at["txt"][0].count(rough[1]) >= 1 and rough[1] in hot)
                    if kind == "full":
                        check(f"{tag} full data: a line with mild and cold days is not rough, hot water shown",
                              "Rough" not in at["head"][1] and "Groft" not in at["head"][1]
                              and ("kg a day" in at["txt"][1] or "kg om dagen" in at["txt"][1]))
                    check(f"{tag} the section line has no unclear 'kg only'", pg.evaluate(
                        "!/kg only|kun kg/.test(document.querySelector('#ltSec').innerText)"))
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
                        if kind != "full":            # the monitor began 3 Nov: November is a part month, but not "so far"
                            pg.locator("#ltPel svg.lt-chart rect[role=button][aria-label^='November']").click()
                            pg.wait_for_timeout(150)
                            h = pg.evaluate("document.querySelector('#ltPelHead').textContent")
                            check(f"{tag} a finished part month says from which day, not 'so far' ({h})", "(from 3 Nov)" in h and "so far" not in h)
                            pg.click("#ltNav .lt-btn")
                            pg.wait_for_timeout(150)
                        for bm in ("hours", "flame", "starts"):
                            pg.click(f"#ltBurn [data-ltbm={bm}]")
                            pg.wait_for_timeout(120)
                            r = pg.evaluate("({s:document.querySelectorAll('#ltBurn svg.lt-chart').length+document.querySelectorAll('#ltBurn .lt-empty').length,"
                                            "w:document.documentElement.scrollWidth>window.innerWidth+1,leg:document.querySelector('#ltBurnLeg').innerText,"
                                            "cy:[...document.querySelectorAll('#ltBurn .ltClean')].map(c=>+c.getAttribute('cy')),"
                                            "sofar:document.querySelectorAll('#ltBurn .ltBmSoFar').length})")
                            check(f"{tag} the burner's year: {bm}", r["s"] == 1 and not r["w"])
                            if bm == "flame":
                                check(f"{tag} minutes to flame: 'earlier' only with earlier months; the cleaning dot at the top, not on a minutes line",
                                      bool(("earlier" in r["leg"]) == (kind == "full") and r["cy"] and all(c == 22 for c in r["cy"])) or print(r))
                            if bm == "starts" and view == "desktop":
                                check(f"{tag} the burner's month bars: 'so far' on this month", r["sofar"] == 1 or bool(print(r)))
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
    # ---- a phone (touch): a tap shows the item under the finger, a second tap another one, a tap elsewhere hides it
    TIP = "(()=>{const e=document.querySelector('.lt-tip');return e&&e.style.display==='block'?e.textContent:''})()"
    for lang in ("en", "da"):
        ctx = br.new_context(locale="da-DK" if lang == "da" else "en-GB", viewport=VIEWS["phone"], has_touch=True, is_mobile=True,
                             device_scale_factor=1)
        ctx.add_init_script(f"try{{localStorage.setItem('burner_lang','{lang}');}}catch(e){{}}")
        ctx.route("**/*", lambda route, _req=None: route.continue_() if route.request.method == "GET" and route.request.url.startswith(rp.base + "/") else route.abort())
        ctx.route("**/api/longterm", lambda route, _req=None: route.fulfill(status=200, content_type="application/json", body=json.dumps(DATA["full"])))
        pg, errs = ctx.new_page(), []
        pg.on("pageerror", lambda x, e=errs: e.append(str(x)))
        pg.goto(f"{rp.base}/home?replaybanner=0#history", wait_until="load")
        pg.wait_for_selector("#ltBurn svg.lt-chart", timeout=20000)
        pg.wait_for_timeout(300)
        tag = f"[touch {lang}]"

        def tap(sel, fx, fy=0.5):
            el = pg.locator(sel)
            el.scroll_into_view_if_needed()
            bb = el.bounding_box()
            pg.touchscreen.tap(bb["x"] + bb["width"] * fx, bb["y"] + bb["height"] * fy)
            pg.wait_for_timeout(250)
            return pg.evaluate(TIP)
        first = DATA["full"]["first"]                 # the burner's months start at the data's first month
        m0 = pg.evaluate(f"ltMonY({int(first[:4])},{int(first[5:7]) - 1})")
        t1 = tap("#ltBurn .lt-hit", 0.02)
        check(f"{tag} burner: a tap near the left shows the first month, not the last ({t1[:30]})", t1.startswith(m0))
        t2 = tap("#ltBurn .lt-hit", 0.97)
        check(f"{tag} burner: a second tap shows the month under it ({t2[:30]})", t2 and not t2.startswith(m0))
        tap("#ltSec", 0.5)
        check(f"{tag} burner: a tap elsewhere hides the tip", pg.evaluate(TIP) == ""
              and pg.evaluate("document.querySelector('#ltBurn svg rect[rx]').style.visibility") == "hidden")
        # a month's days: tap near day 5, then near day 25
        pg.locator("#ltPel svg.lt-chart rect[role=button][aria-label^='" + pg.evaluate("ltMonY(+LTX.yday.slice(0,4),+LTX.yday.slice(5,7)-1)") + "']").click()
        pg.wait_for_timeout(200)
        nd = pg.evaluate("new Date(+LTX.yday.slice(0,4),+LTX.yday.slice(5,7),0).getDate()")
        bb = pg.locator("#ltPel .lt-hit").bounding_box()
        svgw = pg.evaluate("document.querySelector('#ltPel svg.lt-chart').getBoundingClientRect().width")
        # the hit area runs from 8 px before day 1 to 8 px after the last day (in the chart's own units = px here)
        fx = lambda d: (8 + (d - 1) / (nd - 1) * (bb["width"] - 16)) / bb["width"]
        d5 = tap("#ltPel .lt-hit", fx(5), 0.4)
        check(f"{tag} days: a tap on day 5 shows day 5 ({d5[:20]})", d5.startswith("5 ") or d5.startswith("5. "))
        d3 = tap("#ltPel .lt-hit", fx(3), 0.4)
        check(f"{tag} days: a second tap on day 3 shows day 3 ({d3[:20]})", d3.startswith("3 ") or d3.startswith("3. "))
        tap("#ltPelHead", 0.5)
        check(f"{tag} days: a tap elsewhere hides it", pg.evaluate(TIP) == "")
        pg.click("#ltNav .lt-btn")
        # the house: a tap on a week's dot shows that week
        dot = pg.evaluate("(()=>{const c=[...document.querySelectorAll('#ltHouse circle.ltWeek')][2], r=c.getBoundingClientRect(); return [r.x+r.width/2,r.y+r.height/2]})()")
        pg.locator("#ltHouse svg.lt-chart").scroll_into_view_if_needed()
        dot = pg.evaluate("(()=>{const c=[...document.querySelectorAll('#ltHouse circle.ltWeek')][2], r=c.getBoundingClientRect(); return [r.x+r.width/2,r.y+r.height/2]})()")
        pg.touchscreen.tap(dot[0], dot[1])
        pg.wait_for_timeout(250)
        hw = pg.evaluate(TIP)
        check(f"{tag} house: a tap on a week's dot shows that week ({hw[:40]})", "kg" in hw and ("week of" in hw or "ugen fra" in hw))
        # added up: a tap shows that day's totals
        pg.click("#ltPel [data-ltmode=total]")
        pg.wait_for_timeout(200)
        tt = tap("#ltPel .lt-hit", 0.1)
        check(f"{tag} added up: a tap near July shows July/August ({tt[:20]})", any(m in tt[:12] for m in ("Jul", "Aug", "jul", "aug")))
        pg.click("#ltPel [data-ltmode=month]")
        check(f"{tag} no page errors" + (f" {errs[:2]}" if errs else ""), not errs)
        ctx.close()
    # ---- the normal winter's state in words, and the burner card without a cleaning (made-up answers)
    for lang in ("en", "da"):
        ctx = br.new_context(locale="da-DK" if lang == "da" else "en-GB", viewport=VIEWS["desktop"])
        ctx.add_init_script(f"try{{localStorage.setItem('burner_lang','{lang}');}}catch(e){{}}")
        ctx.route("**/*", lambda route, _req=None: route.continue_() if route.request.method == "GET" and route.request.url.startswith(rp.base + "/") else route.abort())
        ctx.route("**/api/longterm", lambda route, _req=None: route.fulfill(status=200, content_type="application/json", body=json.dumps(DATA["weeks5_nonormal"])))
        pg = ctx.new_page()
        pg.goto(f"{rp.base}/home?replaybanner=0#history", wait_until="load")
        pg.wait_for_selector("#ltPel .lt-list li", timeout=20000)
        words = {"en": ("being fetched now", "could not be fetched yet", "under Burner health at the top of this tab"),
                 "da": ("hentes nu", "kunne ikke hentes endnu", "under Brænderens tilstand øverst på denne fane")}[lang]
        for st, want in (("busy", words[0]), ("err", words[1])):
            txt = pg.evaluate("(st)=>{ LTD=Object.assign({},LTD,{nstate:st}); LTX=null; ltDraw(); return document.querySelector('#ltHouse').innerText; }", st)
            check(f"[{lang}] normal winter '{st}': {want}", want in txt and "internet once" not in txt and "én gang" not in txt
              and (st != "err" or ("The monitor tries again" in txt or "Monitoren prøver igen" in txt)))
        # review 1.1.1: a rough line that needs cold days says so; a rough line of last season is marked, not compared
        rw = {"en": ("needs some cold days", "last season’s line is rough", "too alike in temperature"),
              "da": ("kræver nogle kolde dage", "sidste sæsons linje er grov", "lignede hinanden for meget")}[lang]
        txt = pg.evaluate("""()=>{ const J=JSON.parse(JSON.stringify(LTD)), c=J.seasons.find(s=>s.s===J.season), p=J.seasons.find(s=>s.s===J.season-1);
            c.fit=Object.assign({},c.fit,{rough:true,need:"cold"}); LTD=J; LTX=null; ltDraw(); const a=document.querySelector('#ltHouse').innerText;
            c.fit=Object.assign({},c.fit,{rough:false,need:""}); p.fit={base:1.5,rate:0.9,n:40,rough:true,need:"mild"}; LTD=J; LTX=null; ltDraw();
            return [a, document.querySelector('#ltHouse').innerText]; }""")
        check(f"[{lang}] rough line, cold days missing: says it needs cold days, in neutral words",
              rw[0] in txt[0] and rw[2] in txt[0] and "All days were cold" not in txt[0])
        check(f"[{lang}] last season's rough line: marked rough, no % comparison", rw[1] in txt[1] and " % " not in txt[1].split("\n")[2])
        # a part month that began on the 1st: no "(from 1 Nov)"
        h = pg.evaluate("""()=>{ const J=JSON.parse(JSON.stringify(LTD)), i=J.cols.indexOf("kg"), e=J.cols.indexOf("e");
            J.days.forEach(r=>{ if(r[0].slice(5,7)==="11"&&r[i]==null){ r[i]=5; r[e]=0; } if(r[0].slice(5)==="11-15") r[i]=null; });
            LTD=J; LTX=null; LT_ST.mode="month"; ltDraw(); const b=[...document.querySelectorAll('#ltPel svg.lt-chart rect[role=button]')].find(x=>/^(November|november)/.test(x.getAttribute('aria-label')));
            b.dispatchEvent(new MouseEvent('click',{bubbles:true})); return document.querySelector('#ltPelHead').textContent; }""")
        check(f"[{lang}] a part month from the 1st: no 'from <day>' ({h})", "(from" not in h and "(fra" not in h and ("in 29" in h or "på 29" in h))
        pg.evaluate("()=>{ LT_ST.mi=null; }")
        txt = pg.evaluate("()=>{ LTD=Object.assign({},LTD,{cleanings:[]}); LTX=null; ltDraw(); return document.querySelector('#ltBurn').innerText; }")
        check(f"[{lang}] no cleaning marked: the button is on this tab (Burner health)", words[2] in txt and "Pellets & ash" not in txt
              and "Piller & aske" not in txt)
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
        try:                          # the form gets this season's row once /api/longterm is in (after the slow answers)
            pg.wait_for_function("document.querySelectorAll('#ltEarly input[data-ltearly]').length>=11", timeout=20000)
        except Exception:
            pass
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
