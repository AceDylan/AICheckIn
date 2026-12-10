# -*- coding: utf-8 -*-
"""Search capture and local group organization. Synthetic responses; no service or browser profile needed."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from tests._support import StoreIsolationMixin, app_module
from tests.test_script_boot import NODE, RESPONSES, STUB, _inline_script


class SearchTodoStoreTest(StoreIsolationMixin, unittest.TestCase):
    def test_lost_response_replays_without_another_write_or_mirror(self):
        c = app_module.app.test_client()
        task = {"text": "买电池", "create_id": "a" * 32}
        with patch.object(app_module, "mirror_todos_later") as mirror:
            self.assertTrue(c.post("/api/todos", json=task).json["ok"])
            c.put("/api/todos/" + task["create_id"], json={"text": "买 5 号电池"})
            with patch.object(app_module, "_write_todos_locked", side_effect=AssertionError):
                items = c.post("/api/todos", json=task).json["todos"]
            self.assertEqual(mirror.call_count, 2)
        self.assertEqual([(t["id"], t["text"]) for t in items], [("a" * 32, "买 5 号电池")])
        other = app_module.app.test_client()
        self.assertEqual(other.get("/api/todos").json["todos"], items)
        again = other.post("/api/todos", json=dict(task, create_id="b" * 32)).json
        self.assertEqual(len(again["todos"]), 2)  # same words in an intentionally separate submit

    def test_keyed_request_still_requires_unlock_and_valid_input(self):
        c = app_module.app.test_client()
        with patch.object(app_module, "ADMIN_PASSWORD", "unit-test-only"):
            self.assertEqual(c.post("/api/todos", json={"text": "x", "create_id": "a"*32}).status_code, 403)
        for bad in [True, {}, "a" * 33, "../bad"]:
            self.assertEqual(c.post("/api/todos", json={"text": "x", "create_id": bad}).status_code, 400)
        self.assertEqual(c.get("/api/todos").json["todos"], [])


@unittest.skipUnless(NODE, "node unavailable")
class SearchAndGroupUiTest(unittest.TestCase):
    def run_js(self, body):
        script = "\n".join([
            Path(STUB).read_text(), "globalThis.__RESPONSES = " + json.dumps(RESPONSES) + ";",
            """const assert = require('node:assert/strict');
            for (const id of ['homeSearch','homeSearchForm','homeSearchList','groupArrange','linkList','omniInput','omniList','libView']) {
                const t = el(id); t.events = {};
                t.addEventListener = (k, f) => (t.events[k] ||= []).push(f);
            }
            const emit = (id, k, ev = {}) => el(id).events[k].forEach(f => f({preventDefault(){}, stopPropagation(){}, ...ev}));
            const type = (id, v) => { el(id).value = v; emit(id, 'input'); };
            const key = (id, v, extra) => emit(id, 'keydown', {key:v,...extra});
            const tick = () => new Promise(resolve => setTimeout(resolve,5));""",
            _inline_script(), "setTimeout(async () => { try {",
            body, "assert.deepEqual(__CALLS.errors.concat(__CALLS.rejections), []); console.log('ok');",
            "} catch(e) { console.error(e); process.exitCode = 1; } }, 30);",
        ])
        p = subprocess.run([NODE], input=script, text=True, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ok", p.stdout)

    def test_plain_search_typing_and_escape_do_not_write(self):
        self.run_js("""
            let writes = 0; todoApi = async () => { writes++; return {ok:true,todos:[]}; };
            const open = []; openUrl = url => open.push(url);
            for (const text of ['电池','待办','待办事项 买电池','我待办 买电池']) {
                type('homeSearch', text); assert.ok(!HOME_SEARCH.rows.some(r=>r.type==='todo'));
            }
            type('homeSearch','待办 买电池'); assert.equal(HOME_SEARCH.rows.filter(r=>r.type==='todo').length,1);
            key('homeSearch','Enter',{isComposing:true}); key('homeSearch','Escape');
            type('homeSearch','买电池'); key('homeSearch','Enter');
            assert.equal(open.length,1);
            $('omniModal').classList.add('show'); type('omniInput','待办 买电池');
            assert.equal(omniActions.filter(r=>r.type==='todo').length,1);
            key('omniInput','Escape'); assert.equal(omniShown(),false);
            await tick(); assert.equal(writes,0);
        """)

    def test_selection_is_shared_locked_and_retryable(self):
        self.run_js("""
            const posted = []; let fail = true;
            todoApi = async (url, method, body) => {
                assert.equal(url,'/api/todos');
                if (method === 'GET') return {ok:true,todos:[]};
                posted.push(body);
                return fail ? {ok:false, error:'offline'} : {ok:true,todos:[{id:body.create_id,text:body.text}]};
            };
            type('homeSearch','待办  买   电池');
            key('homeSearch','Enter'); emit('homeSearchForm','submit'); await TODO.queue;
            assert.equal(posted.length,1); assert.equal($('homeSearch').value,'待办  买   电池');
            fail = false; key('homeSearch','Enter'); await tick();
            assert.deepEqual(posted,[posted[0],posted[0]]); assert.equal(posted[0].text,'买 电池');
            assert.equal($('homeSearch').value,''); assert.equal(todoItems()[0].text,'买 电池');
            $('omniModal').classList.add('show'); type('omniInput','待办 <明天>');
            assert.ok($('omniList').innerHTML.includes('&lt;明天&gt;'));
            const act = () => emit('omniList','click',{target:{closest:()=>({dataset:{omniAct:omniActions.findIndex(r=>r.type==='todo')}})}});
            STATE.admin_unlocked = false; act(); await tick();
            assert.equal(posted.length,2); assert.equal(omniShown(),true);
            STATE.admin_unlocked = true; act(); act(); await tick();
            assert.equal(posted.length,3); assert.equal(posted[2].text,'<明天>'); assert.equal(omniShown(),false);
        """)

    def test_late_success_leaves_a_new_draft_intact(self):
        self.run_js("""
            let finish; const hold = new Promise(r => {finish=r;});
            todoApi = async () => { await hold; return {ok:true,todos:[]}; };
            type('homeSearch','待办 一'); key('homeSearch','Enter');
            type('homeSearch','另一个搜索'); type('homeSearch','待办 一'); finish(); await tick();
            assert.equal($('homeSearch').value,'待办 一');
        """)

    def test_group_organize_only_changes_this_icon_view(self):
        self.run_js("""
            document.cookie = 'bh_link_view=tiles'; LIB.page='daily';
            STATE.link_groups.push({id:'else',name:'第二组',links:[]});
            renderLinks(); const original = $('linkList').innerHTML;
            assert.ok(original.includes('<a class="tile-link" href="https://docs.example"'));
            assert.equal($('groupArrange').hidden,false);
            writePref = () => assert.fail('organize must not write a preference'); window.scrollTo = () => assert.fail('unexpected page scroll');
            emit('groupArrange','click'); let editing = $('linkList').innerHTML;
            assert.ok(editing.includes('<summary class="tile-link"')); assert.ok(!editing.includes('<a class="tile-link"'));
            for (const op of ['editLink','togglePinLink','toggleHomeLink','moveLinkTo']) assert.ok(editing.includes(op));
            assert.equal($('groupArrange').textContent,'完成整理');
            const menu = {open:true,querySelector:()=>({focus(){}})};
            key('linkList','Escape',{target:{closest:()=>menu}}); assert.equal(menu.open,false); assert.equal(LIB.organizing,'daily');
            key('linkList','Escape',{target:{closest:()=>null}}); assert.equal($('linkList').innerHTML,original);
            emit('groupArrange','click'); LIB.page='else'; renderLinks(); assert.equal(LIB.organizing,'');
            LIB.page='daily'; renderLinks(); assert.equal($('linkList').innerHTML,original);
            emit('groupArrange','click'); STATE.admin_unlocked=false; renderLinks();
            assert.equal($('groupArrange').hidden,true); assert.equal(LIB.organizing,'');
            STATE.admin_unlocked=true; setCookie('bh_link_view=rows'); renderLinks();
            assert.equal($('groupArrange').hidden,true);
        """)
