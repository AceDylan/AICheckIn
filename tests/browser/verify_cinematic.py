# -*- coding: utf-8 -*-
"""Verify public cinematic navigation/search behavior across desktop/mobile and motion preferences."""
from verify import *  # noqa: F401,F403


def cinematic(b):
    reset()
    for mobile in (False, True):
        for theme in ('dark', 'light'):
            for reduced in (False, True):
                label = '%s %s %s' % ('phone' if mobile else 'desktop', theme, 'reduced' if reduced else 'motion')
                ctx, page = open_page(b, 390 if mobile else 1440, 844 if mobile else 900,
                                      mobile=mobile, reduced_motion='reduce' if reduced else 'no-preference',
                                      cookies={'bh_theme': theme, 'bh_wallpaper': 'starcore'})
                check(label + ': motion module loaded', page.evaluate('Boolean(window.HaloMotion)'))
                page.locator('.tab[data-view="settings"]').click()
                page.wait_for_selector('#view-settings.active')
                page.wait_for_timeout(300)
                pill = page.locator('.cine-nav-pill').bounding_box()
                active = page.locator('.tab[data-view="settings"]').bounding_box()
                check(label + ': navigation pill follows current page', pill and active and abs(pill['x']-active['x'])<2 and abs(pill['y']-active['y'])<2)
                page.locator('.tab[data-view="bookmarks"]').click()
                page.wait_for_selector('#view-bookmarks.active');page.wait_for_timeout(300)
                page.locator('#homeSearch').focus()
                check(label + ': search camera engages', page.evaluate('document.documentElement.classList.contains("cine-search")'))
                page.locator('#homeSearch').fill('GitHub')
                page.wait_for_timeout(300)
                check(label + ': search remains usable', page.locator('#homeSearchList').is_visible())
                if reduced:
                    check(label + ': reduced motion has no surrounding transform', page.locator('.home-hero').evaluate('el=>getComputedStyle(el).transform') == 'none')
                    check(label + ': reduced motion keeps scroll cinema off', page.evaluate("() => getComputedStyle(document.querySelector('.home-hero')).animationName === 'none' && getComputedStyle(document.querySelector('.hub-film'), '::after').animationName === 'none'"))
                if mobile:
                    check(label + ': phone wallpaper has no parallax', page.locator('#homeWall').evaluate('el=>getComputedStyle(el,"::before").transform') == 'none')
                check(label + ': no horizontal overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'))
                shot(page, 'cine-'+label.replace(' ', '-'))
                ctx.close()
    # API-free browser fallback: direct navigation remains functional without View Transitions.
    ctx, page = open_page(b, 1440, 900)
    page.evaluate('document.startViewTransition = undefined')
    page.locator('.tab[data-view="settings"]').click()
    check('navigation works without View Transitions', page.locator('#view-settings').evaluate('el=>el.classList.contains("active")'))
    ctx.close()


def scifi(b):
    reset()
    ctx, page = open_page(b, 1440, 900, boot=True)
    page.wait_for_timeout(2600)
    check('sci-fi: on by default', page.evaluate("document.documentElement.classList.contains('hub-scifi')"))
    check('sci-fi: opening titles played once and left no overlay',
          'bh_scifi_boot=1' in page.evaluate('document.cookie') and page.locator('.hub-boot').count() == 0)
    check('sci-fi: starfield is drawn', page.locator('.hub-stars').evaluate('el => getComputedStyle(el).display') == 'block'
          and page.locator('.hub-stars').evaluate('el => el.width > 0'))
    check('cinema: film grain and cut layers never take the pointer',
          page.evaluate("() => ['.hub-film', '.hub-cut'].every(sel => { const el = document.querySelector(sel); return el && getComputedStyle(el).pointerEvents === 'none'; })"))
    page.evaluate("HaloMotion.warp(700)")
    check('cinema: a warp plays the letterbox cut', page.evaluate("() => document.querySelector('.hub-cut__bar.is-top').getAnimations().length > 0"))
    check('cinema: groups materialize on scroll and the hero dollies back',
          page.evaluate("() => !CSS.supports('animation-timeline: view()') || (getComputedStyle(document.querySelector('#homeList .home-section:not(:first-child)')).animationName === 'sf-materialize' && getComputedStyle(document.querySelector('.home-hero')).animationName === 'sf-dolly')"))
    page.reload(); page.wait_for_timeout(400)
    check('sci-fi: no second opening within 6 hours', page.locator('.hub-boot').count() == 0)
    page.evaluate("openHomeLook()"); page.wait_for_selector('#scifiSeg')
    page.locator('#scifiSeg [data-scifi="off"]').click()
    check('sci-fi: switch turns it off', not page.evaluate("document.documentElement.classList.contains('hub-scifi')")
          and page.locator('.hub-stars').evaluate('el => getComputedStyle(el).display') == 'none'
          and page.locator('.hub-reactor').evaluate('el => getComputedStyle(el).display') == 'none'
          and 'bh_scifi=off' in page.evaluate('document.cookie'))
    page.locator('#scifiSeg [data-scifi="on"]').click()
    check('sci-fi: and back on', page.evaluate("document.documentElement.classList.contains('hub-scifi')"))
    ctx.close()
    ctx, page = open_page(b, 1440, 900, reduced_motion='reduce', boot=True)
    check('sci-fi: no opening with reduced motion', 'bh_scifi_boot' not in page.evaluate('document.cookie') and page.locator('.hub-boot').count() == 0)
    ctx.close()


