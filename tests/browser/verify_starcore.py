"""白昼星核的布局、真实键盘、待办提交边界与主题隔离。"""
from contextlib import contextmanager

from verify import *  # noqa: F401,F403
from verify_ux import seed_configs

DESKTOP = (1440, 900)
PHONE = (390, 844)
TALL = (2560, 1440)
SAPPHIRE = "rgb(31, 63, 143)"


@contextmanager
def home(browser, size, theme="light", wallpaper="starcore", **options):
    reset()
    ctx, page = open_page(browser, *size, mobile=size[0] < 900,
                          cookies={"bh_theme": theme, "bh_wallpaper": wallpaper}, **options)
    try:
        page.set_default_timeout(4000)
        yield page
    finally:
        ctx.close()


def geometry(page):
    # B1 入场动画结束后再量。时钟用比例数字，固定一个较宽的时刻来检验圆环净空。
    page.evaluate("() => document.fonts.ready")
    page.wait_for_function("() => !document.documentElement.classList.contains('sf-entering')", timeout=8000)
    width = page.viewport_size["width"]
    metrics = page.evaluate("""() => {
        const rect = s => document.querySelector(s).getBoundingClientRect();
        const el = document.getElementById('heroClock'), text = el.textContent;
        el.textContent = '08:08';
        const clock = el.getBoundingClientRect(), root = document.documentElement;
        // 盘心到时钟、问候、日期各角的最远距离。
        const cx = clock.left + clock.width / 2, cy = clock.top + clock.height / 2;
        const far = r => Math.hypot(Math.max(cx - r.left, r.right - cx), Math.max(cy - r.top, r.bottom - cy));
        const dialFit = Math.max(clock.width / 2, far(rect('#heroGreeting')), far(rect('.hero-date')));
        el.textContent = text;
        return {dialFit, day: root.classList.contains('wall-day'), overflow: root.scrollWidth - root.clientWidth,
                clock: clock.top, search: rect('#homeSearchBox').top, tile: rect('#homeList .home-tile').top,
                chips: rect('#libChips').bottom, tools: rect('#homeToolsToggle').top, clockWidth: clock.width, clockHeight: clock.height};
    }""")
    check(f"B1 {width} 白昼星核无横向溢出", metrics["day"] and metrics["overflow"] <= 0, metrics)
    if width == DESKTOP[0]:
        check("B1 桌面搜索框 ≤ 305px，首个图标 ≤ 510px",
              0 < metrics["search"] <= 305 and 0 < metrics["tile"] <= 510, metrics)
    elif width == TALL[0]:
        # 高窗口：内容整体下移到视觉中心（不再挤在顶端），「⋯」仍在分组条正下方。
        height = page.viewport_size["height"]
        check("B1 高窗口搜索框落在 35%–45% 高度，「⋯」不跟着下移",
              height * .35 <= metrics["search"] <= height * .45 and metrics["tools"] - metrics["chips"] < 30, metrics)
    if width in (DESKTOP[0], TALL[0]):
        # 画布没有 DOM 边界。按 drawDial 的表座半径（盘面 1.5 倍字高，表座再 1.24 倍）核对它与分组条、搜索框之间的净空。
        radius = metrics["clockHeight"] * 1.5 * 1.24
        check(f"B1 {width} 08:08 与上下两行字都装在盘面里", metrics["dialFit"] <= metrics["clockHeight"] * 1.5 * .94, metrics)
        center = metrics["clock"] + metrics["clockHeight"] / 2
        gaps = [center - radius - metrics["chips"], metrics["search"] - center - radius]
        check(f"B1 {width} 表盘完整位于分组条和搜索之间", min(gaps) >= 0, gaps)
    elif width == PHONE[0]:
        check("B1 手机时钟、搜索框、首个图标没有下移",
              all(0 < metrics[key] <= limit + 2 for key, limit in (("clock", 78), ("search", 123), ("tile", 341))), metrics)
    shot(page, f"SC-home-{width}")


