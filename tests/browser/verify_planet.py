# -*- coding: utf-8 -*-
"""戒烟星球的真实浏览器验证：长东西、日记、记根数、愿望火箭、烟头陨石、图鉴、开始日，以及手机 / 折叠屏上放得下、点得到、不乱动。"""
import json
import re

from verify import *   # noqa: F401,F403
from common import api as request, DATA
from verify_deck import new_page, shanghai_today

CONFIG = {"cigs_per_day": 20, "pack_price": 21}
VIEWS = (("phone", 390, 844), ("fold-outer", 345, 778), ("fold-inner", 711, 770), ("fold-wide", 770, 711))


def put_smoke(smoke):
    path = os.path.join(DATA, "deck.json")
    deck = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    deck["smoke"] = smoke
    with open(path, "w", encoding="utf-8") as f:
        json.dump(deck, f, ensure_ascii=False)


def read_smoke():
    return json.load(open(os.path.join(DATA, "deck.json"), encoding="utf-8"))["smoke"]


def days(first, last=0):
    return [shanghai_today(-k) for k in range(first, last - 1, -1)]


def sample(n, **more):
    """累计 n 个无烟日、今天还没打卡的一份数据。"""
    return dict(CONFIG, days=days(n, 1), **more)


def open_card(page):
    if page.locator('[data-deck-tab="smoke"]').is_visible() and not page.is_visible("#smokeBox"):
        page.locator('[data-deck-tab="smoke"]').click()
    page.locator("#deckSmoke").scroll_into_view_if_needed()
    page.wait_for_timeout(250)


def things(page):
    """星球上画出来的、属于每日目录的东西（彩蛋另算）。"""
    return page.evaluate("() => { const keys = SMOKE_CATALOG.items.map(i => i.key); return [...document.querySelectorAll('#planetStage [data-planet-item]')].filter(n => keys.includes(n.dataset.planetItem)).length; }")


def shot(page, name, sel="#deckSmoke"):
    page.locator(sel).screenshot(path=SHOTS + "/planet-%s.png" % name)


def growth(b):
    """打一次卡长一样东西；撤回就收回去；到关键天数换样子。"""
    reset()
    put_smoke(sample(6))
    ctx, page = new_page(b, {"width": 1440, "height": 900})
    open_card(page)
    check("card: six things on the planet, streak and title", things(page) == 6 and page.inner_text("#smokeStreak") == "6", page.inner_text("#smokeBox"))
    page.click("#smokeCheck")
    page.wait_for_function("() => !SMOKE.busy && HubPlanet.model().items.length === 7")
    check("check-in: the new thing pops in", things(page) == 7 and page.locator("#planetStage .pl-pop").count() >= 1)
    check("check-in: toast tells the planet changed", "星球变样了" in page.inner_text("#toasts"), page.inner_text("#toasts"))
    check("check-in: diary is about today", page.inner_text("#planetSay").startswith("今天"), page.inner_text("#planetSay"))
    page.wait_for_timeout(1000)
    still = page.evaluate("() => document.getElementById('deckSmoke').getAnimations({ subtree: true }).filter(a => a.playState === 'running').length")
    check("card: nothing keeps moving afterwards", still == 0, still)
    page.click("#smokeCheck")
    page.wait_for_function("() => !SMOKE.busy && HubPlanet.model().items.length === 6")
    check("undo: the thing goes away with the day", things(page) == 6 and len(read_smoke()["days"]) == 6)
    # 横着拖 = 转；点一下 = 说话
    box = page.locator("#planetStage").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    before = page.inner_text("#planetSay")
    page.mouse.move(x, y); page.mouse.down(); page.mouse.move(x + 90, y, steps=6); page.mouse.up()
    turn = page.get_attribute("#planetStage [data-planet-body]", "transform")
    check("globe: dragging sideways turns it", turn != "rotate(0.0)" and page.inner_text("#planetSay") == before, turn)
    page.mouse.click(x, y)
    page.wait_for_timeout(100)
    check("globe: a tap makes someone speak", "：" in page.inner_text("#planetSay"), page.inner_text("#planetSay"))
    check("growth: no console errors", page.errors == [], page.errors)
    ctx.close()