def stellar_scene(b):
    reset()
    for mobile in (False, True):
        label = 'phone' if mobile else 'desktop'
        ctx, page = open_page(b, 390 if mobile else 1440, 844 if mobile else 900,
                              mobile=mobile, cookies={'bh_wallpaper': 'starcore'})
        page.wait_for_selector('#homeWall.is-ready')
        image = page.locator('#homeWall').evaluate('el => getComputedStyle(el,"::before").backgroundImage')
        check(label + ': correct starcore composition loaded', ('starcore-m.webp' if mobile else 'starcore.webp') in image)
        check(label + ': wallpaper url carries the asset version', '.webp?v=' in image)
        scene = page.locator('.hub-stars')
        # Observe the rendered surface, without depending on drawing-call structure.
        sample = lambda: scene.evaluate('el => el.toDataURL()')
        before = sample(); page.wait_for_timeout(200)
        check(label + ': orbital scene moves', before != sample())
        # 时钟中线上那道横向光束是星核的标志：手机上不该有（固定画布追不上原生滚动，滚动时会抖）。
        beam = page.evaluate("""() => { const c = document.querySelector('.hub-core canvas'), o = c.getBoundingClientRect(); if (!o.width) return 0;
            const b = document.getElementById('heroClock').getBoundingClientRect(), k = c.width / o.width;
            const d = c.getContext('2d').getImageData(Math.round((b.left - o.left) * k), Math.round((b.top + b.height / 2 - 2 - o.top) * k), Math.max(1, Math.round(b.width * k)), Math.round(4 * k)).data;
            let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 40) n++; return n / (d.length / 4); }""")
        check(label + (': clock-anchored reactor is drawn' if not mobile else ': no clock-anchored reactor on touch screens'), (beam > .3) if not mobile else (beam < .1))
        if mobile:
            check(label + ': nothing moves with the scroll on phones (no dolly / materialize)', page.evaluate(
                "() => getComputedStyle(document.querySelector('.home-hero')).animationName !== 'sf-dolly' && ![...document.querySelectorAll('#homeList .home-section')].some(el => getComputedStyle(el).animationName === 'sf-materialize')"))
        page.emulate_media(reduced_motion='reduce'); page.wait_for_timeout(150)
        before = sample(); page.wait_for_timeout(200)
        check(label + ': reduced motion freezes the scene', before == sample())
        page.set_viewport_size({'width': 420 if mobile else 1280, 'height': 800})
        page.wait_for_timeout(200)
        check(label + ': resizing redraws a nonempty still scene', scene.evaluate("el => el.getContext('2d').getImageData(0,0,el.width,el.height).data.some((v,i) => i%4===3 && v>0)"))
        page.evaluate("openHomeLook()"); page.wait_for_selector('#scifiSeg')
        page.locator('#scifiSeg [data-scifi="off"]').click()
        check(label + ': switching effects off preserves the wallpaper', page.locator('#homeWall').is_visible()
              and '/static/wallpapers/starcore' in page.locator('#homeWall').evaluate('el => getComputedStyle(el,"::before").backgroundImage'))
        check(label + ': switching effects off clears the canvas', scene.evaluate("el => !el.getContext('2d').getImageData(0,0,el.width,el.height).data.some((v,i) => i%4===3 && v>0)"))
        page.locator('#scifiSeg [data-scifi="on"]').click()
        page.emulate_media(forced_colors='active'); page.wait_for_timeout(200)
        check(label + ': forced colors hides decoration and retains clock text', scene.evaluate('el => getComputedStyle(el).display') == 'none'
              and page.locator('.hero-clock').evaluate('el => getComputedStyle(el).color') != 'rgba(0, 0, 0, 0)')
        ctx.close()


