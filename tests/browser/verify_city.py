# -*- coding: utf-8 -*-
"""数字城市卡片的真实浏览器验证：甲板和城区画得出来、切得了区域、文案对、没接聊天时说清楚，各种屏上放得下、点得到；
电脑上会动，触屏和减弱动态时是静止的。
收星币和星港窗口真的走一遍在 verify_chat.py（那里有模拟的 HaloWebUI）。"""
import json
import os
import time

from verify import *   # noqa: F401,F403
from common import DATA
from verify_deck import new_page

NOW = int(time.time())
CITY = {"port": [45, 4, NOW - 9000, 45, 3], "power": [10, 1, NOW - 90000, 10, 0], "tower": [72, 13, NOW - 600, 72, 1], "plaza": [19, 2, NOW - 7000, 19, 4],
        "studio": [1, 0, NOW - 500000, 1, 0], "radar": [3, 1, NOW - 300000, 3, 0], "lab": [23, 5, NOW - 7000, 23, 0], "library": [2, 0, NOW - 300000, 2, 0],
        "yard": {"land": ["2-4", "4-2"], "map": {"9-9": "castle", "10-9": "lamp", "11-11": "dragon.f", "9-17": "ferris"}, "gift": {"tower": 70, "port": 45, "power": 10, "plaza": 19, "studio": 1, "radar": 3, "lab": 23, "library": 2},
                 "deck": {"size": 12, "map": {"2-2": "dock", "6-6": "aqua", "9-2": "wheel", "2-9": "windmill", "0-0": "sakura", **{"%d-8" % x: "road" for x in range(12)}}, "level": {"dock": 2, "aqua": 5}},
                 "look": {"hour": "day"}, "coin": 5411}}
VIEWS = (("phone", 390, 844), ("fold-outer", 345, 778), ("fold-inner", 711, 770), ("fold-wide", 770, 711), ("tablet", 1024, 768), ("pc", 1440, 900), ("big", 2560, 1571))


def picture(page):
    return page.evaluate("() => document.getElementById('cityCanvas').toDataURL()")


