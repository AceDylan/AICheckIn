# -*- coding: utf-8 -*-
"""「改界面」的真实浏览器回归：点选元素时页面自己的按钮、链接不能被触发，选中的描述要对，需求要原样到「AI 聊天」。

    python tests/browser/verify_design.py                # 全部
    python tests/browser/verify_design.py desktop send   # 只跑点名的几段
"""
import os
import secrets
import sys

from common import *   # noqa: F401,F403
import verify_ask as ask
import verify_gate as gate
from verify_ask import RESULTS, check, model_in, prompt_in, ready

MODEL = "hermes-agent"


def start(page, mobile=False):
    if mobile:
        page.click("#navMore")
        page.click("#designOpenMore")
    else:
        page.click("#designOpen")
    page.wait_for_selector("#designBar:not([hidden])", timeout=8000)


def hint(page):
    return page.inner_text("#designHint")


def centre(page, selector):
    page.locator(selector).first.scroll_into_view_if_needed()   # 组件在图标下面，矮窗口里可能在首屏以外
    box = page.locator(selector).first.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def shot(page, name):
    page.screenshot(path=os.path.join(SHOTS, "design-%s.png" % name))


def locked(b):
    ctx = new_context(b, 1280, 900, unlocked=False)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    check("没解锁：没有「改界面」入口", page.evaluate("() => document.getElementById('designOpen').hidden && document.getElementById('designOpenMore').hidden"))
    ctx.close()


def desktop(b):
    ctx = new_context(b, 1440, 900)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    check("解锁后侧栏底部有「改界面」", page.is_visible("#designOpen"))
    check("没用到之前不加载点选脚本", page.evaluate("() => typeof window.HubDesign") == "undefined")
    start(page)

    # 点链接 / 按钮只会选中，不会打开或触发
    before = (page.url, len(ctx.pages), page.evaluate("() => document.documentElement.getAttribute('data-theme')"))
    page.mouse.click(*centre(page, "#homeList a[href]"))
    page.wait_for_timeout(200)
    check("点收藏图标：选中了，没有打开网址", page.is_visible("#designFrame") and len(ctx.pages) == before[1] and page.url == before[0], hint(page))
    page.mouse.click(*centre(page, "#themeToggle"))
    page.wait_for_timeout(200)
    check("点主题按钮：选中了，主题没变", page.evaluate("() => document.documentElement.getAttribute('data-theme')") == before[2] and "切换主题" in hint(page), hint(page))
    frame, box = page.locator("#designFrame").bounding_box(), page.locator("#themeToggle").bounding_box()
    check("高亮框套在选中的按钮上（不是里面的图标线条）", abs(frame["x"] - box["x"]) < 1.5 and abs(frame["width"] - box["width"]) < 1.5, (frame, box))
    page.click("#designUp")
    check("「选大一层」选到外面那层", page.locator("#designFrame").bounding_box()["width"] > frame["width"] or page.locator("#designFrame").bounding_box()["height"] > frame["height"])
    page.keyboard.press("Escape")
    check("Esc 退出点选，页面恢复正常", not page.is_visible("#designBar") and not page.is_visible("#designFrame")
          and not page.evaluate("() => document.documentElement.classList.contains('design-picking')"))
    page.click("#themeToggle")
    check("退出后主题按钮照常能用", page.evaluate("() => document.documentElement.getAttribute('data-theme')") != before[2])

    # 弹窗里的东西：先操作页面，再继续选
    start(page)
    page.click("#designPause")
    page.keyboard.press("?")
    page.wait_for_selector("#keysModal.show")
    page.click("#designPause")
    page.mouse.click(*centre(page, "#keysClose"))
    page.wait_for_timeout(150)
    check("先操作页面 → 继续选：弹窗里的按钮能选中，弹窗没关", "弹窗" in hint(page) and page.is_visible("#keysModal"), hint(page))
    shot(page, "modal-1440")
    page.click("#designQuit")
    page.click("#keysClose")

    ctx.close()


