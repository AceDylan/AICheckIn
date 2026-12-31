# -*- coding: utf-8 -*-
"""数字城市的真实浏览器验证：首页卡片、收金币、拆礼包、摆放和挪动、填海、交心愿、开荒接着下、存档进服务器、Esc 一层层退，以及各种屏上放得下。"""
import json
import os
import time

from verify import *   # noqa: F401,F403
from common import DATA
from verify_deck import new_page

NOW = int(time.time())
CITY = {"port": [45, 4, NOW - 9000, 45, 3], "power": [10, 1, NOW - 90000, 10, 0], "tower": [72, 13, NOW - 600, 72, 1], "plaza": [19, 2, NOW - 7000, 19, 4],
        "studio": [1, 0, NOW - 500000, 1, 0], "radar": [3, 1, NOW - 300000, 3, 0], "lab": [23, 5, NOW - 7000, 23, 0], "library": [2, 0, NOW - 300000, 2, 0]}
VIEWS = (("phone", 390, 844), ("fold-outer", 345, 778), ("fold-inner", 711, 770), ("fold-wide", 770, 711), ("tablet", 1024, 768))
COOKIES = {"bh_home_deck": "city.calendar.today", "bh_home_deck_open": "city"}
SAVE_PATH = os.path.join(DATA, "city_game.json")


def fresh_city():
    reset()
    with open(os.path.join(DATA, "city.json"), "w", encoding="utf-8") as f:
        json.dump(CITY, f)


def spot(page, x, y):
    """地图上某一格在屏幕的哪里。"""
    return page.evaluate("""([x, y]) => { const c = document.getElementById('cityMap').getBoundingClientRect(), v = CityRoom.view(), [wx, wy] = HubCity.kit.iso(x + .5, y + .5);
        return [c.left + c.width / 2 + (wx - v.x) * v.z, c.top + c.height / 2 + (wy - v.y) * v.z]; }""", [x, y])


def save(page):
    return page.evaluate("() => JSON.parse(JSON.stringify(HubCity.kit.S))")


def coins(page):
    return page.evaluate("() => CityRules.coins(HubCity.kit.S)")