def shortcuts(page):
    # B2 两个入口均从非输入控件开始，防止首页自动聚焦让用例空过。
    search = page.locator("#homeSearch")
    page.locator("#homeEngineBtn").focus()
    page.keyboard.press("/")
    check("B2 斜杠聚焦搜索且不写入字符", search.evaluate("e => e === document.activeElement") and not search.input_value())
    page.keyboard.press("Escape")
    check("B2 空搜索框 Esc 退出输入", not search.evaluate("e => e === document.activeElement"))
    page.keyboard.type("docs")
    check("B2 直接打字进入搜索，首字母保留", search.evaluate("e => e === document.activeElement")
          and search.input_value() == "docs" and page.locator("#homeSearchList").is_visible())
    page.keyboard.press("Control+k")
    page.wait_for_selector("#omniInput:focus")
    check("B2 Ctrl+K 接续已有输入并收起首页下拉",
          page.locator("#omniInput").input_value() == "docs" and not page.locator("#homeSearchList").is_visible())
    page.keyboard.press("Escape")
    check("B2 Esc 关闭命令面板", not page.locator("#omniModal").is_visible())


def keyboard_height(page):
    # B4 布局视口不动，只让可视视口缩小。
    page.locator("#homeSearch").tap()
    page.keyboard.type("e")
    dropdown = page.locator("#homeSearchList")
    dropdown.wait_for()
    page.evaluate("""() => {
        Object.defineProperty(visualViewport, 'height', {configurable:true, value:430});
        visualViewport.dispatchEvent(new Event('resize'));
    }""")
    page.wait_for_timeout(300)
    box = dropdown.evaluate("""el => {
        el.scrollTop = el.scrollHeight;
        const list = el.getBoundingClientRect(), last = el.lastElementChild.getBoundingClientRect();
        return {top:list.top, bottom:list.bottom, scroll:el.scrollTop, firstEdge:last.top, lastEdge:last.bottom};
    }""")
    check("B4 键盘弹起后列表底边 ≤ 430px", box["bottom"] <= 430, box)
    check("B4 列表确实滚动，末行完整可见", box["scroll"] > 0 and
          box["top"] <= box["firstEdge"] < box["lastEdge"] <= box["bottom"] <= 430, box)
    shot(page, "SC-keyboard-390")