def send(b, halo):
    ctx = new_context(b, 1440, 900)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    start(page)
    page.mouse.click(*centre(page, "#deckCalendarTitle"))
    page.click("#designUp")
    page.click("#designUp")
    shot(page, "picked-1440")
    page.click("#designNext")
    page.wait_for_selector("#designModal.show")
    page.click("#designPlan")
    check("没写需求：留在弹窗里提醒", page.is_visible("#designModal") and "先写" in page.inner_text("#designNote"))
    page.fill("#designText", "很" * 400)
    check("太长：两个发送按钮都按不动，并说超了多少", page.is_disabled("#designPlan") and page.is_disabled("#designDirect") and "超出" in page.inner_text("#designCount"), page.inner_text("#designCount"))
    want = "太挤了 & 今天的日期突出 100%\n再留点白"
    page.fill("#designText", want)
    check("开始写了，提醒就收掉", page.inner_text("#designNote") == "")
    shot(page, "modal-write-1440")
    page.click("#designCancel")
    start(page)
    page.mouse.click(*centre(page, "#deckCalendarTitle"))
    page.click("#designNext")
    check("取消再来：写过的字还在", page.input_value("#designText") == want)
    page.route("**/api/chat/ticket", lambda route: route.abort())
    page.click("#designPlan")
    page.wait_for_function("() => /可以重试/.test(document.getElementById('designNote').textContent)", timeout=8000)
    check("送不出去：弹窗和文字都留着", page.is_visible("#designModal") and page.input_value("#designText") == want)
    page.unroute("**/api/chat/ticket")
    page.click("#designPlan")
    page.wait_for_function("() => { const f = document.querySelector('#chatStage iframe'); return !!(f && f.src); }", timeout=8000)
    page.wait_for_timeout(300)
    src = page.query_selector("#chatStage iframe").get_attribute("src")
    text, _, redirect = prompt_in(src)
    check("送到 AI 聊天，交给能派 runner 的模型", src.startswith(halo) and model_in(src) == MODEL, model_in(src))
    check("以 /officlaude 开头，写明先出方案图", text.startswith("/officlaude Hub 界面需求") and "3 个方案" in text, text[:80])
    check("要求原样带到，位置和元素都有", "太挤了 & 今天的日期突出 100% 再留点白" in text and "位置：收藏库" in text and "h2#deckCalendarTitle" in text and "1440×900" in text, text)
    check("地址没超过对面的上限", len(redirect) <= 2048 and not text.endswith("…"), len(redirect))
    check("切到了 AI 聊天，草稿已清空", page.evaluate("() => currentViewName()") == "chat" and page.input_value("#designText") == "")

    # 内嵌页面不回话（旧版、登录页）：说清楚，不能一直等
    page.wait_for_function("() => document.getElementById('chatLoading').hidden", timeout=20000)   # 假站不会说「好了」，等兜底
    page.wait_for_timeout(1200)
    start(page)
    page.mouse.click(900, 400)
    page.wait_for_timeout(100)
    check("正在问的时候说一声", "正在看" in hint(page), hint(page))
    page.wait_for_timeout(1700)
    check("内嵌页不回话：说明选不了，不给「写需求」", "没有回应" in hint(page) and not page.is_visible("#designNext"), hint(page))
    page.mouse.click(*centre(page, "#themeToggle"))
    check("接着点本站的东西照样能选", "切换主题" in hint(page) and page.is_visible("#designNext"), hint(page))
    ctx.close()


# 假内嵌站回答「这个位置是什么」：形状同四个服务里的 hub-design.ts / hubDesign.ts / hubdesign.js。__mode：slow = 慢 400ms，evil = 冒充别的问题。
_ANSWER = """
addEventListener('message', e => {
  const d = e.data; if (!d || d.source !== 'hub' || d.type !== 'design') return;
  window.__asked = (window.__asked || 0) + 1;
  const chain = [];
  for (let el = document.elementFromPoint(d.x, d.y); el && el !== document.documentElement; el = el.parentElement) {
    const b = el.getBoundingClientRect();
    chain.push({ tag: el.localName, id: el.id, cls: [...el.classList], name: el.matches('button, h1') ? el.textContent : '', x: b.left, y: b.top, w: b.width, h: b.height });
  }
  const answer = { type: 'design', id: window.__mode === 'evil' ? d.id - 1 : d.id, page: '/fake', chain };
  setTimeout(() => post(answer), window.__mode === 'slow' ? 400 : 0);
});
const box = document.createElement('div'); box.id = 'fakeBox'; box.innerHTML = '<div class="same"><button class="deep" onclick="window.__clicks++">深处的按钮</button></div>';
box.style.cssText = 'position:absolute;left:60px;top:55%%;width:240px;height:90px;background:rgb(221,221,221)';
box.firstChild.style.cssText = 'height:90px'; box.querySelector('button').style.cssText = 'margin:20px;width:120px;height:40px';
document.body.append(box);
"""


class _Chat(gate._Halo):
    """假 HaloWebUI：平时像旧版一样不说话，embeds 那几段换成会报到、会回答的。"""
    talks = False

    def do_GET(self):
        (gate._Halo if self.talks else ask._Halo).do_GET(self)


def near(a, b, slack=1.5):
    return all(abs(x - y) <= slack for x, y in zip(a, b))