def daylight_scene(b):
    """浅色主题 + 星核 = 白昼版：换图、换场景类、星核照画；换主题当场在两版之间切，别的壁纸仍是深色场景。"""
    reset()
    scene_of = lambda page: page.evaluate("() => ['wall-on', 'wall-day'].filter(c => document.documentElement.classList.contains(c)).join()")
    image_of = lambda page: page.locator('#homeWall').evaluate('el => getComputedStyle(el,"::before").backgroundImage')
    for mobile in (False, True):
        label = 'daylight phone' if mobile else 'daylight desktop'
        ctx, page = open_page(b, 390 if mobile else 1440, 844 if mobile else 900, mobile=mobile,
                              cookies={'bh_theme': 'light', 'bh_wallpaper': 'starcore'})
        page.wait_for_selector('#homeWall.is-ready')
        check(label + ': light theme shows the day scene', scene_of(page) == 'wall-day', scene_of(page))
        check(label + ': day composition loaded', ('starcore-day-m.webp' if mobile else 'starcore-day.webp') in image_of(page), image_of(page))
        lum = page.evaluate("() => { const c = getComputedStyle(document.querySelector('.hero-clock')).color.match(/[\\d.]+/g).map(Number); return (c[0] + c[1] + c[2]) / 765; }")
        check(label + ': the clock is ink, not white', lum < .45, lum)
        check(label + ': the scene is still animated', page.evaluate("""async () => { const c = document.querySelector('.hub-stars'), a = c.toDataURL();
            await new Promise(r => setTimeout(r, 250)); return a !== c.toDataURL(); }"""))
        page.evaluate("setTheme('dark')"); page.wait_for_timeout(400)
        check(label + ': dark theme brings the night scene back', scene_of(page) == 'wall-on' and '-day' not in image_of(page), (scene_of(page), image_of(page)))
        page.evaluate("setTheme('light')"); page.wait_for_timeout(400)
        check(label + ': and light the day scene', scene_of(page) == 'wall-day' and 'starcore-day' in image_of(page), (scene_of(page), image_of(page)))
        page.evaluate("() => { writePref('bh_wallpaper', 'galaxy'); applyLook(); }")
        check(label + ': other wallpapers stay dark scenes', scene_of(page) == 'wall-on', scene_of(page))
        ctx.close()