def card(b):
    for name, w, h in VIEWS:
        reset()
        with open(os.path.join(DATA, "city.json"), "w", encoding="utf-8") as f:
            json.dump(CITY, f)
        ctx, page = new_page(b, {"width": w, "height": h}, mobile=w < 1100, cookies={"bh_home_deck": "city.calendar.today", "bh_home_deck_open": "city"})
        page.wait_for_selector("#cityCanvas")
        page.wait_for_timeout(700)
        page.evaluate("() => document.getElementById('cityBox').scrollIntoView({ block: 'center' })")
        got = page.evaluate("""() => { const c = document.getElementById('cityCanvas'), px = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, seen = new Set();
            for (let i = 0; i < px.length; i += 4 * 97) seen.add((px[i] >> 4) * 256 + (px[i + 1] >> 4) * 16 + (px[i + 2] >> 4));
            const box = document.getElementById('cityBox').getBoundingClientRect();
            return { colors: seen.size, tag: document.getElementById('cityHud').innerText.replace(/\\s+/g, ' '), news: [...document.querySelectorAll('#cityNews li')].map(x => x.innerText), meta: document.getElementById('deckCityMeta').innerText,
                out: box.left < 0 || box.right > innerWidth + 1, wide: document.documentElement.scrollWidth - innerWidth, low: [...document.querySelectorAll('#cityBox .city-btn, .city-areas button')].filter(x => x.getBoundingClientRect().height < 40).length,
                area: document.querySelector('[data-city-area][aria-pressed="true"]').dataset.cityArea, room: box.width }; }""")
        check("%s: the city is drawn, with what stands in it" % name, got["colors"] > 120 and all(t in got["tag"] for t in ("33 层楼", "住 80 人", "近 7 天 +175", "5,411")) and got["meta"] == "175 项竣工", got)
        check("%s: gifts and open suggestions are told" % name, got["news"] == ["HaloWebUI 新竣工 2 项，礼包没拆", "8 条建议等你拿主意：Hub 4、综合与基建 3、HaloWebUI 1"], got["news"])
        check("%s: it fits" % name, not got["out"] and got["wide"] <= 0 and (w >= 1100 or not got["low"]), got)
        page.screenshot(path=SHOTS + "/city-%s.png" % name)
        if name == "phone":
            page.click('.city-acts [data-city="city"]')
            page.wait_for_timeout(200)
            check("without a chat address: says so and stays", "在设置里填好聊天地址" in page.evaluate("() => [...document.querySelectorAll('.toast')].map(t => t.innerText).join()") and page.evaluate("() => currentViewName()") == "bookmarks")
        check("%s: a wide card shows the whole port, a narrow one the city" % name, got["area"] == ("all" if got["room"] >= 646 else "city"), got)
        # 换区域：画面换了，点画面去的地方也跟着换；刷新后还在那一块
        before = picture(page)
        page.click('[data-city-area="deck"]')
        check("%s: the deck comes into view" % name, picture(page) != before and page.get_attribute(".city-scene", "data-city") == "base" and page.get_attribute('[data-city-area="deck"]', "aria-pressed") == "true")
        if name == "phone":
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#cityCanvas")
            page.wait_for_timeout(500)
            check("the chosen part is kept on this device", page.get_attribute('[data-city-area="deck"]', "aria-pressed") == "true")
        page.evaluate("() => document.getElementById('cityCanvas').scrollIntoView({ block: 'center' })")
        page.wait_for_timeout(300)
        before = picture(page)
        page.wait_for_timeout(500)
        check("%s: %s" % (name, "the partners walk" if w >= 1100 else "a still picture on a touch screen"), (picture(page) != before) == (w >= 1100))
        check("%s: no page errors" % name, not page.errors, page.errors)
        ctx.close()


def quiet(b):
    """减弱动态：电脑上也不动。没有甲板的旧快照：只画城区，不给切换。"""
    for name, city, motion in (("reduced motion", CITY, "reduce"), ("an old snapshot", {**CITY, "yard": {k: CITY["yard"][k] for k in ("land", "map", "gift")}}, "no-preference")):
        reset()
        with open(os.path.join(DATA, "city.json"), "w", encoding="utf-8") as f:
            json.dump(city, f)
        ctx, page = new_page(b, {"width": 1440, "height": 900}, cookies={"bh_home_deck": "city", "bh_home_deck_open": "city"})
        page.emulate_media(reduced_motion=motion)
        page.wait_for_timeout(900)
        page.evaluate("() => document.getElementById('cityCanvas').scrollIntoView({ block: 'center' })")
        before = picture(page)
        page.wait_for_timeout(500)
        if motion == "reduce":
            check("%s: nothing moves" % name, picture(page) == before)
        else:
            check("%s: the city alone, no switch" % name, not page.is_visible("#cityAreas") and page.get_attribute(".city-scene", "data-city") == "city" and "5,411" not in page.inner_text("#cityHud"))
        check("%s: no page errors" % name, not page.errors, page.errors)
        ctx.close()