def stages(b):
    """每个阶段看一眼：深浅两套。"""
    # 看板子用：每张都等入场动画走完再拍，不然画面是半透明的。
    reset()
    looks = (("00-empty", {"days": []}), ("00-wait", dict(CONFIG, days=[], start=shanghai_today(3), goal={"name": "降噪耳机", "price": 1299})),
             ("01", sample(1)), ("07", sample(7)), ("18", sample(18, goal={"name": "降噪耳机", "price": 1299}, cravings=[{"at": shanghai_today(-k) + "T10:00:00", "ok": k % 4 != 0} for k in range(1, 14)])),
             ("45-smoked", dict(CONFIG, days=days(46, 3) + days(1, 1), counts={shanghai_today(-2): 6, shanghai_today(): 8}, goal={"name": "降噪耳机", "price": 500})),
             ("120", sample(120, got=[{"name": "耳机", "price": 1299, "date": shanghai_today(-9)}])), ("400", sample(400)))
    for theme in ("dark", "light"):
        ctx, page = new_page(b, {"width": 1440, "height": 900}, theme=theme)
        for name, smoke in looks:
            put_smoke(smoke)
            page.reload(wait_until="networkidle")
            page.wait_for_function("() => STATE_LOADED")
            open_card(page)
            page.wait_for_timeout(700)
            shot(page, "%s-%s" % (theme, name))
            if theme == "dark" and name == "00-wait":
                check("waiting: counts down to the chosen day", page.inner_text("#smokeStreak") == "3" and "天后开始" in page.inner_text("#smokeUnit") and "还有 3 天" in page.evaluate("() => deckSummary('smoke')"))
            if name == "120":
                wide = page.evaluate("() => { const c = document.getElementById('deckSmoke'); return c.scrollWidth - c.clientWidth; }")
                check(theme + ": card does not overflow", wide <= 0, wide)
        check(theme + ": no console errors", page.errors == [], page.errors)
        ctx.close()


def counting(b):
    """抽了几根：连点只发最后一次；把打卡换成根数能撤销；热力图多一种颜色。"""
    reset()
    put_smoke(sample(8))
    ctx, page = new_page(b, {"width": 1440, "height": 900})
    sent = []
    page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.url.endswith("/smoke/count") else None)
    open_card(page)
    page.click("#planetCountBtn")
    page.evaluate("() => { for (let i = 0; i < 4; i++) document.getElementById('planetCountMore').click(); document.getElementById('planetCountLess').click(); }")   # 一口气点完：机器忙时逐个点会超过停手的 600 毫秒
    page.wait_for_function("() => (STATE.deck.smoke.counts || {})[dayKey(todayNum())] === 3")
    page.wait_for_timeout(900)
    check("count: taps settle into one request", [s["count"] for s in sent] == [3], sent)
    check("count: saved, amber cell, header says so", read_smoke()["counts"] == {shanghai_today(): 3} and page.locator("#smokeMap .is-smoked.is-today").count() == 1 and "今天抽了 3 根" in page.inner_text("#deckSmokeMeta"))
    check("count: smoke shows up but stays thin", 0 < page.evaluate("() => HubPlanet.model().fog") < .3)
    page.click("#planetCountDay")
    check("count: yesterday is one tap away", page.inner_text("#planetCountDay") == "昨天" and page.inner_text("#planetCountNum") == "0")
    page.click("#planetCountMore")
    page.wait_for_selector(".toast.has-action")
    check("count: yesterday's check-in gave way", shanghai_today(-1) not in page.evaluate("() => STATE.deck.smoke.days"))
    page.locator(".toast.has-action .toast-action").last.click()
    page.wait_for_function("d => !SMOKE.busy && STATE.deck.smoke.days.includes(d)", arg=shanghai_today(-1))
    page.wait_for_timeout(300)
    check("count: undo brings the check-in back", shanghai_today(-1) in read_smoke()["days"] and shanghai_today(-1) not in read_smoke().get("counts", {}), read_smoke())
    shot(page, "count-open")
    page.evaluate("() => { document.getElementById('planetCountDay').click(); document.getElementById('planetCountMore').click(); document.getElementById('smokeCheck').click(); }")
    page.wait_for_function("d => !SMOKE.busy && STATE.deck.smoke.days.includes(d)", arg=shanghai_today())
    page.wait_for_timeout(900)
    check("count: a check-in right after ＋ wins", shanghai_today() in read_smoke()["days"] and shanghai_today() not in read_smoke().get("counts", {}), read_smoke())
    page.locator(".toast.has-action .toast-action").last.click()
    page.wait_for_function("() => (STATE.deck.smoke.counts || {})[dayKey(todayNum())] === 4")
    check("count: that can be undone too", read_smoke()["counts"][shanghai_today()] == 4)
    check("count: no console errors", page.errors == [], page.errors)
    ctx.close()


