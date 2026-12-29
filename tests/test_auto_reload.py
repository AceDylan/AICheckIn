# -*- coding: utf-8 -*-
"""部署后开着的页面自己换新版：什么时候刷、什么时候等、绝不循环，以及先问过四个内嵌框。

把真实页面脚本放进 node 里跑（见 test_revisit_refresh.PageScriptCase）。"""
import unittest

from tests.test_revisit_refresh import PageScriptCase
from tests.test_script_boot import NODE

SETUP = """
    const S = { v: 'old', busy: false, hidden: false, last: 0, shownAt: 0, reloads: 0, notes: [] };
    let tickFn = null; const realSet = setInterval, realClear = clearInterval;
    globalThis.setInterval = (fn) => { tickFn = fn; return 7; }; globalThis.clearInterval = () => { tickFn = null; };
    const box = new Map(), storage = { getItem: k => box.get(k) ?? null, setItem: (k, v) => box.set(k, v) };
    const make = (over) => autoReload({ running: 'old', serving: async () => S.v, busy: async () => S.busy, reload: () => { S.reloads++; },
      moment: () => ({ now: CLOCK, hidden: S.hidden, lastInput: S.last, shownAt: S.shownAt }), storage,
      onWaiting: (spent) => S.notes.push(spent), onGone: () => S.notes.push('gone'), ...over });
    const pass = async (ms) => { for (let t = 0; t < ms; t += 5000) { CLOCK += 5000; if (tickFn) await tickFn(); } };
"""


@unittest.skipIf(NODE is None, "未安装 node")
class AutoReloadRulesTest(PageScriptCase):
    def test_same_build_or_no_answer_changes_nothing(self):
        self.run_js(SETUP + """
            const u = make(); await u.check(true); await pass(300000);
            S.v = null; await u.check(true); await pass(300000);
            assert.deepEqual([S.reloads, S.notes], [0, []]);
        """)

    def test_a_new_build_reloads_an_idle_page_once(self):
        self.run_js(SETUP + """
            const u = make(); S.v = 'new'; await u.check(true); await pass(300000);
            assert.equal(S.reloads, 1);
            const again = make(); await again.check(true); await pass(60000);   // 刷完还是旧的：只提示
            assert.deepEqual([S.reloads, S.notes], [1, [true]]);
        """)

    def test_waits_while_busy_then_goes(self):
        self.run_js(SETUP + """
            const u = make(); S.v = 'new'; S.busy = true; await u.check(true); await pass(180000);
            assert.deepEqual([S.reloads, S.notes], [0, [false]]);
            S.busy = false; S.last = CLOCK; await pass(25000); assert.equal(S.reloads, 0);
            await pass(10000); assert.equal(S.reloads, 1);
        """)

    def test_never_reloads_without_a_memory_or_onto_a_rolled_back_build(self):
        self.run_js(SETUP + """
            const u = make({ storage: null }); S.v = 'new'; await u.check(true); await pass(60000);
            assert.deepEqual([S.reloads, S.notes], [0, [true]]);
            S.notes.length = 0; S.busy = true;
            const w = make(); await w.check(true); S.v = 'old'; await w.check(true); S.busy = false; await pass(300000);
            assert.deepEqual([S.reloads, S.notes], [0, ['gone']]);
        """)

    def test_quiet_moments(self):
        self.run_js("""
            const at = (o) => reloadQuiet({ now: 100000, hidden: false, lastInput: 0, shownAt: 0, ...o });
            assert.deepEqual([at({}), at({ lastInput: 90000 }), at({ hidden: true, lastInput: 98000 }), at({ hidden: true, lastInput: 90000 }),
              at({ lastInput: 50000, shownAt: 95000 }), at({ lastInput: 97000, shownAt: 95000 })], [true, false, false, true, true, false]);
        """)


@unittest.skipIf(NODE is None, "未安装 node")
class FrameIdleTest(PageScriptCase):
    def test_frames_answer_for_themselves_and_silence_falls_back_to_known_signals(self):
        self.run_js("""
            const asked = [], frame = { contentWindow: { postMessage: (m, to) => asked.push([m, to]) } };
            frameTarget = (name) => name === 'chat' ? [frame, 'https://chat.example'] : [null, ''];
            assert.equal(await frameIdle('vault'), true);                       // 没开的框不挡
            for (const idle of [true, false]) {
              const answer = frameIdle('chat'), [msg, to] = asked.pop();
              assert.deepEqual([msg.type, to], ['idle', 'https://chat.example']);
              onFrameIdle({}, { id: msg.id, idle: !idle });                       // 别的框的回话不算
              onFrameIdle(frame, { id: msg.id, idle });
              assert.equal(await answer, idle);
            }
            FRAME_IDLE.waitMs = 5;
            document.activeElement = null; assert.equal(await frameIdle('chat'), true);
            CHAT_ACTIVITY.state = 'running'; assert.equal(await frameIdle('chat'), false);
            CHAT_ACTIVITY.state = 'idle'; document.activeElement = frame; assert.equal(await frameIdle('chat'), false);
            document.hidden = true; assert.equal(await frameIdle('chat'), true); document.hidden = false;
        """)

    def test_the_conversation_is_reopened_after_the_reload(self):
        self.run_js("""
            const box = new Map(); globalThis.sessionStorage = { getItem: k => box.get(k) ?? null, setItem: (k, v) => box.set(k, v), removeItem: k => box.delete(k) };
            const keep = (chat, at) => box.set(RELOAD.placeKey, JSON.stringify({ chat, at }));
            keep('/c/abc-1', CLOCK - 3000); resumePlace(); assert.equal(CHAT.back, '/c/abc-1'); assert.equal(box.size, 0);
            CHAT.back = ''; keep('/c/abc-1', CLOCK - 61000); resumePlace(); assert.equal(CHAT.back, '');
            keep('https://evil.example', CLOCK); resumePlace(); assert.equal(CHAT.back, '');
        """)


if __name__ == "__main__":
    unittest.main()
