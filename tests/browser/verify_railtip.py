# -*- coding: utf-8 -*-
"""图标栏即时提示的浏览器验证。"""
import sys
from verify import *   # noqa: F401,F403

TIP = "() => { const t = document.getElementById('railTip'); const r = t.getBoundingClientRect(); return { hidden: t.hidden, text: t.textContent, left: r.left, top: r.top, h: r.height, right: r.right }; }"


def rail(b):
    reset()
    ctx, page = open_page(b, 1440, 900, cookies={"bh_home_nav": "rail"})
    item = page.locator('.tab[data-view="checkin"]')   # 侧栏只剩一级入口（分组在收藏页顶上的分段条里）
    name = item.locator(".tab-text").text_content()
    title0 = item.get_attribute("title")
    box = item.bounding_box()
    item.hover(); page.wait_for_timeout(60)
    check("悬停 60ms：还没出（有 120ms 防抖，划过不闪）", page.evaluate(TIP)["hidden"])
    page.wait_for_timeout(260)
    tip = page.evaluate(TIP)
    check("悬停 ~300ms 内出提示，文字 = 入口名", not tip["hidden"] and tip["text"] == name, (tip, name))
    check("提示在图标右侧、垂直居中、没被侧栏裁掉", tip["left"] >= box["x"] + box["width"] + 6 and abs((tip["top"] + tip["h"] / 2) - (box["y"] + box["height"] / 2)) <= 2 and tip["left"] > 72, (tip, box))
    check("显示期间原生 title 暂存、aria-label 顶上", item.get_attribute("title") is None and item.get_attribute("aria-label") == title0)
    shot(page, "P8-rail-tip")
    page.mouse.move(700, 450); page.wait_for_timeout(120)
    check("移开：提示收起，title 还原、自带的 aria-label 原样", page.evaluate(TIP)["hidden"] and item.get_attribute("title") == title0 and item.get_attribute("aria-label") == name)
    # 顶层入口
    page.locator('.tab[data-view="settings"]').hover(); page.wait_for_timeout(300)
    check("顶层入口也有提示", page.evaluate(TIP)["text"] == "系统设置" and not page.evaluate(TIP)["hidden"], page.evaluate(TIP))
    page.mouse.move(700, 450); page.wait_for_timeout(120)
    check("自带 aria-label 的入口还原后不丢 aria-label", page.locator('.tab[data-view="settings"]').get_attribute("aria-label") == "系统设置")
    # 键盘
    page.locator("#homeSearch").focus()
    page.keyboard.press("Shift+Tab"); page.keyboard.press("Shift+Tab"); page.keyboard.press("Shift+Tab")
    for _ in range(40):   # 往回先经过收藏页顶上那排分组标签，再到侧栏
        if page.evaluate("() => !!document.activeElement.closest('.sidebar .tab, .sidebar .omni-trigger')"): break
        page.keyboard.press("Shift+Tab")
    page.wait_for_timeout(120)
    tip = page.evaluate(TIP)
    focused = page.evaluate("() => document.activeElement.className")
    check("键盘聚焦到侧栏入口：立即出提示", not tip["hidden"] and tip["text"], (tip, focused))
    page.keyboard.press("Escape"); page.wait_for_timeout(80)
    check("Esc 收起提示", page.evaluate(TIP)["hidden"])
    # 点击：提示让路，导航照常
    item.hover(); page.wait_for_timeout(300); item.click(); page.wait_for_timeout(300)
    check("点击后提示收起，页面切到该入口", page.evaluate(TIP)["hidden"] and page.evaluate("() => currentViewName()") == "checkin")
    page.wait_for_timeout(300)
    check("点击后指针没动：同一项不再弹提示", page.evaluate(TIP)["hidden"])
    page.mouse.move(700, 450); page.wait_for_timeout(80); item.hover(); page.wait_for_timeout(300)
    check("移开再回来：提示恢复", not page.evaluate(TIP)["hidden"])
    page.mouse.move(700, 450); page.wait_for_timeout(80)
    ctx.close()
    # 浅色、无壁纸
    ctx, page = open_page(b, 1440, 900, cookies={"bh_home_nav": "rail", "bh_theme": "light", "bh_wallpaper": "off"})
    page.locator('.tab[data-view="checkin"]').hover(); page.wait_for_timeout(300)
    check("浅色主题：提示仍是深底浅字", page.evaluate("() => getComputedStyle(document.getElementById('railTip')).backgroundColor") == "rgb(27, 30, 37)" and not page.evaluate(TIP)["hidden"])
    shot(page, "P9-rail-tip-light")
    ctx.close()
    # 完整侧栏：文字看得见 → 不出
    ctx, page = open_page(b, 1440, 900, cookies={"bh_home_nav": "full"})
    it = page.locator('.tab[data-view="checkin"]'); t0 = it.get_attribute("title")
    it.hover(); page.wait_for_timeout(320)
    check("完整侧栏：不出提示，title 不动", page.evaluate(TIP)["hidden"] and it.get_attribute("title") == t0)
    ctx.close()
    # 手机：底部标签栏，触摸不出
    ctx, page = open_page(b, 390, 844, mobile=True)
    page.locator('.tab[data-view="settings"]').tap(); page.wait_for_timeout(320)
    check("手机触摸：不出提示", page.evaluate(TIP)["hidden"])
    ctx.close()