def dial_base(browser):
    """滚动时底座和盘面不许错开：先停掉脚本重画（等于画布慢到一帧都没画），再滚，两者仍要同心。"""
    offset = """() => { const c = document.querySelector('.hub-core canvas'), a = c.getBoundingClientRect(), b = document.querySelector('.hub-reactor').getBoundingClientRect();
        const mid = c.width / 2, r = mid * 1.13 / 3.8, g = c.getContext('2d');   // 盘面外、表座里：上下左右都该是不透明的白
        const solid = [[0, -r], [0, r], [-r, 0], [r, 0]].every(([x, y]) => g.getImageData(Math.round(mid + x), Math.round(mid + y), 1, 1).data[3] > 250);
        return {dx: a.left + a.width / 2 - b.left - b.width / 2, dy: a.top + a.height / 2 - b.top - b.height / 2, solid, y: scrollY}; }"""
    for size, options in ((DESKTOP, {}), (TALL, {}), (DESKTOP, {"reduced_motion": "reduce"})):
        with home(browser, size, **options) as page:
            page.wait_for_function("() => !document.documentElement.classList.contains('sf-entering')", timeout=8000)
            page.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, value: true});
                document.dispatchEvent(new Event('visibilitychange')); document.documentElement.classList.remove('motion-paused'); }""")
            seen = []
            for y in (0, 60, 150, 240):
                page.evaluate("y => window.scrollTo({top: y, behavior: 'instant'})", y)
                page.wait_for_timeout(120)
                seen.append(page.evaluate(offset))
            check(f"B8 {size[0]} {'静止画面' if options else '动态'}：滚动时底座与盘面同心",
                  seen[-1]["y"] > 0 and all(abs(s["dx"]) < 1 and abs(s["dy"]) < 1 and s["solid"] for s in seen), seen)
    with home(browser, (1366, 650)) as page:
        check("B8 矮窗口没有盘面，也不画底座", page.evaluate("() => document.querySelector('.hub-core canvas').width === 0"))


def search(browser):
    with home(browser, DESKTOP) as page:
        geometry(page)
        shortcuts(page)
    with home(browser, TALL) as page:
        geometry(page)
    with home(browser, PHONE) as page:
        geometry(page)
        keyboard_height(page)


def todo(browser):
    # B3 每个入口独立恢复种子，不能靠前一轮已添加的同名待办过关。
    for size in (DESKTOP, PHONE):
        for omni in (False, True):
            for unlocked in (True, False):
                with home(browser, size, unlocked=unlocked) as page:
                    label = f"B3 {size[0]} " + ("命令面板" if omni else "首页")
                    posts = []
                    page.on("request", lambda req: posts.append(req.post_data_json)
                            if req.method == "POST" and req.url == BASE + "/api/todos" else None)
                    field = page.locator("#omniInput" if omni else "#homeSearch")
                    rows = page.locator("#omniList" if omni else "#homeSearchList")
                    action = rows.get_by_role("option").filter(has_text="添加待办")

                    def draft():
                        if omni:
                            page.keyboard.press("Control+k")
                            page.wait_for_selector("#omniInput:focus")
                        field.fill("待办 买电池")
                        action.wait_for()

                    draft()
                    if unlocked:
                        check(label + " 输入不提交", not posts)
                        page.keyboard.press("Escape")
                        check(label + " Esc 收起且不提交", not rows.is_visible() and not posts)
                        draft()
                    else:
                        check(label + " 访客有解锁提示", "解锁后可添加待办" in action.inner_text())
                    if size == PHONE:
                        action.tap()
                    else:
                        check(label + " 回车前选中待办", action.get_attribute("aria-selected") == "true")
                        page.keyboard.press("Enter")
                    if not unlocked:
                        page.wait_for_timeout(250)
                        check(label + " 未解锁确认也不提交", not posts)
                        continue
                    page.locator("#todoList .todo-text").filter(has_text="买电池").first.wait_for(state="attached")
                    open_todo_card(page, mobile=size == PHONE)
                    check(label + " 确认只写一次", [body["text"] for body in posts] == ["买电池"]
                          and pending(page.context).count("买电池") == 1, len(posts))
                    check(label + " 卡片出现该项", page.locator("#todoList").get_by_text("买电池", exact=True).is_visible())


def outline(locator):
    return locator.evaluate("""e => {
        const s = getComputedStyle(e);
        return [s.outlineWidth, s.outlineStyle, s.outlineColor];
    }""")


def focus(browser):
    # B5 用 Shift+Tab 回到上一个控件，实际按 Tab 进入目标。
    for size in (DESKTOP, PHONE):
        with home(browser, size) as page:
            def tab_to(selector, frame=None):
                target = page.locator(selector).first
                target.focus()
                page.keyboard.press("Shift+Tab")
                page.keyboard.press("Tab")
                ring = outline(page.locator(frame) if frame else target)
                # 首页搜索框一打开就有焦点：细一档的 1px 实线，外面再加一圈 5px 柔光；其余控件都是 2px。
                width = "1px" if frame == ".home-search-bar" else "2px"
                check(f"B5 {size[0]} Tab 到 {selector} 有 {width} 蓝宝石焦点",
                      target.evaluate("e => e.matches(':focus-visible')") and ring == [width, "solid", SAPPHIRE], ring)

            tab_to("#homeSearch", ".home-search-bar")
            page.wait_for_timeout(400)   # 阴影有过渡，等它走完再量
            halo = page.locator(".home-search-bar").evaluate("e => getComputedStyle(e).boxShadow")
            check(f"B5 {size[0]} 搜索框聚焦时有 5px 柔光环", "0px 0px 0px 5px" in halo, halo)
            tab_to("#homeList .tile-link")
            page.keyboard.press("Control+k")
            page.wait_for_selector("#omniInput:focus")
            # 命令面板的焦点标记是输入行下沿一条 2px 蓝宝石线（整圈描边会把面板顶部框成一个盒子）。
            page.keyboard.press("Shift+Tab")
            page.locator("#omniInput").focus()
            line = page.locator(".omni-head").evaluate("e => getComputedStyle(e).boxShadow")
            check(f"B5 {size[0]} ⌘K 输入行下沿有 2px 蓝宝石线", line == f"{SAPPHIRE} 0px -2px 0px 0px inset", line)
            page.keyboard.press("Escape")
            page.locator("#homeToolsToggle").click()
            tab_to("#homeAddLink")
            page.keyboard.press("Enter")
            page.wait_for_selector("#linkModal.show")
            tab_to("#lk_name")
            dialog = page.locator("#linkModal .modal")
            # 触屏编辑时由程序移焦到对话框本身，不能给整块弹窗画焦点环。
            dialog.evaluate("e => { e.tabIndex = -1; e.focus(); }")
            check(f"B5 {size[0]} 弹窗本身无描边", dialog.evaluate("e => e === document.activeElement")
                  and outline(dialog)[1] == "none", outline(dialog))


def isolation(browser):
    # B6 确保浅色令牌没有漏进深色场景，新增图标在两种深色场景都要限宽。
    for theme, wallpaper in (("light", "aurora"), ("dark", "off")):
        label = f"B6 {theme}/{wallpaper}"
        with home(browser, DESKTOP, theme, wallpaper) as page:
            page.locator("#homeToolsToggle").click()
            page.locator("#homeAddLink").focus()
            page.keyboard.press("Enter")
            page.wait_for_selector("#linkModal.show")
            page.locator("#linkSave").focus()
            page.keyboard.press("Shift+Tab")
            page.keyboard.press("Tab")
            colors = page.evaluate("""() => ['#linkSave', '#linkModal .modal'].map(sel =>
                getComputedStyle(document.querySelector(sel)).backgroundColor)""")
            ring = outline(page.locator("#linkSave"))
            check(label + " 主按钮和弹窗使用深色场景色", SAPPHIRE not in colors and colors[1] == "rgb(21, 23, 29)", colors)
            check(label + " 键盘焦点未套用蓝宝石", page.locator("#linkSave:focus-visible").count() == 1
                  and ring[:2] == ["2px", "solid"] and ring[2] != SAPPHIRE, ring)
            page.keyboard.press("Escape")
            seed_configs(page.context)
            with open(os.path.join(DATA, "history.json"), "w", encoding="utf-8") as fh:
                json.dump([{"time": "12:34", "error": "测试异常"}], fh)
            page.goto(BASE + "/#checkin")
            page.reload()
            for selector in ("#cards .badge", "#histList .pill"):
                if "histList" in selector:
                    page.locator('.checkin-tool[data-checkin-page="history"]').click()
                page.wait_for_selector(selector)
                widths = page.locator(selector).evaluate_all("""tags => tags.map(tag =>
                    tag.querySelector('svg')?.getBoundingClientRect().width || 0)""")
                check(label + f" {selector} 图标存在且 ≤ 14px", bool(widths) and all(0 < w <= 14 for w in widths), widths)
            page.locator("#themeToggle").click()
            check(label + " 切换主题保留壁纸",
                  page.evaluate("document.documentElement.dataset.theme") == ("light" if theme == "dark" else "dark")
                  and any(c["name"] == "bh_wallpaper" and c["value"] == wallpaper for c in page.context.cookies()))


def motion(browser):
    for size in (DESKTOP, (771, 835), (835, 771)):
        with home(browser, size, reduced_motion="reduce" if size == DESKTOP else "no-preference") as page:
            if size != DESKTOP:
                geometry(page)
            loops = page.evaluate("""() => document.getAnimations()
                .filter(a => a.effect.getTiming().iterations === Infinity && a.playState === 'running'
                    && !a.effect.target.closest('.spinner, .is-busy .widget-dot, .boot-skeleton'))
                .map(a => [a.animationName, a.effect.target.getAttribute('class')])""")
            check(f"B7 {size[0]} 减少动态效果或触屏无循环装饰动画", not loops, loops)


if __name__ == "__main__":
    main((search, dial_base, todo, focus, isolation, motion))