def embeds(b, width, height, mobile, name):
    """四个内嵌服务：同一颗按钮、同一套操作，选中的是框里的元素，需求写明那个服务自己的仓库。"""
    _Chat.talks = True
    ctx = new_context(b, width, height, mobile=mobile)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    narrow = page.evaluate("() => innerWidth <= 760")
    tap = page.touchscreen.tap if mobile else page.mouse.click
    for view, label, repo in (("chat", "AI 聊天", ("HaloWebUI 界面需求，照 ", "/HaloWebUI 仓库")), ("vault", "笔记", ("WebObsidian 界面需求，照 ", "/webobsidian 仓库")),
                              ("fleet", "监控", ("CFSM-SAO 界面需求，照 ", "/cfsm-sao 仓库")), ("gateway", "网关", ("llm-gateway 界面需求，照 ", "/llm-gateway 仓库"))):
        who = "%s · %s" % (name, label)
        page.evaluate("(v) => switchView(v)", view)
        page.wait_for_function("(v) => frameShown(v)", arg=view, timeout=25000)
        page.wait_for_timeout(1500)   # 光圈接力播完
        el = page.query_selector("#%s iframe" % gate.STAGES[view])
        inner, outer = el.content_frame(), el.bounding_box()
        rect = "(s) => { const b = document.querySelector(s).getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; }"
        x, y, w, h = inner.evaluate(rect, "button.deep")
        start(page, mobile=narrow)
        tap(outer["x"] + x + w / 2, outer["y"] + y + h / 2)
        page.wait_for_selector("#designNext:not([hidden])", timeout=4000)
        got = page.locator("#designFrame").bounding_box()
        check(who + "：高亮框套在框里那颗按钮上", near((got["x"], got["y"], got["width"], got["height"]), (outer["x"] + x, outer["y"] + y, w, h)), (got, outer, x, y))
        check(who + "：说得出是哪个服务、哪个元素，按钮没被触发", label in hint(page) and "深处的按钮" in hint(page) and inner.evaluate("() => window.__clicks || 0") == 0, hint(page))
        page.evaluate("() => document.getElementById('designUp').click()")
        got = page.locator("#designFrame").bounding_box()
        check(who + "：「选大一层」选到外面那块", near((got["width"], got["height"]), (240, 90)), got)
        shot(page, "embed-%s-%d" % (view, width))
        page.click("#designNext")
        page.wait_for_selector("#designModal.show")
        text = page.evaluate("() => HubDesign.compose(DESIGN.info, '太挤了', 'plan')")
        check(who + "：需求写的是它自己的仓库", text.startswith("/officlaude " + repo[0]) and repo[1] in text.splitlines()[0], text)
        check(who + "：带上框内路径和框的大小", "div.same < div#fakeBox" in text and "%d×%d（内嵌" % (round(outer["width"]), round(outer["height"])) in text, text)
        page.evaluate("() => document.getElementById('designCancel').click()")
        page.wait_for_timeout(300)
    if not mobile:
        start(page)
        inner.evaluate("() => { window.__mode = 'slow'; }")
        page.mouse.click(outer["x"] + x + w / 2, outer["y"] + y + h / 2)
        page.wait_for_timeout(80)
        page.mouse.click(*centre(page, "#themeToggle"))
        page.wait_for_timeout(700)
        check("框里回得慢、期间点了别处：晚到的回答作废", "切换主题" in hint(page), hint(page))
        inner.evaluate("() => { window.__mode = 'evil'; }")
        page.mouse.click(outer["x"] + x + w / 2, outer["y"] + y + h / 2)
        page.wait_for_timeout(1800)
        check("编号对不上的回答不算数", "没有回应" in hint(page), hint(page))
        inner.evaluate("() => { window.__mode = ''; }")
        page.click("#designPause")
        page.mouse.click(outer["x"] + x + w / 2, outer["y"] + y + h / 2)
        page.wait_for_timeout(150)
        check("先操作页面：点击进到框里", inner.evaluate("() => window.__clicks") == 1)
        page.click("#designPause")
        page.mouse.click(outer["x"] + x + w / 2, outer["y"] + y + h / 2)
        page.wait_for_selector("#designNext:not([hidden])")
        page.set_viewport_size({"width": width - 200, "height": height})
        page.wait_for_timeout(300)
        check("窗口变了：框里的选中作废，不留错位的高亮框", not page.is_visible("#designFrame") and "点一下" in hint(page), hint(page))
        page.click("#designQuit")
    _Chat.talks = False
    ctx.close()