def wish(b):
    """愿望：从火箭那一行点进去设，攒够了领回来，摆到星球上。"""
    reset()
    put_smoke(sample(9))
    ctx, page = new_page(b, {"width": 1440, "height": 900})
    open_card(page)
    page.click("#planetTrack [data-planet-act=goal]")
    check("wish: the form opens on the wish field", page.evaluate("() => document.activeElement.id") == "smokeGoalInput")
    page.fill("#smokeGoalInput", "<b>键盘</b>")
    page.click("#smokeCfgSave")
    page.wait_for_timeout(200)
    check("wish: a price is required", page.is_visible("#smokeCfgForm") and "goal" not in read_smoke())
    page.fill("#smokeGoalPriceInput", "150")
    shot(page, "form")
    page.click("#smokeCfgSave")
    page.wait_for_selector("#planetTrack .is-there")
    check("wish: name is text, not markup", page.locator("#planetTrack b b").count() == 0 and "<b>键盘</b>到了" in page.inner_text("#planetTrack"))
    shot(page, "wish-there")
    page.click("#planetTrack [data-planet-act=claim]")
    page.wait_for_selector("#planetStage [data-planet-gift]")
    check("wish: moved onto the planet and money spent", read_smoke()["got"][0]["price"] == 150 and "goal" not in read_smoke() and page.evaluate("() => HubPlanet.model().got.length") == 1)
    page.click("#smokeCfgBtn")
    page.fill("#smokeStartInput", shanghai_today(5))
    page.click("#smokeCfgSave")
    page.wait_for_function("() => !SMOKE.cfgOpen")
    check("start day: saved", read_smoke().get("start") == shanghai_today(5))
    check("wish: no console errors", page.errors == [], page.errors)
    ctx.close()


