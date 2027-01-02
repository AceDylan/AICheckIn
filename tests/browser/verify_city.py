# -*- coding: utf-8 -*-
"""数字城市卡片的真实浏览器验证：预览画得出来、文案对、没接聊天时说清楚，各种屏上放得下、点得到。
三个入口打开星港的哪一页在 verify_chat.py（那里有模拟的 HaloWebUI）。"""
import json
import os
import time

from verify import *   # noqa: F401,F403
from common import DATA
from verify_deck import new_page

NOW = int(time.time())
CITY = {"port": [45, 4, NOW - 9000, 45, 3], "power": [10, 1, NOW - 90000, 10, 0], "tower": [72, 13, NOW - 600, 72, 1], "plaza": [19, 2, NOW - 7000, 19, 4],
        "studio": [1, 0, NOW - 500000, 1, 0], "radar": [3, 1, NOW - 300000, 3, 0], "lab": [23, 5, NOW - 7000, 23, 0], "library": [2, 0, NOW - 300000, 2, 0],
        "yard": {"land": ["2-4", "4-2"], "map": {"9-9": "castle", "10-9": "lamp", "11-11": "dragon.f", "9-17": "ferris"}, "gift": {"tower": 70, "port": 45, "power": 10, "plaza": 19, "studio": 1, "radar": 3, "lab": 23, "library": 2}}}
VIEWS = (("phone", 390, 844), ("fold-outer", 345, 778), ("fold-inner", 711, 770), ("fold-wide", 770, 711), ("tablet", 1024, 768), ("pc", 1440, 900), ("big", 2560, 1571))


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
            return { colors: seen.size, tag: document.getElementById('cityTag').innerText.replace(/\\s+/g, ' '), news: [...document.querySelectorAll('#cityNews li')].map(x => x.innerText), meta: document.getElementById('deckCityMeta').innerText,
                out: box.left < 0 || box.right > innerWidth + 1, wide: document.documentElement.scrollWidth - innerWidth, low: [...document.querySelectorAll('.city-acts .btn')].filter(x => x.getBoundingClientRect().height < 40).length }; }""")
        check("%s: the city is drawn, with what stands in it" % name, got["colors"] > 120 and "33 层" in got["tag"] and "80 人" in got["tag"] and got["meta"] == "175 项竣工", got)
        check("%s: gifts and open suggestions are told" % name, got["news"] == ["HaloWebUI 新竣工 2 项，礼包没拆", "8 条建议等你拿主意：Hub 4、综合与基建 3、HaloWebUI 1"], got["news"])
        check("%s: it fits" % name, not got["out"] and got["wide"] <= 0 and (w >= 1100 or not got["low"]), got)
        page.screenshot(path=SHOTS + "/city-%s.png" % name)
        if name == "phone":
            page.click('.city-acts [data-city="city"]')
            page.wait_for_timeout(200)
            check("without a chat address: says so and stays", "填好聊天地址" in page.evaluate("() => [...document.querySelectorAll('.toast')].map(t => t.innerText).join()") and page.evaluate("() => currentViewName()") == "bookmarks")
        check("%s: no page errors" % name, not page.errors, page.errors)
        ctx.close()


if __name__ == "__main__":
    main([card])
