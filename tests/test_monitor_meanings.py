"""Offline field configuration and the same monitor controls used by the home page."""
import copy
import unittest

from tests._support import StoreIsolationMixin, app_module as m
from tests.test_ux_0926 import NODE, run_page


class MonitorConfigTest(StoreIsolationMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = m.app.test_client()
        self.write_config({"configs": [], "bookmarks": []})
        common = {"method": "GET", "url": "https://api.example.invalid", "json_path": "data", "headers": {}}
        self.site = {"name": "demo", "url": "https://demo.example.invalid", "fields": [
            dict(common, id="cash", label="钱包", type="amount", warn_below=0),
            dict(common, id="allowance", label="额度", type="amount", reset_field_id="reset"),
            dict(common, id="reset", label="额度周期", type="time", time_kind="quota_reset",
                 warn_days=21, value="2026-12-10", raw=1796860800),
            dict(common, id="legacy", label="重置", type="time", warn_days=0),
            dict(common, id="renew", label="renewal", type="time", time_kind="expiry", warn_days=7),
            dict(common, id="date", label="日期", type="time", time_kind="ordinary")]}

    def test_metadata_round_trips_without_changing_legacy_or_reminder_settings(self):
        self.assertEqual(self.client.post("/api/bookmarks", json=self.site).status_code, 200)
        def fields():
            return {f["id"]: f for f in self.client.get("/api/configs").json["bookmarks"][0]["fields"]}
        f = fields()
        self.assertEqual(f["allowance"]["reset_field_id"], "reset")
        self.assertNotIn("reset_field_id", f["cash"])
        self.assertEqual(f["legacy"]["warn_days"], 0)
        self.assertNotIn("time_kind", f["legacy"])
        self.assertEqual(f["reset"]["warn_days"], 21)
        self.assertEqual(f["renew"]["time_kind"], "expiry")
        self.assertEqual(f["date"]["time_kind"], "ordinary")
        # An old client can rename/reorder fields without knowing the new metadata.
        payload = copy.deepcopy(self.site)
        payload["fields"].reverse()
        for item in payload["fields"]:
            for key in ("time_kind", "reset_field_id", "warn_days", "warn_below"):
                item.pop(key, None)
        self.assertEqual(self.client.put("/api/bookmarks/0", json=payload).status_code, 200)
        self.assertEqual(fields(), f)
        # Explicit detach and date reclassification in the same save: no migration, no refetch.
        for item in payload["fields"]:
            if item["id"] == "allowance":
                item["reset_field_id"] = None
            if item["id"] == "reset":
                item["time_kind"] = "ordinary"
        self.assertEqual(self.client.put("/api/bookmarks/0", json=payload).status_code, 200)
        f = fields()
        self.assertNotIn("reset_field_id", f["allowance"])
        self.assertEqual((f["reset"]["time_kind"], f["reset"]["warn_days"], f["reset"]["raw"]),
                         ("ordinary", 21, 1796860800))

    def test_bad_relationship_is_rejected_without_writing(self):
        for target in ("missing", "cash", "renew", "date", "allowance", []):
            with self.subTest(target=target):
                site = copy.deepcopy(self.site)
                site["fields"][1]["reset_field_id"] = target
                self.assertEqual(self.client.post("/api/bookmarks", json=site).status_code, 400)
        self.site["fields"][2]["time_kind"] = "typo"
        self.assertEqual(self.client.post("/api/bookmarks", json=self.site).status_code, 400)
        self.assertEqual(self.read_config()["bookmarks"], [])


@unittest.skipIf(NODE is None, "node required for UI tests")
class MonitorViewTest(unittest.TestCase):
    def check_view(self, js, before=""):
        p = run_page(js, before)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ok", p.stdout)

    def test_each_category_counts_sites_once_and_home_filter_shows_the_matching_fields(self):
        self.check_view("""
            const date = (id, days) => ({id, label:id, type:'time', raw:Date.now()/1000+days*86400, value:'date'});
            const low = id => ({id, label:id, type:'amount', value:'0', warn_below:3});
            const b = {name:'mixed', url:'https://mixed.example', fields:[
              {id:'normal', label:'normal', value:88}, {id:'err', label:'err', error:'HTTP 401'},
              date('late', -1), date('due', 1), low('credit_1'), low('credit_2')]};
            STATE.bookmarks = [b, {name:'quiet', url:'https://quiet.example', fields:[
              {...low('off'),enabled:false}, {label:'sleep',error:'offline',snooze_until:Date.now()/1000+1000}]}];
            const {counts,total} = monitorAlertSummary(STATE.bookmarks);
            assert.deepEqual(counts,{error:1,expired:1,low:1,soon:1});
            assert.equal(total,1); assert.equal(bookmarkAlert(b),'error');
            renderHomeNotice();
            const notice=$('homeNotice').innerHTML;
            assert.ok(notice.includes('1 个站点需留意') && notice.includes('1 个余额偏低'));
            $('homeNotice').clickHandler({target:{closest:()=>({dataset:{homeAlert:'low'}})}});
            assert.equal(LIB.page,'monitor'); assert.equal(bmAlertFilter,'low');
            const card=$('bmList').innerHTML;
            assert.ok(card.includes('alert-error') && card.includes('credit_1') && card.includes('credit_2'),card);
            assert.ok(!card.includes('title="normal"') && !card.includes('fields-more') && !card.includes('quiet.example'));
            assert.ok($('bmAlerts').innerHTML.includes('data-alert="low"') && !$('bmAlerts').innerHTML.includes('NaN'));
            writePref('bh_bm_view','list'); renderBookmarks();
            const row=$('bmList').innerHTML;
            assert.ok(row.includes('credit_1：0') && row.includes('credit_2：0') && row.includes('取数失败'),row);
            assert.ok(!row.includes('检查字段') && !row.includes('更新 cURL'),row);
        """, """document.getElementById('homeNotice').addEventListener = (k, cb) => { if (k==='click') document.getElementById('homeNotice').clickHandler=cb; };""")

    def test_invalid_values_never_turn_into_low_zero(self):
        self.check_view("""
            for (const v of [null,'','-','n/a','NaN','  ','out of 9','1,2', true, Infinity]) {
              assert.equal(fieldAlert({value:v, warn_below:20}),'',String(v));
            }
            assert.equal(fieldAlert({value:'0',warn_below:'1'}),'low');
            assert.equal(fieldAlert({value:'1,456.5',warn_below:'2000'}),'low');
            assert.equal(fieldAlert({value:'$3.00',warn_below:5}),'low');
            assert.equal(fieldAlert({value:'3 点',unit:'点',warn_below:5}),'low');
            assert.equal(fieldAlert({value:'3',warn_below:'3'}),'');
        """)

    def test_date_meaning_and_amount_links_are_independent_of_labels(self):
        self.check_view("""
            const t = {label:'重置时间',type:'time',raw:Date.now()/1000-7201,value:'x',warn_days:9};
            assert.equal(fieldAlert(t),'expired');
            for (const time_kind of ['quota_reset','ordinary']) {
              assert.equal(fieldAlert({...t,time_kind}), '');
              assert.equal(fieldAlert({...t,time_kind,error:'failed'}),'error');
              assert.ok(!compactFieldValue({...t,time_kind}).includes('过期'));
            }
            assert.equal(fieldAlert({...t,time_kind:'expiry'}),'expired');
            assert.equal(fieldAlert({...t,time_kind:'expiry',warn_days:0}),'');
            assert.ok(!fieldItemHtml({...t,time_kind:'expiry'},true,0).includes('不再提醒'));
            const d=newDraftField(), r=newDraftField();
            Object.assign(r,{type:'time',time_kind:'quota_reset',label:'Cycle',warn_days:'12'});
            Object.assign(d,{label:'Credits',reset_field_id:r.id});
            bmDraftFields=[d,r];
            const html=fieldEditorItemHtml(d,0,2);
            assert.ok(html.includes('value="'+r.id+'" selected>Cycle'),html);
            assert.equal(draftToPayload(d).reset_field_id, draftToPayload(r).id);
            assert.equal(draftToPayload(r).warn_days,12);
            assert.equal(draftToPayload(draftFromField({...r,time_kind:undefined,warn_days:0})).warn_days,0);
            const f={type:'amount',label:'额度',value:'40',daily:[['2026-12-01',60],['2026-12-03',40]]};
            assert.ok(fieldItemHtml({...f,label:'钱包'},true,0).includes('约还能用 4 天'));
            assert.ok(!fieldItemHtml({...f,reset_field_id:r.id},true,0).includes('日均用'));
            // 升级前就有的站点还没选日期用途：带「刷新时间」的照旧只画线，选了用途才按关联算。
            const legacy={id:'rst',label:'刷新时间',type:'time',raw:Date.now()/1000+7200,value:'x',warn_days:0};
            assert.ok(!fieldsBlockHtml({fields:[f,legacy]},0).includes('日均用'));
            assert.ok(fieldsBlockHtml({fields:[f,{...legacy,time_kind:'quota_reset'}]},0).includes('日均用'));
            assert.ok(fieldsBlockHtml({fields:[f,{...legacy,label:'到期'}]},0).includes('日均用'));
        """)
