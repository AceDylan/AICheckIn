# -*- coding: utf-8 -*-
"""置顶小窗：框里的 HaloWebUI 开不了，由本页代开；只听聊天框和小窗自己的话，锁定时收掉。

把真实页面脚本放进 node 里跑（见 test_revisit_refresh.PageScriptCase）；真浏览器里的样子见 browser/verify_chat.py。"""
import unittest

from tests.test_revisit_refresh import PageScriptCase
from tests.test_script_boot import NODE

SETUP = """
    const HALO = 'https://halo.example', said = [], small = [], opened = [];
    STATE.chat = { url: HALO };
    const chat = { contentWindow: { postMessage: (m, to) => { assert.equal(to, HALO); said.push(m); } }, remove() {} };
    $('chatStage').querySelector = () => chat; CHAT.ready = true;
    const fakeWindow = () => { const on = {}; const w = { on, closed: false,
      document: { title: '', documentElement: { style: {} }, body: { append: (f) => { w.frame = f; } },
        createElement: () => ({ style: {}, attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, contentWindow: { postMessage: (m, to) => small.push([m, to]) } }) },
      addEventListener: (n, fn) => { on[n] = fn; }, close() { w.closed = true; on.pagehide(); } }; return w; };
    globalThis.documentPictureInPicture = { requestWindow: async () => { const w = fakeWindow(); opened.push(w); return w; } };
    globalThis.focus = () => {};
    const ask = async (type, over) => { fire(WIN_ON, 'message', { source: chat.contentWindow, origin: HALO, data: { source: 'halowebui', type }, ...over }); await tick(); };
"""


@unittest.skipIf(NODE is None, "未安装 node")
class TaskWindowTest(PageScriptCase):
    def test_opens_for_the_chat_frame_and_closes_on_the_second_ask(self):
        self.run_js(SETUP + """
            await ask('task-window', { origin: 'https://evil.example' }); await ask('task-window', { source: {} });
            assert.equal(opened.length, 0);
            await ask('task-window');
            assert.equal(opened.length, 1);
            assert.ok(opened[0].frame.src.startsWith(HALO + '/task-window#hub_theme='));
            assert.ok(!opened[0].frame.attrs.sandbox.includes('top-navigation'));
            assert.deepEqual(said, [{ source: 'hub', type: 'task-window', open: true }]);
            assert.equal(await reloadBusy(), true);                       // 开着时本页不自动换新版
            tellFramesTheme(); assert.deepEqual([small[0][0].type, small[0][1]], ['theme', HALO]);
            said.length = 0; await ask('ready'); assert.deepEqual(said.filter(m => m.type === 'task-window').map(m => m.open), [true]);
            said.length = 0; await ask('task-window');
            assert.ok(opened[0].closed); assert.deepEqual(said, [{ source: 'hub', type: 'task-window', open: false }]);
        """)

    def test_says_why_it_did_not_open(self):
        self.run_js(SETUP + """
            documentPictureInPicture.requestWindow = async () => { throw Object.assign(new Error('x'), { name: 'NotAllowedError' }); };
            await ask('task-window');
            assert.equal(said[0].open, false); assert.match(said[0].error, /再点一次/);
            delete globalThis.documentPictureInPicture; await ask('task-window');
            assert.match(said[1].error, /Chrome/);
        """)

    def test_a_task_picked_in_it_opens_in_the_chat(self):
        self.run_js(SETUP + """
            await ask('task-window'); said.length = 0;
            const w = opened[0], pick = (path, over) => w.on.message({ source: w.frame.contentWindow, origin: HALO, data: { source: 'halowebui', type: 'open', path }, ...over });
            for (const bad of ['//evil.example', '/\\\\evil.example', 'https://evil.example', 'javascript:1', '', 5]) pick(bad);
            pick('/c/abc', { origin: 'https://evil.example' }); pick('/c/abc', { source: {} });
            assert.deepEqual(said, []);
            pick('/teams/t1?tab=log'); assert.deepEqual(said, [{ source: 'hub', type: 'open', path: '/teams/t1?tab=log' }]);
            said.length = 0; CHAT.ready = false; pick('/c/abc'); assert.deepEqual(said.filter(m => m.type === 'open'), []);
            await ask('ready'); assert.deepEqual(said.filter(m => m.type === 'open'), [{ source: 'hub', type: 'open', path: '/c/abc' }]);
        """)

    def test_locking_the_page_closes_it(self):
        self.run_js(SETUP + """
            await ask('task-window'); assert.ok(!opened[0].closed);
            fresh(d => { d.locked = true; d.chat = null; }); await loadConfigs(); await tick();
            assert.ok(opened[0].closed); assert.equal(TASK_WINDOW.win, null);
        """)


if __name__ == "__main__":
    unittest.main()
