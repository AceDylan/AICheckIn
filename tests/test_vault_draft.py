# -*- coding: utf-8 -*-
"""笔记框里没存上的修改：Hub 换框前要护住它（协议见 index.html「笔记框里没存上的修改」）。

把模板里的主脚本放进 node + DOM 替身里真跑（同 test_open_note），逐条看：
  - 对面回 save-blocked：不换框、留在笔记页、提示条说清楚是哪篇，「重试」再问一次同一篇；
  - 没回话：已知有草稿就不换框、提示；干净（或旧版不报草稿）照旧换新框（后者见 test_open_note）；
  - 没找到 / 旧版不说原因：框干净才换；有草稿先请它存（flush），存好了再换，存不了 / 超时就不换、提示；
  - Hub 自己要换框（reopenVaultAt → openVault(true)）同样先存；
  - 锁定：不被草稿挡住——框立刻藏起来不接收操作，最多等 800ms 让它存，然后拆框、请对面退出；
  - 草稿 / flush 回话只认当前笔记框、配置的源和对得上的 id。
"""
import copy
import json
import os
import subprocess
import tempfile
import unittest
from urllib.parse import quote

from tests.test_script_boot import CONFIGS_RESPONSE, NODE, RESPONSES, STUB, _inline_script

VAULT = "https://notes.example"

SCENARIO = r"""
const L = {};
globalThis.addEventListener = (type, fn) => { (L[type] = L[type] || []).push(fn); };
VIEWS.push('chat', 'vault');
for (const n of ['chat', 'vault']) {
  const v = el('view-' + n);
  v.id = 'view-' + n;
  v.classList.toggle = function (cls, on) { if (cls === 'active' && on) activeView = n; origToggle.call(this, cls, on); };
}
const origCreate = document.createElement;
document.createElement = (tag) => { const e = origCreate(tag); e.remove = () => { e.removed = true; }; return e; };
const frames = [], hops = [];
el('vaultStage').appendChild = (f) => { frames.push(f); };
// 页面用 iframe:not([data-retiring]) 找笔记框：拆掉的、正在存最后一笔的都不算。
el('vaultStage').querySelector = () => frames.filter((f) => !f.removed && !f.dataset.retiring).pop() || null;
document.body.appendChild = (h) => { hops.push(h); };
el('vaultNoteRetry').addEventListener = (type, fn) => { el('vaultNoteRetry').__click = fn; };
__SCRIPT__
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
setTimeout(async () => {
  const out = { steps: [] };
  const posted = [];
  const live = () => { const cw = { postMessage: (d, o) => posted.push({ d, o }) }; vaultFrame().contentWindow = cw; return cw; };
  const fromVault = (cw, data, extra) => (L.message || []).forEach((fn) => fn(Object.assign({
    source: cw, origin: __VAULT__, data: Object.assign({ source: 'webobsidian' }, data),
  }, extra || {})));
  const last = (type) => posted.filter((m) => m.d.type === type).pop();
  const count = (type) => posted.filter((m) => m.d.type === type).length;
  const logouts = () => __CALLS.fetches.filter((u) => u.endsWith('/auth/hub/logout')).length;
  const snap = (label) => {
    const hop = hops[hops.length - 1];
    out.steps.push({ label, view: currentViewName(), alive: frames.filter((f) => !f.removed).length, total: frames.length,
                     retiring: frames.filter((f) => f.dataset.retiring && !f.removed).length,
                     note: !el('vaultNote').hidden, text: el('vaultNoteText').textContent, retry: !el('vaultNoteRetry').hidden,
                     flushes: count('flush'), asks: count('open-note'), logouts: logouts(), hop: hop ? hop.src : '' });
  };

  switchView('vault');
  let cw = live();
  fromVault(cw, { type: 'ready' });
  // 别的源 / 别的窗口报的草稿不算数
  fromVault(cw, { type: 'draft', dirty: true, blocked: true, path: '项目/计划.md' }, { origin: 'https://evil.example' });
  fromVault({}, { type: 'draft', dirty: true, blocked: true, path: '项目/计划.md' });
  out.foreignDraftIgnored = !vaultDraftAtRisk();
  fromVault(cw, { type: 'draft', dirty: true, blocked: true, path: '项目/计划.md' });
  out.atRisk = vaultDraftAtRisk();
  snap('ready');

  // save-blocked：不换框，提示 + 重试
  openVaultNote('p/2.md');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: false, reason: 'save-blocked', holding: '项目/计划.md' });
  snap('save-blocked');
  el('vaultNoteRetry').__click();
  out.retryPath = last('open-note').d.path;
  snap('retry');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: true });
  snap('retry ok');

  // 没回话，已知有草稿（没冲突、只是没存）：不换框
  fromVault(cw, { type: 'draft', dirty: true, blocked: false, path: '项目/计划.md' });
  openVaultNote('p/4.md');
  await sleep(2700);
  snap('timeout dirty');
  fromVault(cw, { type: 'draft', dirty: false, blocked: false, path: '项目/计划.md' });
  snap('draft clean');

  // 已确认目标没找到/非法/读错：有草稿也不重建、也不请求保存。会话过期才先存后换。
  fromVault(cw, { type: 'draft', dirty: true, blocked: false, path: '项目/计划.md' });
  openVaultNote('p/6.md');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: false, reason: 'not-found' });
  snap('not-found kept');
  fromVault(cw, { type: 'draft', dirty: false, blocked: false, path: '项目/计划.md' });
  snap('missing notice stays after draft status');
  openVaultNote('p/6.md');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: false, reason: 'invalid' });
  snap('invalid kept');
  openVaultNote('p/6.md');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: false, reason: 'error' });
  snap('read error kept');
  fromVault(cw, { type: 'draft', dirty: true, blocked: false, path: '项目/计划.md' });
  openVaultNote('p/6.md');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: false, reason: 'reauth' });
  snap('reauth asks to flush');
  out.flushOrigin = last('flush').o;
  fromVault(cw, { type: 'flush', id: last('flush').d.id + 7, ok: true, dirty: false });
  fromVault({}, { type: 'flush', id: last('flush').d.id, ok: true, dirty: false });
  fromVault(cw, { type: 'flush', id: last('flush').d.id, ok: true, dirty: false }, { origin: 'https://evil.example' });
  await sleep(0);
  snap('stray flush answers ignored');
  fromVault(cw, { type: 'flush', id: last('flush').d.id, ok: true, dirty: false });
  await sleep(0);
  snap('flushed then swapped');

  // 新框；旧版式的拒绝（没 reason）+ 有冲突的草稿：存不了 → 不换
  cw = live();
  fromVault(cw, { type: 'ready' });
  fromVault(cw, { type: 'draft', dirty: true, blocked: true, path: 'a/b.md' });
  openVaultNote('p/7.md');
  fromVault(cw, { type: 'open-note', id: last('open-note').d.id, ok: false });
  fromVault(cw, { type: 'flush', id: last('flush').d.id, ok: false, dirty: true });
  await sleep(0);
  snap('flush failed');

  // Hub 自己要换框：同样先存；对面不回话 → 到点不换
  reopenVaultAt('/note/x.md');
  snap('hub swap waits');
  await sleep(1600);
  snap('hub swap flush timeout');

  // 锁定：框立刻藏起来，存好了才拆、才请对面退出
  closeVault(true);
  out.frameAfterLock = vaultFrame() === null;
  snap('lock flushing');
  fromVault(cw, { type: 'flush', id: last('flush').d.id, ok: true, dirty: false });
  await sleep(0);
  snap('lock flushed');

  // 再开一张、有草稿、锁定时对面不回话：最多等 800ms
  switchView('bookmarks'); switchView('vault');
  cw = live();
  fromVault(cw, { type: 'ready' });
  fromVault(cw, { type: 'draft', dirty: true, blocked: false, path: 'a/c.md' });
  closeVault(true);
  snap('lock no answer');
  await sleep(900);
  snap('lock gave up waiting');

  // 干净的框锁定：立刻拆、立刻退出，不问
  switchView('bookmarks'); switchView('vault');
  cw = live();
  fromVault(cw, { type: 'ready' });
  fromVault(cw, { type: 'draft', dirty: false, blocked: false, path: 'a/c.md' });
  closeVault(true);
  snap('lock clean');

  out.errors = __CALLS.errors;
  console.log(JSON.stringify(out));
}, 60);
"""