def play_through(b):
    fresh_city()
    ctx, page = new_page(b, {"width": 1440, "height": 900}, cookies=COOKIES)
    page.wait_for_selector("#cityCanvas")
    page.click("#cityCollect")
    check("card: coins are collected from the home page", coins(page) == 1060, coins(page))
    page.click(".city-scene")
    page.wait_for_selector("#cityDock")
    page.wait_for_timeout(500)
    page.click("#cityGoal")
    check("goal bar: every finished parcel is opened at once", page.is_visible(".cr-win") and coins(page) == 1060 + 175 * 30, coins(page))
    page.click('[data-do="win"]')

    page.click('#cityDock [data-do="build"]')
    page.click('[data-good="tree"]')
    for x in (9, 10, 11):
        page.mouse.click(*spot(page, x, 9))
        page.wait_for_timeout(120)
    check("build: three trees stand where they were put", save(page)["spot"]["map"] == {"9-9": "tree", "10-9": "tree", "11-9": "tree"}, save(page)["spot"])
    page.click('[data-good="tree"]')
    page.mouse.click(*spot(page, 9, 9))
    page.wait_for_timeout(120)
    check("build: one can be picked up", page.is_visible('[data-do="store"]') and "9-9" not in save(page)["spot"]["map"])
    page.mouse.click(*spot(page, 9, 11))
    page.wait_for_timeout(120)
    check("build: and put down elsewhere", save(page)["spot"]["map"].get("9-11") == "tree")
    before = coins(page)
    page.mouse.click(*spot(page, 10, 18))
    page.click('[data-do="land"]')
    page.wait_for_timeout(150)
    check("land: a piece of sea is filled for its price", save(page)["land"] == ["2-4"] and coins(page) == before - 300, save(page)["land"])
    if page.is_visible('[data-do="built"]'):
        page.click('[data-do="built"]')
    page.click('#cityDock [data-sheet="wish"]')
    page.click('[data-do="claim"]')
    page.wait_for_timeout(150)
    check("wish: handed in and replaced by a new one", save(page)["n"]["heart"] == 1 and len(save(page)["wish"]["slots"]) == 3)
    page.keyboard.press("Escape")
    check("Esc: closes the sheet, not the city", not page.is_visible("#citySheet") and page.is_visible("#cityDock"))
    page.wait_for_timeout(1200)
    disk = json.load(open(SAVE_PATH, encoding="utf-8"))
    check("save: the server has it all", all(disk[k] == save(page)[k] for k in ("n", "own", "land", "spot")), disk)

    page.click('#cityDock [data-do="merge"]')
    page.click('[data-mg="free"]')
    for _ in range(6):
        page.evaluate("() => { const t = document.querySelector('.mg-board .target'), e = [...document.querySelectorAll('.mg-board button')].find(x => !x.firstElementChild); (t || e).click(); }")
        page.wait_for_timeout(700)
    check("board: six moves made", save(page)["run"]["turn"] == 6, save(page)["run"]["turn"])
    page.click('[data-mg="undo"]')
    check("board: one step back", save(page)["run"]["turn"] == 5, save(page)["run"]["turn"])
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    check("Esc: board, then city; focus returns to the card", not page.is_visible("#cityRoom") and page.evaluate("() => !!document.activeElement.closest('#cityBox')"))
    page.wait_for_timeout(500)
    page.reload()
    page.wait_for_selector("#cityCanvas")
    page.wait_for_function("() => HubCity.kit.S && HubCity.kit.S.run")
    page.click('[data-city="merge"]')
    page.wait_for_selector("#mgBoard")
    check("board: goes on after a reload", save(page)["run"]["turn"] == 5)
    page.click('[data-mg="end"]')
    page.click('[data-mg="take"]')
    page.wait_for_timeout(150)
    check("board: settled once", save(page)["run"]["paid"] == 1 and save(page)["n"]["games"] == 1)
    check("no page errors", not page.errors, page.errors)
    ctx.close()


def screens(b):
    for name, w, h in VIEWS:
        fresh_city()
        ctx, page = new_page(b, {"width": w, "height": h}, mobile=True, cookies=COOKIES)
        page.wait_for_selector("#cityCanvas")
        page.click('[data-city="open"].btn')
        page.wait_for_selector("#cityDock")
        page.wait_for_timeout(300)
        for step in ("#cityLevel", '#cityDock [data-sheet="work"]', '#cityDock [data-sheet="wish"]', '#cityDock [data-sheet="today"]'):
            page.click(step)
            page.wait_for_timeout(260)
            page.click('[data-do="close-sheet"]')
        page.click('#cityDock [data-do="merge"]')
        page.click('[data-mg="free"]')
        page.wait_for_timeout(200)
        box = page.evaluate("""() => { const r = (s) => document.querySelector(s).getBoundingClientRect(), a = r('.mg-board'), t = r('.mg-tools'), d = r('.mg-side'), cross = (p, q) => p.left < q.right && q.left < p.right && p.top < q.bottom && q.top < p.bottom;
            return { inside: a.left >= 0 && a.right <= innerWidth && t.bottom <= innerHeight + 1, cross: cross(a, t) || cross(a, d), cell: Math.min(...[...document.querySelectorAll('.mg-board button')].flatMap(x => [x.getBoundingClientRect().width, x.getBoundingClientRect().height])), wide: document.documentElement.scrollWidth - innerWidth,
                small: [...document.querySelectorAll('#cityRoom button')].filter(x => x.offsetParent && x.getBoundingClientRect().height < 40).length }; }""")
        check("%s: the board fits, nothing overlaps, everything can be tapped" % name, box["inside"] and not box["cross"] and box["cell"] >= 44 and box["wide"] <= 0 and not box["small"] and not page.errors, (box, page.errors))
        page.screenshot(path=SHOTS + "/city-%s.png" % name)
        ctx.close()


if __name__ == "__main__":
    main([play_through, screens])
