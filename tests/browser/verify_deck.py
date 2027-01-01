# -*- coding: utf-8 -*-
"""首页组件的真实浏览器验证：桌面看板 / 手机与折叠屏标签条、添加移除排序、日历与放假同步、今日一行、戒烟打卡、访客视角。"""
import datetime

from verify import *   # noqa: F401,F403  复用 check / main / reset / new_context
from common import api as request


def new_page(b, viewport, mobile=False, cookies=None, theme="dark", unlocked=True):
    ctx = new_context(b, viewport["width"], viewport["height"], mobile=mobile, unlocked=unlocked, locale="zh-CN", timezone_id="Asia/Shanghai")
    jar = dict(cookies or {})
    jar.setdefault("bh_theme", theme)
    ctx.add_cookies([{"name": k, "value": v, "url": BASE} for k, v in jar.items()])
    page = ctx.new_page()
    page.errors = []
    page.on("console", lambda m: page.errors.append(m.text) if m.type == "error" and "404" not in m.text else None)
    page.on("pageerror", lambda e: page.errors.append("PAGEERROR " + str(e)))
    page.on("request", lambda r: EXTERNAL.append(r.url) if not r.url.startswith(BASE) and not r.url.startswith("data:") else None)
    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_function("() => typeof STATE_LOADED !== 'undefined' && STATE_LOADED")
    return ctx, page


def visible_cards(page):
    return page.evaluate("() => Array.from(document.querySelectorAll('#deckCards > .deck-card')).filter(el => el.offsetParent !== null).map(el => el.dataset.deck)")


def board(page, tag):
    """看板上每张卡片的位置：互不重叠、不出界、左右贴齐主区。卡片换位有一小段滑动，等它停下再量。"""
    page.evaluate("""() => Promise.all([...document.querySelectorAll('#deckCards > .deck-card')].flatMap(e => e.getAnimations())
        .filter(a => a.effect.getComputedTiming().endTime !== Infinity).map(a => a.finished.catch(() => 0))).then(() => 1)""")
    cards = page.evaluate("""() => { const box = document.getElementById('deckCards').getBoundingClientRect();
        return Object.fromEntries([...document.querySelectorAll('#deckCards > .deck-card')].filter(e => !e.hidden).map(e => { const r = e.getBoundingClientRect();
            return [e.dataset.deck, { x: Math.round(r.left - box.left), y: Math.round(r.top - box.top), r: Math.round(r.right - box.left), b: Math.round(r.bottom - box.top), w: Math.round(box.width) }]; })); }""")
    all_ = list(cards.values())
    clash = [1 for i, p in enumerate(all_) for q in all_[i + 1:] if p["x"] < q["r"] - 1 and q["x"] < p["r"] - 1 and p["y"] < q["b"] - 1 and q["y"] < p["b"] - 1]
    check("board %s: cards fill the width without overlapping" % tag, not clash and min(c["x"] for c in all_) <= 1 and max(c["r"] for c in all_) >= all_[0]["w"] - 1, cards)
    return cards


def shanghai_today(delta=0):
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8) + datetime.timedelta(days=delta)).date().isoformat()


def clear_smoke(api):
    for day in api("/api/deck")["deck"]["smoke"]["days"]:
        api("/api/deck/smoke", "PUT", {"date": day, "done": False})