def note_target(path):
    to = "/note/" + "/".join(quote(part, safe="") for part in path.split("/"))
    return "/vault/open?to=" + quote(to, safe="") + "&theme=dark"


@unittest.skipIf(NODE is None, "未安装 node，跳过")
class VaultDraftTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        responses = copy.deepcopy(RESPONSES)
        responses["/api/configs"] = dict(copy.deepcopy(CONFIGS_RESPONSE), vault={"url": VAULT, "inbox": "收件箱"},
                                         vault_embed={"url": VAULT})
        with open(STUB, encoding="utf-8") as fh:
            stub = fh.read()
        harness = "\n".join([stub, "globalThis.__RESPONSES = %s;" % json.dumps(responses),
                             SCENARIO.replace("__SCRIPT__", _inline_script()).replace("__VAULT__", json.dumps(VAULT))])
        with tempfile.NamedTemporaryFile("w", suffix=".cjs", delete=False, encoding="utf-8") as fh:
            fh.write(harness)
            path = fh.name
        try:
            proc = subprocess.run([NODE, path], capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(path)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr[-2000:])
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])
        cls.s = {step["label"]: step for step in cls.out["steps"]}

    def test_script_runs_without_errors(self):
        self.assertEqual(self.out["errors"], [])

    def test_only_the_current_frame_on_its_origin_reports_a_draft(self):
        self.assertTrue(self.out["foreignDraftIgnored"])
        self.assertTrue(self.out["atRisk"])

    def test_save_blocked_keeps_the_frame_and_says_which_note(self):
        step = self.s["save-blocked"]
        self.assertEqual((step["view"], step["alive"], step["total"]), ("vault", 1, 1))
        self.assertTrue(step["note"] and step["retry"])
        self.assertEqual(step["text"], "切换未完成：《计划》有未保存的修改（保存冲突），请先在笔记里处理")
        self.assertEqual(step["flushes"], 0)   # 对面已经说了存不了：不再催

    def test_retry_asks_again_for_the_same_note_and_success_clears_the_notice(self):
        self.assertEqual(self.out["retryPath"], "p/2.md")
        self.assertFalse(self.s["retry"]["note"])
        self.assertEqual(self.s["retry"]["asks"], self.s["save-blocked"]["asks"] + 1)
        self.assertEqual(self.s["retry ok"]["total"], 1)

    def test_no_answer_with_a_known_draft_keeps_the_frame(self):
        step = self.s["timeout dirty"]
        self.assertEqual((step["view"], step["alive"], step["total"]), ("vault", 1, 1))
        self.assertTrue(step["note"])
        self.assertIn("《计划》有未保存的修改（暂时没能保存）", step["text"])

    def test_the_notice_folds_away_once_the_note_is_saved(self):
        self.assertFalse(self.s["draft clean"]["note"])

    def test_known_target_failures_never_replace_or_flush_the_existing_frame(self):
        for name, phrase in (("not-found kept", "未找到"), ("invalid kept", "有效"), ("read error kept", "暂时无法读取")):
            step = self.s[name]
            self.assertEqual((step["alive"], step["total"], step["flushes"]), (1, 1, 0))
            self.assertTrue(step["note"])
            self.assertIn(phrase, step["text"])
            self.assertIn("p/6.md", step["text"])
        self.assertTrue(self.s["missing notice stays after draft status"]["note"])
        self.assertTrue(self.s["read error kept"]["retry"])

    def test_expired_session_with_a_draft_saves_first_then_swaps(self):
        asked = self.s["reauth asks to flush"]
        self.assertEqual((asked["alive"], asked["total"]), (1, 1))
        self.assertEqual(asked["flushes"], 1)
        self.assertEqual(self.out["flushOrigin"], VAULT)
        stray = self.s["stray flush answers ignored"]
        self.assertEqual((stray["alive"], stray["total"]), (1, 1))
        done = self.s["flushed then swapped"]
        self.assertEqual((done["alive"], done["total"]), (1, 2))
        self.assertTrue(done["hop"].startswith(note_target("p/6.md")), done["hop"])
        self.assertFalse(done["note"])

    def test_a_refusal_whose_save_fails_keeps_the_frame(self):
        step = self.s["flush failed"]
        self.assertEqual((step["alive"], step["total"]), (1, 2))
        self.assertTrue(step["note"])
        self.assertIn("《b》有未保存的修改（保存冲突）", step["text"])

    def test_a_hub_initiated_swap_saves_first_and_gives_up_without_an_answer(self):
        waits = self.s["hub swap waits"]
        self.assertEqual(waits["flushes"], self.s["flush failed"]["flushes"] + 1)
        self.assertEqual(waits["total"], 2)
        late = self.s["hub swap flush timeout"]
        self.assertEqual((late["alive"], late["total"]), (1, 2))
        self.assertTrue(late["note"] and late["retry"])

    def test_locking_hides_the_frame_at_once_and_signs_out_after_it_saved(self):
        self.assertTrue(self.out["frameAfterLock"])
        flushing = self.s["lock flushing"]
        self.assertEqual(flushing["retiring"], 1)
        self.assertEqual(flushing["flushes"], self.s["hub swap waits"]["flushes"] + 1)
        self.assertEqual(flushing["logouts"], 0)   # 先退出它就存不上了
        self.assertFalse(flushing["note"])
        done = self.s["lock flushed"]
        self.assertEqual((done["retiring"], done["alive"]), (0, 0))
        self.assertEqual(done["logouts"], 1)

    def test_locking_never_waits_more_than_a_moment(self):
        waiting = self.s["lock no answer"]
        self.assertEqual((waiting["retiring"], waiting["logouts"]), (1, self.s["lock flushed"]["logouts"]))
        gave_up = self.s["lock gave up waiting"]
        self.assertEqual((gave_up["retiring"], gave_up["alive"]), (0, 0))
        self.assertEqual(gave_up["logouts"], waiting["logouts"] + 1)

    def test_locking_a_clean_frame_is_immediate(self):
        step = self.s["lock clean"]
        self.assertEqual((step["retiring"], step["alive"]), (0, 0))
        self.assertEqual(step["logouts"], self.s["lock gave up waiting"]["logouts"] + 1)
        self.assertEqual(step["flushes"], self.s["lock no answer"]["flushes"])


class VaultDraftShapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "templates", "index.html"), encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_the_notice_is_a_strip_in_the_vault_view_not_a_toolbar(self):
        view = self.html[self.html.index('id="view-vault"'):]
        view = view[:view.index("</section>")]
        self.assertIn('class="chat-note vault-note" id="vaultNote" role="alert" hidden', view)
        self.assertLess(view.index('id="vaultNote"'), view.index('id="vaultStage"'))

    def test_lock_flush_is_bounded(self):
        self.assertIn("const VAULT_LOCK_FLUSH_MS = 800;", self.html)


if __name__ == "__main__":
    unittest.main()