def scene_budget(b):
    reset()
    ctx = new_context(b, 1440, 900)
    ctx.add_cookies([{'name': 'bh_wallpaper', 'value': 'starcore', 'url': BASE}])
    ctx.add_init_script("Object.defineProperty(navigator, 'connection', { value: { saveData: true } })")
    page = ctx.new_page()
    requests = []
    page.on('request', lambda r: requests.append(r.url))
    page.on('pageerror', lambda e: ERRORS.append(str(e)))
    page.goto(BASE); page.wait_for_selector('.hub-stars'); page.wait_for_timeout(700)
    check('Save-Data: wallpaper is not downloaded', not any('/static/wallpapers/' in u for u in requests))
    scene = page.locator('.hub-stars')
    before = scene.evaluate('el => el.toDataURL()'); page.wait_for_timeout(250)
    check('Save-Data: scene is still without opening titles', before == scene.evaluate('el => el.toDataURL()') and page.locator('.hub-boot').count() == 0)
    ctx.close()
    ctx, page = open_page(b, 1440, 900)
    # Emulate the browser lifecycle signal; inspect pixels rather than private timers.
    page.evaluate("Object.defineProperty(document, 'hidden', { configurable: true, value: true }); document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(100)
    scene = page.locator('.hub-stars'); before = scene.evaluate('el => el.toDataURL()'); page.wait_for_timeout(250)
    check('background lifecycle: canvas stops drawing', before == scene.evaluate('el => el.toDataURL()'))
    page.evaluate("Object.defineProperty(document, 'hidden', { configurable: true, value: false }); document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(250)
    check('foreground lifecycle: canvas resumes', before != scene.evaluate('el => el.toDataURL()'))
    ctx.close()


def card_editor(b):
    reset()
    ctx, page = open_page(b, 1440, 900)
    page.evaluate("openLibPage('monitor')")
    page.wait_for_selector('#bmList .bookmark-card')
    page.locator('#bmList .bookmark-card').first.locator('summary.menu-trigger').click()
    page.locator('#bmList .bookmark-card').first.get_by_role('button', name='编辑', exact=True).click()
    page.wait_for_selector('#bmModal.show');page.wait_for_timeout(300)
    check('card expands to an editable dialog', page.locator('#bm_name').input_value() == '中转站 A')
    page.locator('#bmCancel').click()
    # the return ghost lives ~180ms (and is removed after 400ms at the latest); allow slow software rendering
    page.wait_for_function("() => document.querySelectorAll('.cine-card-return').length === 0", timeout=1500)   # 函数形式：页面 CSP 不许字符串求值
    check('cancel returns to the card without saving', not page.locator('#bmModal').is_visible() and page.locator('.cine-card-return').count() == 0)
    check('card data is preserved', '中转站 A' in page.locator('#bmList .bookmark-card').first.inner_text())
    ctx.close()



def omni_and_pages(b):
    """侧栏搜索按钮（⌘K 面板）和首页搜索同一套；切分组页有转场；不再有舱窗导轨 / 扫描线。"""
    reset()
    ctx, page = open_page(b, 1440, 900)
    check('no edge rail / scan line overlay', page.locator('.hub-hud').count() == 0)
    page.evaluate("""() => { window.__vt = 0; const o = document.startViewTransition && document.startViewTransition.bind(document);
      if (o) document.startViewTransition = (u) => { window.__vt++; return o(u); }; }""")
    page.evaluate("() => openLibPage('monitor')"); page.wait_for_timeout(700)
    page.evaluate("() => openLibPage('@home')"); page.wait_for_timeout(700)
    check('switching library pages runs a page transition', page.evaluate('() => window.__vt') >= 2, page.evaluate('() => [window.__vt, LIB.page, currentViewName()]'))
    check('library page state is still correct after the transition', page.evaluate('() => LIB.page') == '@home'
          and page.locator('#homePage').is_visible())
    page.locator('#omniOpen').click(); page.wait_for_selector('#omniModal.show')
    page.locator('#omniInput').fill('GitHub'); page.wait_for_timeout(250)
    check('palette lists bookmarks first, then web search', page.locator('#omniList .omni-row').first.get_attribute('data-omni') == '0'
          and page.locator('#omniList .omni-action.is-web').count() == 1)
    before = page.locator('#omniEngineName').text_content()
    page.keyboard.press('Tab'); page.wait_for_timeout(100)
    check('Tab in the palette switches the search engine', page.locator('#omniEngineName').text_content() != before
          and page.evaluate('() => document.activeElement.id') == 'omniInput')
    page.locator('#omniInput').fill('example.com/path'); page.wait_for_timeout(200)
    check('typing a URL preselects "open"', page.locator('#omniList .omni-row.is-active').get_attribute('class').find('is-url') >= 0)
    page.locator('#omniInput').fill('#'); page.wait_for_timeout(200)
    check('tag-prefix filter offers no web / AI rows', page.locator('#omniList .omni-action').count() == 0)
    page.keyboard.press('Escape')
    check('palette closes', not page.locator('#omniModal').evaluate("el => el.classList.contains('show')"))
    ctx.close()



def touch_layers(b):
    """折叠屏 / 平板横屏宽过 760px，却是触屏：重的装饰层不该铺上去。10-11 折叠屏录屏里时钟、搜索框、侧栏、图标整块消失又出现，
    是合成层把手机浏览器的显存占满（透视地面单层约 87MB、胶片 / 切镜各一整屏、每个分组一条滚动时间轴），图块被丢。"""
    reset()
    js_hidden = "sel => getComputedStyle(document.querySelector(sel)).display === 'none'"
    ctx, page = open_page(b, 1172, 905, mobile=True, cookies={'bh_theme': 'dark', 'bh_wallpaper': 'starcore'})
    page.wait_for_timeout(900)
    check('fold: wide touch screen has no perspective floor', page.evaluate("(" + js_hidden + ")('.hub-floor')"))
    check('fold: no film grain / vignette layer on touch', page.evaluate("(" + js_hidden + ")('.hub-film')"))
    check('fold: letterbox cut layer is not mounted while idle', page.evaluate("(" + js_hidden + ")('.hub-cut')"))
    check('fold: no scroll-driven dolly / materialize on a wide touch screen', page.evaluate(
        "() => getComputedStyle(document.querySelector('.home-hero')).animationName !== 'sf-dolly' && ![...document.querySelectorAll('#homeList .home-section')].some(el => getComputedStyle(el).animationName === 'sf-materialize')"))
    check('fold: page entry animation releases its layer once played', page.evaluate("() => document.querySelector('#view-bookmarks').getAnimations().length === 0"))
    ctx.close()
    ctx, page = open_page(b, 1440, 900, cookies={'bh_theme': 'dark'})
    page.wait_for_timeout(300)
    check('desktop: floor and film stay on', not page.evaluate("(" + js_hidden + ")('.hub-floor')") and not page.evaluate("(" + js_hidden + ")('.hub-film')"))
    check('desktop: cut layer idle until a warp', page.evaluate("(" + js_hidden + ")('.hub-cut')"))
    page.evaluate("HaloMotion.warp(700)")
    check('desktop: cut layer is mounted while it plays', not page.evaluate("(" + js_hidden + ")('.hub-cut')"))
    page.wait_for_timeout(1300)
    check('desktop: cut layer is unmounted after it plays', page.evaluate("(" + js_hidden + ")('.hub-cut')"))
    ctx.close()

if __name__ == '__main__':
    main((cinematic, card_editor, scifi, stellar_scene, daylight_scene, scene_budget, omni_and_pages, touch_layers), os.environ.get('BH_VERIFY_RESULTS', ''))