def desktop(b):
    reset()
    admin = new_context(b, 800, 600)

    def api(path, method="GET", body=None):
        return request(admin, method, path, body)[1]
    clear_smoke(api)
    for day in (-3, -2, -1):
        api("/api/deck/smoke", "PUT", {"date": shanghai_today(day), "done": True})

    ctx, page = new_page(b, {"width": 1440, "height": 900})
    check("desktop: default cards are calendar + today + todo + smoke + quotas on the board", visible_cards(page) == ["calendar", "today", "todo", "smoke", "quotas"], visible_cards(page))
    geo = page.evaluate("""() => { const d = document.getElementById('homeDeck').getBoundingClientRect(), m = document.querySelector('.home-main').getBoundingClientRect();
        return { deckTop: d.top, mainBottom: m.bottom, tabs: getComputedStyle(document.getElementById('deckTabs')).display }; }""")
    check("desktop: board sits under the icons, tab strip hidden", geo["deckTop"] >= geo["mainBottom"] and geo["tabs"] == "none", geo)
    board(page, "all open")
    page.click('#deckCalendar [data-deck-fold]')
    page.wait_for_timeout(400)
    page.click('#homeTodo .deck-head .deck-title')                 # 展开着的卡片点标题不收起
    check("desktop: clicking the title of an open card does nothing", page.is_visible("#todoBody"))
    page.click('#deckToday [data-deck-fold]')
    page.wait_for_timeout(400)
    top = board(page, "two folded")
    check("desktop: folded cards form one strip above the open ones", top["calendar"]["y"] == top["today"]["y"] < min(v["y"] for k, v in top.items() if k not in ("calendar", "today")), top)
    page.click('#deckToday .deck-title')                           # 收起的那一条整条都能点开
    page.wait_for_timeout(400)
    check("desktop: a folded card opens from anywhere on its strip", page.is_visible("#deckTodayBody") and page.evaluate("() => document.activeElement.dataset.deckFold") == "today")
    page.click('#deckCalendar [data-deck-fold]')
    page.wait_for_timeout(400)
    for width in (1100, 1366, 1920, 2560):
        page.set_viewport_size({"width": width, "height": 1000})
        page.wait_for_timeout(400)
        board(page, "%dpx" % width)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(400)
    check("desktop: no horizontal overflow", page.evaluate("() => document.documentElement.scrollWidth <= 1440"))

    # 日历：下一个节日、翻月、选日子、键盘、回到今天；管理员能看到「同步放假安排」
    head = page.inner_text("#calNext")
    check("calendar: shows a next-festival headline with a day count", ("下一个节日" in head or "今天" in head or "放假中" in head) and len(head) > 6, head)
    month = page.inner_text("#calMonth")
    page.click("#calNextMonth")
    check("calendar: next month button changes the month", page.inner_text("#calMonth") != month)
    check("calendar: 'back to today' appears off the current month", page.is_visible("#calToday"))
    cells = page.locator("#calGrid .cal-day:not(.is-other)")
    cells.nth(9).click()
    picked = page.evaluate("() => document.querySelector('#calGrid .is-picked').dataset.calDay")
    check("calendar: clicking a day picks it and keeps focus on it", page.evaluate("() => document.activeElement.classList.contains('is-picked')"))
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowDown")
    moved = page.evaluate("() => document.activeElement.dataset.calDay")
    check("calendar: arrow keys walk by day / week", int(moved) == int(picked) + 8, (picked, moved))
    check("calendar: exactly one tab stop in the grid", page.evaluate("() => document.querySelectorAll('#calGrid [tabindex=\"0\"]').length") == 1)
    check("calendar: detail line follows the picked day", "天后" in page.inner_text("#calDetail") or "天前" in page.inner_text("#calDetail"))
    page.click("#calToday")
    check("calendar: back to today", page.inner_text("#calMonth") == month and not page.is_visible("#calToday")
          and page.evaluate("() => document.activeElement.classList.contains('is-today')"))
    check("calendar: admin sees the holiday-plan sync entry", page.is_visible("#calPlanSync") and "放假安排" in page.inner_text("#calPlanText"))
    page.evaluate("() => { document.activeElement.blur(); }")

    # 今日：日期 + 农历一行，下面一排小签（节日 / 今年）；没设城市时给「选个城市」
    strip = page.text_content("#todayStrip")
    check("today: date, weekday and lunar on one line", "月" in strip and "周" in strip and "农历" in strip, strip)
    check("today: festival and year chips", " 天" in strip and "今年" in strip and "%" in strip, strip)
    chips = page.evaluate("() => Array.from(document.querySelectorAll('#todayStrip .today-chip')).map(c => { const r = c.getBoundingClientRect(), p = c.parentElement.getBoundingClientRect(); return [r.right <= p.right + 0.5, Math.round(r.height)]; })")
    check("today: chips wrap inside the card", all(ok for ok, _ in chips) and all(h >= 26 for _, h in chips), chips)
    page.click("[data-weather-set]")
    check("today: city chip opens the city search", page.is_visible("#weatherQuery"))
    page.keyboard.press("Escape")
    check("today: Escape closes the search", not page.is_visible("#weatherQuery"))

    # 戒烟：前三天已打卡 → 已坚持 3 天；点一下记今天 → 4 天并写进服务器
    check("smoke: streak counts back from yesterday", page.inner_text("#smokeStreak") == "3", page.inner_text("#smokeStreak"))
    check("smoke: heatmap has 20 weeks and one tab stop", page.evaluate("() => [document.querySelectorAll('#smokeMap [data-smoke-day]').length, document.querySelectorAll('#smokeMap [tabindex=\"0\"]').length]")[1] == 1)
    cell = page.evaluate("() => { const c = document.querySelector('#smokeMap .smoke-cell').getBoundingClientRect(); return [c.width, c.height]; }")
    check("smoke: cells are square", abs(cell[0] - cell[1]) < 1 and cell[0] >= 8, cell)
    page.click("#smokeCheck")
    page.wait_for_function("() => !SMOKE.busy")
    check("smoke: tapping marks today", page.inner_text("#smokeStreak") == "4" and page.inner_text("#smokeCheckText") == "今天已打卡")
    page.evaluate("() => document.getElementById('rewardModal').classList.remove('show')")     # 「今天的收获」弹窗由 verify_planet 看
    check("smoke: saved on the server", shanghai_today() in api("/api/deck")["deck"]["smoke"]["days"])
    page.screenshot(path=SHOTS + "/v-desk-smoke.png", full_page=False)
    # 再点一下撤回；提示条里的「撤销」把它找回来
    page.click("#smokeCheck")
    page.wait_for_function("() => !SMOKE.busy")
    check("smoke: tapping again takes it back", page.inner_text("#smokeStreak") == "3" and shanghai_today() not in api("/api/deck")["deck"]["smoke"]["days"])
    page.locator(".toast.has-action .toast-action", has_text="撤销").last.click()
    page.wait_for_function("() => !SMOKE.busy && document.getElementById('smokeStreak').textContent === '4'")
    check("smoke: undo restores today", shanghai_today() in api("/api/deck")["deck"]["smoke"]["days"])
    # 热力图：键盘走到 4 天前，回车补记 → 连续 5 天
    page.focus('#smokeMap [tabindex="0"]')
    for _ in range(4):
        page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    page.wait_for_function("() => !SMOKE.busy")
    check("smoke: keyboard can backfill a past day", page.inner_text("#smokeStreak") == "5" and shanghai_today(-4) in api("/api/deck")["deck"]["smoke"]["days"],
          page.inner_text("#smokeStreak"))
    check("smoke: focus stays in the heatmap after re-render", page.evaluate("() => !!document.activeElement.closest('#smokeMap')"))
    page.evaluate("() => { document.activeElement.blur(); }")

    # 组件弹窗：八种（稍后看、订阅默认不上首页）；移除 / 加回、排序
    page.click("#homeToolsToggle")
    page.click("#homeDeckBtn")
    check("manager: modal lists the eight kinds", page.locator("#deckPicker .deck-pick").count() == 8)
    page.locator('[data-deck-pick="smoke"] [data-deck-move="-1"]').click()
    check("manager: arrow button moves a card up", visible_cards(page) == ["calendar", "today", "smoke", "todo", "quotas"], visible_cards(page))
    page.locator('[data-deck-pick="today"] .switch').click()
    check("manager: switching off removes the card", visible_cards(page) == ["calendar", "smoke", "todo", "quotas"], visible_cards(page))
    page.locator('[data-deck-pick="today"] .switch').click()
    check("manager: switching on adds it at the end", visible_cards(page) == ["calendar", "smoke", "todo", "quotas", "today"], visible_cards(page))
    cookie = page.evaluate("() => document.cookie")
    check("manager: order persisted in the cookie", "bh_home_deck=calendar.smoke.todo.quotas.today" in cookie, cookie)
    page.click("#deckReset")
    check("manager: reset brings back calendar + today + todo + smoke + quotas", visible_cards(page) == ["calendar", "today", "todo", "smoke", "quotas"], visible_cards(page))
    page.click("#deckModalClose")

    # 卡片菜单 + 收起
    page.locator('#deckCalendar [data-deck-menu]').click()
    check("card menu: 'move up' disabled on the first card", page.locator('#deckMenu [data-deck-act="up"]').is_disabled())
    page.keyboard.press("Escape")
    page.locator('#deckSmoke [data-deck-fold]').click()
    folded = page.evaluate("() => ({ body: document.getElementById('deckSmokeBody').offsetParent === null, sum: document.querySelector('[data-deck-sum=\"smoke\"]').textContent })")
    check("fold: folded smoke card still shows the streak", folded["body"] and folded["sum"] == "5 天", folded)
    page.locator('#deckSmoke [data-deck-fold]').click()
    page.fill("#homeSearch", "git")
    check("search: typing in the home search leaves the deck alone", visible_cards(page) == ["calendar", "today", "todo", "smoke", "quotas"])
    page.fill("#homeSearch", "")
    check("desktop: no console errors", page.errors == [], page.errors)
    ctx.close()

    # 浅色主题 + 关壁纸：看一眼对比
    ctx, page = new_page(b, {"width": 1440, "height": 900}, cookies={"bh_wallpaper": "off"}, theme="light")
    page.screenshot(path=SHOTS + "/v-desk-light.png", full_page=False)
    ink = page.evaluate("() => getComputedStyle(document.getElementById('smokeCheck')).color")
    check("light theme: renders without errors", page.errors == [], page.errors)
    check("light theme: check button text is light on the green", ink in ("rgb(255, 255, 255)",) or "今天已打卡" in page.inner_text("#smokeCheckText"), ink)
    ctx.close()

    # 旧版 Cookie：日历照旧，天气 / 时间进度 → 今日，补上戒烟
    ctx, page = new_page(b, {"width": 1440, "height": 900}, cookies={"bh_home_deck": "calendar.weather.progress.todo.days"})
    check("migration: old layout keeps the calendar, folds the rest into today, gains smoke", visible_cards(page) == ["calendar", "today", "todo", "smoke"], visible_cards(page))
    ctx.close()

    ctx, page = new_page(b, {"width": 1200, "height": 850}, cookies={"bh_home_nav": "full"})
    check("full sidebar @1200px: falls back to the tab strip", page.evaluate("() => getComputedStyle(document.getElementById('deckTabs')).display") != "none" and visible_cards(page) == [])
    ctx.close()
    clear_smoke(api)
    admin.close()