def craving(b):
    """烟头陨石：时钟拨快走完 3 分钟；中途关掉不记；没扛住给一个「记 1 根」。"""
    reset()
    put_smoke(sample(9))
    ctx, page = new_page(b, {"width": 1440, "height": 900})
    open_card(page)
    page.click("#cravingBtn")
    page.wait_for_timeout(1500)
    check("craving: clock runs, breathing in", page.inner_text("#cravingTime").startswith("2:5") and "吸气" in page.inner_text("#cravingBreath"), page.inner_text("#cravingModal"))
    page.wait_for_timeout(2300)
    shot(page, "craving-in", "#cravingModal .modal")
    page.mouse.click(8, 8)
    check("craving: a stray tap outside does not close it", page.is_visible("#cravingModal"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    check("craving: leaving early records nothing", not page.is_visible("#cravingModal") and "cravings" not in read_smoke())
    page.evaluate("() => { const real = Date.now; Date.now = () => real() + (window.__skip || 0); }")
    page.click("#cravingBtn")
    page.wait_for_timeout(300)
    page.evaluate("() => { window.__skip = 179500; }")
    page.wait_for_function("() => document.getElementById('cravingTitle').textContent === '3 分钟到了'")
    check("craving: three minutes earn a grain of stardust", [c["ok"] for c in read_smoke()["cravings"]] == [True] and page.locator("#cravingGlobe .pl-ring circle").count() == 1)
    page.wait_for_timeout(900)
    shot(page, "craving-won", "#cravingModal .modal")
    page.click("#cravingWon")
    check("craving: closed after taking it", not page.is_visible("#cravingModal") and len(read_smoke()["cravings"]) == 1)
    page.wait_for_timeout(1100)
    page.click("#cravingBtn")
    page.wait_for_timeout(300)
    page.click("#cravingLost")
    page.wait_for_selector(".toast.has-action")
    check("craving: losing leaves a crater, not a scolding", [c["ok"] for c in read_smoke()["cravings"]] == [True, False] and page.locator("#planetStage [data-planet-crater=pit]").count() == 1, read_smoke()["cravings"])
    page.locator(".toast.has-action .toast-action").last.click()
    page.wait_for_function("() => (STATE.deck.smoke.counts || {})[dayKey(todayNum())] === 1")
    page.wait_for_timeout(900)
    check("craving: one tap logs the cigarette", read_smoke()["counts"] == {shanghai_today(): 1})
    check("craving: no console errors", page.errors == [], page.errors)
    ctx.close()


def dex(b):
    reset()
    put_smoke(sample(18, got=[{"name": "耳机", "price": 299, "date": shanghai_today(-2)}], cravings=[{"at": shanghai_today(-1) + "T%02d:%02d:00" % (21, k), "ok": True} for k in range(11)]))
    for theme in ("dark", "light"):
        ctx, page = new_page(b, {"width": 1440, "height": 900}, theme=theme)
        open_card(page)
        page.click("#planetDex")
        page.wait_for_timeout(400)
        check(theme + " dex: 18 known, the rest are silhouettes without names", page.locator("#planetDexBody .dex-grid button.dex-cell").count() == 18 and page.locator("#planetDexBody .dex-grid .is-locked").count() == 30 and page.locator("#planetDexBody .dex-grid .is-locked span").first.inner_text() == "？？？")
        page.locator("#planetDexBody button.dex-cell").nth(3).click()
        check(theme + " dex: tapping one lets it speak", "：" in page.inner_text("#planetDexSay"))
        shot(page, "dex-" + theme, "#planetModal .modal")
        page.evaluate("() => { const b = document.getElementById('planetDexBody'); b.scrollTop = b.scrollHeight; }")
        page.wait_for_timeout(100)
        shot(page, "dex-end-" + theme, "#planetModal .modal")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        check(theme + " dex: Esc closes it", not page.is_visible("#planetModal"))
        check(theme + " dex: no console errors", page.errors == [], page.errors)
        ctx.close()


def touch(b):
    """手机和折叠屏：放得下、点得到、手指横拖转星球、竖着划还是滚页面。"""
    reset()
    put_smoke(sample(18, goal={"name": "降噪耳机", "price": 1299}))
    for name, w, h in VIEWS:
        ctx, page = new_page(b, {"width": w, "height": h}, mobile=True)
        open_card(page)
        page.click("#planetCountBtn")
        page.wait_for_timeout(150)
        shot(page, name)
        bad = page.evaluate("""() => { const card = document.getElementById('deckSmoke').getBoundingClientRect();
            return ['planetStage', 'planetSay', 'planetTrack', 'smokeCheck', 'cravingBtn', 'planetCount', 'planetMore', 'smokeMap'].filter(id => { const r = document.getElementById(id).getBoundingClientRect(); return r.width && (r.right > card.right + 1 || r.left < card.left - 1); }); }""")
        check(name + ": everything fits in the card", bad == [], bad)
        small = page.evaluate("() => ['smokeCheck', 'cravingBtn', 'planetCountLess', 'planetCountMore', 'planetCountDay'].filter(id => document.getElementById(id).getBoundingClientRect().height < 44)")
        check(name + ": real touch targets", small == [], small)
        check(name + ": page does not scroll sideways", page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"))
        check(name + ": vertical swipes still scroll", page.evaluate("() => getComputedStyle(document.getElementById('planetStage')).touchAction") == "pan-y")
        page.click("#planetDex")
        page.wait_for_timeout(400)
        shot(page, name + "-dex", "#planetModal .modal")
        geo = page.evaluate("() => { const m = document.querySelector('#planetModal .modal').getBoundingClientRect(), b = document.getElementById('planetDexBody'); return [m.top >= 0 && m.bottom <= innerHeight + 1, b.clientHeight, b.scrollHeight > b.clientHeight]; }")
        check(name + ": dex fits and its list scrolls", geo[0] and geo[1] >= 120 and geo[2], geo)
        page.evaluate("() => document.getElementById('planetClose').click()")
        page.click("#cravingBtn")
        page.wait_for_timeout(700)
        shot(page, name + "-craving", "#cravingModal .modal")
        geo = page.evaluate("() => { const m = document.querySelector('#cravingModal .modal'), r = m.getBoundingClientRect(), b = document.getElementById('cravingWon').getBoundingClientRect(); return [r.top, r.bottom, b.bottom, innerHeight, m.scrollHeight - m.clientHeight]; }")
        check(name + ": craving buttons are on screen without scrolling", geo[2] <= geo[3] and geo[4] <= 1, geo)
        page.evaluate("() => document.getElementById('cravingClose').click()")
        check(name + ": no console errors", page.errors == [], page.errors)
        ctx.close()


if __name__ == "__main__":
    main((growth, stages, counting, wish, craving, dex, touch))