def limit(b):
    """按页面算的字数写满，后端也要放得下（两边的上限是各自算的）。"""
    ctx = new_context(b, 1280, 900)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    start(page)
    page.click("#designQuit")
    info = {"where": "收藏库 › 日历 › 同步放假安排", "path": "button.deck-link.a.b < div.deck-cal-foot.a < section.deck-card.is-open < div#deckCards", "size": "300×40", "env": "1280×900 鼠标 浅色 开壁纸"}
    room = page.evaluate("(i) => HubDesign.room(i, '')", info)
    check("常见的位置下至少能写 100 个汉字", room >= 100, room)
    prompt = page.evaluate("([i, n]) => HubDesign.compose(i, '很'.repeat(n), 'plan')", [info, room])
    status, data = api(ctx, "POST", "/api/chat/ticket", json.dumps({"prompt": prompt, "design": True}))
    check("写满时后端原样收下", status == 200 and data.get("prompt") == prompt and not data.get("prompt_truncated"), (status, data.get("error")))
    ctx.close()


def touch(b, width, height, name):
    ctx = new_context(b, width, height, mobile=True)
    page = ready(ctx.new_page())
    page.set_default_timeout(8000)
    more = page.evaluate("() => { document.getElementById('mainTabs').classList.add('has-more'); return innerWidth <= 760; }")
    start(page, mobile=more)
    bar = page.locator("#designBar").bounding_box()
    check("%s：操作条在屏幕里" % name, bar["x"] >= 0 and bar["x"] + bar["width"] <= width + .5 and bar["y"] + bar["height"] <= height, bar)
    if more:
        tabs = page.locator(".sidebar").bounding_box()
        check("%s：操作条不压底栏" % name, bar["y"] + bar["height"] <= tabs["y"] + .5, (bar, tabs))
    page.touchscreen.tap(*centre(page, "#homeSearch"))
    page.wait_for_timeout(250)
    check("%s：点搜索框只选中，不弹键盘" % name, page.is_visible("#designFrame") and page.evaluate("() => document.activeElement.id") != "homeSearch", hint(page))
    page.touchscreen.tap(*centre(page, ".tab[data-view=\"checkin\"]" if not more else "#navMore"))
    page.wait_for_timeout(250)
    check("%s：点导航只选中，没切页也没弹菜单" % name, page.evaluate("() => currentViewName() === 'bookmarks' && document.getElementById('navMoreMenu').hidden") and "侧栏" in hint(page), hint(page))
    shot(page, "picked-%d" % width)
    small = page.evaluate("() => [...document.querySelectorAll('#designBar button')].filter(b => !b.hidden && b.getBoundingClientRect().height < 38).length")
    check("%s：操作条按钮够手指点" % name, small == 0, small)
    page.touchscreen.tap(*centre(page, "#designNext"))
    page.wait_for_selector("#designModal.show")
    page.wait_for_timeout(350)
    over = page.evaluate("() => document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('#designModal button, #designModal textarea')].some(el => { const r = el.getBoundingClientRect(); return r.width && (r.left < 0 || r.right > innerWidth + .5); })")
    check("%s：写需求的弹窗不超宽" % name, not over)
    rows = page.evaluate("() => new Set([...document.querySelectorAll('#designModal .modal-actions button')].filter(b => b.offsetParent).map(b => Math.round(b.getBoundingClientRect().top))).size")
    check("%s：弹窗按钮在一行里" % name, rows == 1, rows)
    shot(page, "modal-%d" % width)
    ctx.close()


def main():
    halo = ask._serve(_Chat)
    ask._Halo.hub_origin = gate._Peer.hub_origin = BASE
    os.environ.update(HUB_CHAT_URL=halo, HUB_TRUSTED_EMBED_ADMIN_SECRET=secrets.token_hex(32), HUB_PUBLIC_ORIGIN=BASE, HUB_DESIGN_MODEL=MODEL)
    gate._FRAME_SCRIPT = gate._FRAME_SCRIPT.replace("%(body)s", _ANSWER + "%(body)s")
    for name, peer in (("VAULT", gate._Vault), ("MONITOR", gate._Fleet), ("GATEWAY", gate._Gateway)):
        os.environ["HUB_%s_URL" % name] = ask._serve(peer)
        os.environ["HUB_%s_EMBED_SECRET" % name] = secrets.token_hex(32)
    start_server()
    with sync_playwright() as p:
        b = launch(p)
        parts = {"locked": lambda: locked(b), "desktop": lambda: desktop(b), "send": lambda: send(b, halo), "limit": lambda: limit(b),
                 "phone": lambda: touch(b, 390, 844, "手机"), "fold": lambda: touch(b, 771, 835, "折叠屏内屏"),
                 "embed": lambda: embeds(b, 1440, 900, False, "桌面"), "embed-fold": lambda: embeds(b, 771, 835, True, "折叠屏内屏"),
                 "embed-phone": lambda: embeds(b, 390, 844, True, "手机")}
        for name in sys.argv[1:] or parts:
            try:
                parts[name]()
            except Exception as exc:
                check(name + " 运行完毕", False, repr(exc))
        b.close()
    failed = [r for r in RESULTS if not r["ok"]]
    print("%d checks, %d failed" % (len(RESULTS), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