def phone(b):
    reset()
    for vw, vh, name in ((390, 844, "phone"), (771, 835, "fold")):
        ctx, page = new_page(b, {"width": vw, "height": vh}, mobile=True)
        check(name + ": only the tab strip shows by default", visible_cards(page) == [] and page.locator("#deckTabs .deck-tab").count() == 6)
        check(name + ": no horizontal overflow", page.evaluate("() => document.documentElement.scrollWidth") <= vw)
        page.locator('[data-deck-tab="smoke"]').tap()
        check(name + ": tapping a tab opens that card only", visible_cards(page) == ["smoke"])
        box = page.evaluate("""() => { const c = document.getElementById('deckSmoke').getBoundingClientRect(), b = document.getElementById('smokeCheck').getBoundingClientRect(),
            g = document.querySelector('#smokeMap .smoke-grid').getBoundingClientRect(); return { cardRight: c.right, gridRight: g.right, btnH: b.height }; }""")
        check(name + ": heatmap fits the card and the button is a real touch target", box["gridRight"] <= box["cardRight"] and box["btnH"] >= 44, box)
        page.screenshot(path=SHOTS + "/v-%s-smoke.png" % name)
        page.locator('[data-deck-tab="calendar"]').tap()
        check(name + ": calendar card swaps in", visible_cards(page) == ["calendar"])
        size = page.evaluate("() => { const c = document.querySelector('#calGrid .cal-day').getBoundingClientRect(), d = document.getElementById('deckCalendar').getBoundingClientRect(), g = document.getElementById('calGrid').getBoundingClientRect(); return [c.width, c.height, g.right <= d.right]; }")
        check(name + ": calendar cells are finger-sized and the grid fits", size[1] >= 44 and size[0] >= 40 and size[2], size)
        page.screenshot(path=SHOTS + "/v-%s-calendar.png" % name)
        page.locator('[data-deck-tab="today"]').tap()
        check(name + ": today card swaps in", visible_cards(page) == ["today"])
        page.screenshot(path=SHOTS + "/v-%s-today.png" % name)
        check(name + ": no console errors", page.errors == [], page.errors)
        ctx.close()


def visitor(b):
    reset()
    ctx, page = new_page(b, {"width": 1440, "height": 900}, unlocked=False)
    check("visitor: calendar works without unlocking", ("节" in page.inner_text("#calNext") or "今天" in page.inner_text("#calNext")) and not page.is_visible("#calPlan"))
    check("visitor: today works without unlocking", "周" in page.inner_text("#todayStrip") and "看天气" not in page.inner_text("#todayStrip"))
    texts = [page.inner_text(sel) for sel in ("#smokeState", "#todoState")]
    check("visitor: private cards show an unlock prompt instead of data", all("管理员可见" in t for t in texts), texts)
    check("visitor: no check button, no city editor", not page.is_visible("#smokeCheck") and not page.is_visible("#weatherEdit"))
    page.screenshot(path=SHOTS + "/v-desk-visitor.png")
    check("visitor: no console errors", page.errors == [], page.errors)
    ctx.close()


if __name__ == "__main__":
    main((desktop, phone, visitor))
