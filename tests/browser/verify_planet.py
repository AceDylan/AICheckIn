# -*- coding: utf-8 -*-
"""戒烟星球的真实浏览器验证：长东西、日记、上一根计时、收获、拆盒子换装、三件小事、愿望火箭、烟头陨石、图鉴、开始日，以及手机 / 折叠屏上放得下、点得到、不乱动。"""
import datetime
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


def ago(minutes):
    """几分钟前（上海时间），接口用的写法。"""
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=8) - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S")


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
    page.wait_for_selector("#rewardModal.show")
    won = page.inner_text("#rewardModal")
    check("check-in: the day's haul is listed", all(w in won for w in ("今天的收获", "经验", "星球变样了", "成就：", "升到 Lv.")), won)
    page.wait_for_timeout(1000)
    shot(page, "reward", "#rewardModal .modal")
    page.click("#rewardOther")
    check("check-in: put away, the box waits on the card", not page.is_visible("#rewardModal") and page.is_visible("#planetBox"))
    check("check-in: diary is about today", page.inner_text("#planetSay").startswith("今天"), page.inner_text("#planetSay"))
    page.wait_for_timeout(1000)
    still = page.evaluate("() => document.getElementById('deckSmoke').getAnimations({ subtree: true }).filter(a => a.playState === 'running').length")
    check("card: nothing keeps moving afterwards", still == 0, still)
    page.locator("#smokeMap [data-smoke-day]:not(.lv-1):not(.lv-2)").nth(-2).focus()
    page.keyboard.press("Enter")
    page.wait_for_function("() => !SMOKE.busy && HubPlanet.model().items.length === 8")
    check("backfill: a past day never opens the window", not page.is_visible("#rewardModal") and "补记" in page.inner_text("#toasts"), page.inner_text("#toasts"))
    page.keyboard.press("Enter")
    page.wait_for_function("() => !SMOKE.busy && HubPlanet.model().items.length === 7")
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
    looks = (("00-empty", {"days": []}), ("00-5h", dict(CONFIG, days=[], last=ago(310))), ("00-20m", dict(CONFIG, days=[], last=ago(25))), ("00-30h", dict(CONFIG, days=[], last=ago(1800))),
             ("03", sample(3, last=ago(3 * 1440 + 200))), ("10", sample(10, opened=3, wear={"pal": "astro", "sea": "mint"})), ("00-wait", dict(CONFIG, days=[], start=shanghai_today(3), goal={"name": "降噪耳机", "price": 1299})),
             ("01", sample(1)), ("07", sample(7)), ("18", sample(18, goal={"name": "降噪耳机", "price": 1299}, cravings=[{"at": shanghai_today(-k) + "T10:00:00", "ok": k % 4 != 0} for k in range(1, 14)])),
             ("45", dict(CONFIG, days=days(46, 3) + days(1, 1), goal={"name": "降噪耳机", "price": 500})),
             ("60", sample(60, opened=43, wear={"pal": "cube", "ring": "rainring", "sky": "galaxy", "land": "sakuraland", "air": "peach"})), ("200", sample(200, opened=43, wear={"pal": "catstar", "sky": "lamps", "land": "maple", "sea": "dusk", "ring": "double"})),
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


def clock(b):
    """上一根：报一下就开始计时，按分钟走、到站说一声，隔天没打卡的能一次补上。"""
    reset()
    put_smoke(dict(CONFIG, days=[]))
    ctx, page = new_page(b, {"width": 1440, "height": 900})
    open_card(page)
    page.click("#planetStops [data-game-act=last]")
    check("clock: asks when the last one was", page.is_visible("#planetLast") and not page.is_visible("#planetLastStop"))
    shot(page, "last")
    page.click("#planetLast [data-last-ago='60']")
    page.wait_for_function("() => STATE.deck.smoke.last && !SMOKE.busy")
    check("clock: counts in hours, first stops reached", page.inner_text("#smokeStreak") == "1" and "小时" in page.inner_text("#smokeUnit") and page.locator("#planetStops .is-on").count() == 2 and "两小时" in page.inner_text("#planetStops"), page.inner_text("#smokeBox"))
    page.wait_for_timeout(300)
    page.evaluate("() => { const real = CAL.now; CAL.now = () => new Date(+real() + 61 * 60000); deckTick(); }")
    check("clock: arriving is announced once", "到站「两小时」" in page.inner_text("#toasts") and page.locator("#planetStops .is-on").count() == 3, page.inner_text("#toasts"))
    page.click("#planetLastBtn")
    page.click("#planetLastStop")
    page.wait_for_function("() => !STATE.deck.smoke.last && !SMOKE.busy")
    check("clock: can be switched off, the record stays", read_smoke()["far"] >= 120 and "从上一根开始计时" in page.inner_text("#planetStops"), read_smoke())
    put_smoke(dict(CONFIG, days=[], start=shanghai_today()))
    page.reload(wait_until="networkidle")
    page.wait_for_function("() => STATE_LOADED")
    check("clock: starts by itself at midnight of the chosen day", "没抽" in page.inner_text("#smokeUnit") and page.evaluate("() => HubPlanet.model().since") == shanghai_today() + "T00:00:00", page.inner_text("#smokeUnit"))
    put_smoke(dict(CONFIG, days=[], last=ago(3 * 1440 + 30)))
    page.reload(wait_until="networkidle")
    page.wait_for_function("() => STATE_LOADED")
    open_card(page)
    page.click("#planetStops [data-game-act=fill]")
    page.wait_for_selector("#rewardModal.show")
    check("clock: days it ran through can be filled in at once", len(read_smoke()["days"]) in (2, 3) and "补上了" in page.inner_text("#rewardTitle"), read_smoke())
    page.keyboard.press("Escape")
    check("clock: no console errors", page.errors == [], page.errors)
    ctx.close()


def boxes(b):
    """升级得盒子：拆开、试穿、换上；图鉴里能换别的、能脱掉；三件小事点一下就算。"""
    reset()
    put_smoke(sample(2))
    ctx, page = new_page(b, {"width": 1440, "height": 900})
    open_card(page)
    n = page.evaluate("() => HubPlanet.model().boxes")
    check("box: a few are waiting after two days", n >= 5 and "有 %d 个盒子" % n in page.inner_text("#planetBox"), n)
    page.click("#planetBox")
    page.wait_for_timeout(1300)
    shot(page, "box", "#rewardModal .modal")
    page.click("#rewardMain")
    page.wait_for_selector("#rewardStage.is-open")
    gift = page.evaluate("() => SMOKE_CATALOG.gifts[0]")
    check("box: opened, named, tried on but not worn yet", read_smoke()["opened"] == 1 and "wear" not in read_smoke() and gift["name"] in page.inner_text("#rewardTitle"))
    page.wait_for_timeout(1000)
    shot(page, "box-open", "#rewardModal .modal")
    page.click("#rewardMain")
    page.wait_for_function("() => STATE.deck.smoke.wear")
    check("box: worn, next one is up", read_smoke()["wear"] == {gift["slot"]: gift["key"]} and page.is_visible("#rewardStage.is-box"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    check("box: Esc keeps the rest for later", page.evaluate("() => HubPlanet.model().boxes") >= n - 1 and not page.is_visible("#rewardModal"))
    page.click("#planetDex")
    page.click("#planetDexTabs [data-dex-tab=wear]")
    page.wait_for_timeout(300)
    shot(page, "wear", "#planetModal .modal")
    page.click("#planetDexBody [data-game-wear='%s:']" % gift["slot"])
    page.wait_for_function("() => !STATE.deck.smoke.wear")
    check("wear: can be taken off, focus stays put", "wear" not in read_smoke() and page.evaluate("() => document.activeElement.dataset.gameWear") == gift["slot"] + ":")
    page.click("#planetDexTabs [data-dex-tab=medals]")
    check("medals: one row per series with progress", page.locator("#planetDexBody .medal-row").count() == 15 and "下一枚" in page.inner_text("#planetDexBody"))
    shot(page, "medals", "#planetModal .modal")
    page.evaluate("() => document.getElementById('planetClose').click()")
    before = page.evaluate("() => HubPlanet.model().exp")
    for i in range(3):
        page.locator("#planetTasks button").nth(i).click()
        page.wait_for_function("k => !SMOKE.busy && document.querySelectorAll('#planetTasks [aria-pressed=true]').length === k", arg=i + 1)
    check("tasks: three ticks saved and paid", len(read_smoke()["tasks"][shanghai_today()]) == 3 and page.evaluate("() => HubPlanet.model().exp") >= before + 40, read_smoke()["tasks"])
    page.locator("#planetTasks button").first.click()
    page.wait_for_function("() => !SMOKE.busy && document.querySelectorAll('#planetTasks [aria-pressed=true]').length === 2")
    check("tasks: a tick can be taken back", len(read_smoke()["tasks"][shanghai_today()]) == 2)
    page.wait_for_timeout(400)
    still = page.evaluate("() => document.getElementById('deckSmoke').getAnimations({ subtree: true }).filter(a => a.playState === 'running').length")
    check("boxes: nothing keeps moving afterwards", still == 0, still)
    check("boxes: no console errors", page.errors == [], page.errors)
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
    """烟头陨石：时钟拨快走完 3 分钟；中途关掉不记；没扛住就从头计时。"""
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
    sky = page.locator("#cravingSky").bounding_box()
    for k in range(5):
        page.mouse.click(sky["x"] + sky["width"] * .7, sky["y"] + sky["height"] * .3)
    page.focus("#cravingMeteor")
    page.keyboard.press("Enter")
    check("craving: every tap knocks a piece off, keyboard too", "6 块" in page.inner_text("#cravingHits"), page.inner_text("#cravingHits"))
    page.evaluate("() => { window.__skip = 95000; }")
    page.wait_for_function("() => document.querySelectorAll('#cravingPips .is-on').length === 3")
    page.wait_for_timeout(700)
    shot(page, "craving-hits", "#cravingModal .modal")
    page.evaluate("() => { window.__skip = 179500; }")
    page.wait_for_function("() => document.getElementById('cravingTitle').textContent === '3 分钟到了'")
    check("craving: three minutes earn a grain of stardust", [(c["ok"], c["hit"]) for c in read_smoke()["cravings"]] == [(True, 6)] and page.locator("#cravingGlobe .pl-ring circle").count() == 1)
    check("craving: tells what it was worth", "经验" in page.inner_text("#cravingTip") and "敲下 6 块，新纪录" in page.inner_text("#cravingTip"), page.inner_text("#cravingTip"))
    page.wait_for_timeout(900)
    shot(page, "craving-won", "#cravingModal .modal")
    page.click("#cravingWon")
    check("craving: closed after taking it", not page.is_visible("#cravingModal") and len(read_smoke()["cravings"]) == 1)
    page.wait_for_timeout(1100)
    page.click("#cravingBtn")
    page.wait_for_timeout(300)
    page.click("#cravingLost")
    page.wait_for_function("() => document.getElementById('toasts').textContent.includes('计时从头开始')")
    check("craving: losing leaves a crater and starts the clock over", [c["ok"] for c in read_smoke()["cravings"]] == [True, False] and page.locator("#planetStage [data-planet-crater=pit]").count() == 1 and read_smoke()["last"][:10] == shanghai_today(), read_smoke())
    check("craving: the card counts from now, what grew stays", "没抽" in page.inner_text("#smokeUnit") and things(page) == 9, page.inner_text("#smokeUnit"))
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
        shot(page, "dex-road-" + theme, "#planetModal .modal")
        check(theme + " dex: 22 stages, 8 passed", (page.locator(".dex-road li").count(), page.locator(".dex-road .is-on").count()) == (22, 8))
        page.click("#planetDexTabs [data-dex-tab=folk]")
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
        shot(page, name)
        bad = page.evaluate("""() => { const card = document.getElementById('deckSmoke').getBoundingClientRect();
            return ['planetStage', 'planetStops', 'planetSay', 'planetBox', 'planetTasks', 'planetTrack', 'smokeCheck', 'cravingBtn', 'planetMore', 'smokeMap'].filter(id => { const r = document.getElementById(id).getBoundingClientRect(); return r.width && (r.right > card.right + 1 || r.left < card.left - 1); }); }""")
        check(name + ": everything fits in the card", bad == [], bad)
        small = page.evaluate("() => ['smokeCheck', 'cravingBtn', 'planetBox'].map(id => document.getElementById(id)).concat(...document.querySelectorAll('#planetTasks button')).filter(n => n.getBoundingClientRect().height < 44).map(n => n.id || n.textContent)")
        check(name + ": real touch targets", small == [], small)
        check(name + ": page does not scroll sideways", page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"))
        check(name + ": vertical swipes still scroll", page.evaluate("() => getComputedStyle(document.getElementById('planetStage')).touchAction") == "pan-y")
        page.click("#planetDex")
        page.wait_for_timeout(400)
        shot(page, name + "-dex", "#planetModal .modal")
        geo = page.evaluate("() => { const m = document.querySelector('#planetModal .modal').getBoundingClientRect(), b = document.getElementById('planetDexBody'); return [m.top >= 0 && m.bottom <= innerHeight + 1, b.clientHeight, b.scrollHeight > b.clientHeight]; }")
        check(name + ": dex fits and its list scrolls", geo[0] and geo[1] >= 120 and geo[2], geo)
        page.click("#planetDexTabs [data-dex-tab=medals]")
        page.wait_for_timeout(200)
        shot(page, name + "-medals", "#planetModal .modal")
        page.evaluate("() => document.getElementById('planetClose').click()")
        page.click("#cravingBtn")
        page.wait_for_timeout(700)
        shot(page, name + "-craving", "#cravingModal .modal")
        geo = page.evaluate("() => { const m = document.querySelector('#cravingModal .modal'), r = m.getBoundingClientRect(), b = document.getElementById('cravingWon').getBoundingClientRect(); return [r.top, r.bottom, b.bottom, innerHeight, m.scrollHeight - m.clientHeight]; }")
        check(name + ": craving buttons are on screen without scrolling", geo[2] <= geo[3] and geo[4] <= 1, geo)
        page.evaluate("() => document.getElementById('cravingClose').click()")
        page.click("#planetBox")
        page.wait_for_timeout(500)
        page.click("#rewardMain")
        page.wait_for_selector("#rewardStage.is-open")
        page.wait_for_timeout(900)
        shot(page, name + "-box", "#rewardModal .modal")
        geo = page.evaluate("() => { const m = document.querySelector('#rewardModal .modal').getBoundingClientRect(), b = document.getElementById('rewardMain').getBoundingClientRect(); return [m.top, b.bottom, b.height, innerHeight]; }")
        check(name + ": box fits with its buttons in reach", geo[0] >= 0 and geo[1] <= geo[3] and geo[2] >= 44, geo)
        page.click("#rewardOther")
        page.evaluate("() => document.getElementById('rewardClose').click()")
        check(name + ": no console errors", page.errors == [], page.errors)
        ctx.close()


if __name__ == "__main__":
    main((growth, stages, clock, boxes, wish, craving, dex, touch))