# 当前项底色（滑块）和当前项之间四条边的最大偏差；没有滑块时回 null。
NAV_PILL_GAP = """() => { const a = document.querySelector('.tabs .tab.active').getBoundingClientRect(), p = document.querySelector('.cine-nav-pill').getBoundingClientRect();
  return a.width && p.width ? Math.max(...['left', 'top', 'right', 'bottom'].map(k => Math.abs(a[k] - p[k]))) : null; }"""
# 页脚按钮排得最挤的情形：「改界面」也在。回胶囊里文字被裁掉的像素数，和页脚有没有顶出侧栏。
LOCK_PILL_FIT = """() => { document.getElementById('designOpen').hidden = false;
  const pill = document.getElementById('lockPill'), text = pill.querySelector('span').getBoundingClientRect(), box = pill.getBoundingClientRect();
  const foot = document.querySelector('.sidebar-foot'), pad = parseFloat(getComputedStyle(pill).paddingRight);
  return { text: pill.textContent, cut: text.right - (box.right - pad), over: foot.scrollWidth - foot.clientWidth }; }"""


def sidebar_toggle(b):
    """收起 / 展开侧栏：当前项的底色跟着变宽变窄，页脚的解锁状态不被裁。"""
    reset()
    for w, h, touch in ((1440, 900, False), (1024, 768, True), (771, 835, True)):
        for theme in ("light", "dark"):
            tag = "%d %s" % (w, theme)
            ctx, page = open_page(b, w, h, mobile=touch, cookies={"bh_home_nav": "rail", "bh_theme": theme})
            check(tag + " 图标栏：底色包住当前项", page.evaluate(NAV_PILL_GAP) <= 1, page.evaluate(NAV_PILL_GAP))
            page.locator("#navToggle").click(); page.wait_for_timeout(700)
            check(tag + " 展开后：底色铺满整行", page.evaluate(NAV_PILL_GAP) <= 1 and page.locator(".cine-nav-pill").bounding_box()["width"] > 150, page.evaluate(NAV_PILL_GAP))
            fit = page.evaluate(LOCK_PILL_FIT)
            check(tag + " 展开后：「已解锁」显示完整", fit["text"] == "已解锁" and fit["cut"] <= 0.5 and fit["over"] <= 0, fit)
            shot(page, "P10-sidebar-%d-%s" % (w, theme))
            page.locator("#navToggle").click(); page.wait_for_timeout(700)
            check(tag + " 再收起：底色收回图标大小", page.evaluate(NAV_PILL_GAP) <= 1 and page.locator(".cine-nav-pill").bounding_box()["width"] < 60, page.evaluate(NAV_PILL_GAP))
            ctx.close()
    for w in (1440, 1024):
        ctx, page = open_page(b, w, 900, unlocked=False, cookies={"bh_home_nav": "full"})
        fit = page.evaluate(LOCK_PILL_FIT)
        check("%d 未解锁：「点击解锁」显示完整" % w, fit["text"] == "点击解锁" and fit["cut"] <= 0.5 and fit["over"] <= 0, fit)
        ctx.close()


if __name__ == "__main__":
    main((rail, sidebar_toggle))