def doors(b):
    """点哪栋楼进哪栋；能收多少写在按钮上，攒满会说；当场收下，收不成说明白，收不了（没接免登录）就进去收。"""
    for name, w, h in (("pc", 1440, 900), ("phone", 390, 844)):
        reset()
        with open(os.path.join(DATA, "city.json"), "w", encoding="utf-8") as f:
            json.dump({**CITY, "yard": {**CITY["yard"], "till": [400, NOW - 50000]}}, f)
        ctx, page = new_page(b, {"width": w, "height": h}, mobile=w < 1100, cookies={"bh_home_deck": "city", "bh_home_deck_open": "city"})
        page.wait_for_selector("#cityCanvas")
        page.wait_for_timeout(700)
        check("%s: the till is full, and says so" % name, page.inner_text("#cityCollect") == "收 4,860" and any("攒满 12 小时" in x for x in page.evaluate("() => [...document.querySelectorAll('#cityNews li')].map(x => x.innerText)")), page.inner_text("#cityBox"))
        went = page.evaluate("""() => { const all = {}; window.openPort = (path) => { all[path] = (all[path] || 0) + 1; return true; };
            const scan = (area) => { document.querySelector(`[data-city-area="${area}"]`).click(); const c = document.getElementById('cityCanvas'), r = c.getBoundingClientRect();
                for (let i = 1; i < 40; i++) for (let k = 1; k < 30; k++) c.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width * i / 40, clientY: r.top + r.height * k / 30 })); };
            scan('city'); const city = Object.keys(all); scan('deck'); const keys = (o) => Object.keys(o).sort();
            const before = { ...all }; document.querySelector('.city-scene').dispatchEvent(new MouseEvent('click', { bubbles: true })); return { city: city.sort(), deck: before['/port/base'] || 0, keys: keys(all) }; }""")
        check("%s: each house is a door of its own, the rest leads to the city" % name, set("/port/city?lot=" + x for x in ("tower", "lab", "power", "library", "plaza", "studio", "port", "radar")) | {"/port/city"} <= set(went["city"]), went)
        check("%s: the deck leads to the deck" % name, went["deck"] > 50, went)
        # 收星币：这里没接 HaloWebUI，用假回应看界面；真的走一遍在 verify_chat.py
        asked, answers = [], [(502, {"ok": False, "reason": "timeout", "error": "HaloWebUI 响应超时"}),
                              (200, {"ok": True, "coins": 4860, "gifts": 2, "city": {k: CITY[k] for k in CITY if k != "yard"}, "city_yard": {**CITY["yard"], "gift": {**CITY["yard"]["gift"], "tower": 72}, "coin": 10271, "till": [400, int(time.time()) + 60]}})]
        page.route("**/api/city/collect*", lambda r: (asked.append(r.request.url), page.wait_for_timeout(250), r.fulfill(status=answers[0][0], content_type="application/json", body=json.dumps(answers.pop(0)[1]))))
        toasts = "() => [...document.querySelectorAll('.toast')].map(t => t.innerText).join()"
        busy = page.evaluate("() => { const b = document.getElementById('cityCollect'); b.click(); const said = b.innerText; b.click(); return said; }")
        check("%s: it says it is at it" % name, busy == "正在收…", busy)
        page.wait_for_function("() => document.getElementById('cityCollect').innerText !== '正在收…'")
        check("%s: when it fails it says why, and the coins are still there" % name, page.inner_text("#cityCollect") == "收 4,860" and "没收成：HaloWebUI 响应超时" in page.evaluate(toasts) and len(asked) == 1, (page.evaluate(toasts), asked))
        page.click("#cityCollect")
        page.wait_for_selector(".city-plus")
        check("%s: collected on the spot" % name, page.inner_text("#cityCollect") == "收星币" and page.inner_text(".city-plus") == "+4,860" and "10,271" in page.inner_text("#cityHud") and "攒满" not in page.inner_text("#cityBox") and "礼包没拆" not in page.inner_text("#cityBox"), page.inner_text("#cityBox"))
        page.screenshot(path=SHOTS + "/city-collected-%s.png" % name)
        page.wait_for_selector(".city-plus", state="detached")
        page.unroute("**/api/city/collect*")
        page.evaluate("() => { window.went = []; window.openPort = (path) => { went.push(path); return true; }; }")
        page.click("#cityCollect")
        page.wait_for_function("() => went.length")
        check("%s: without the sign-on it opens the port to fetch them" % name, page.evaluate("() => went") == ["/port/collect"], page.evaluate("() => went"))
        check("%s: no page errors" % name, not [e for e in page.errors if "502" not in e and "503" not in e], page.errors)
        ctx.close()


if __name__ == "__main__":
    main([card, quiet, doors])
