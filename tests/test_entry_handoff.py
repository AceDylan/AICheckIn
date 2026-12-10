"""测试实际页面脚本的表单事件、刷新、锁定与嵌入交接；只使用本地 Node 与合成数据。"""
import json
from pathlib import Path
import subprocess
import unittest

from tests.test_script_boot import NODE, RESPONSES, STUB, _inline_script


@unittest.skipUnless(NODE, "需要 Node")
class EntryHandoffTest(unittest.TestCase):
    def verify(self, scenario):
        script = Path(__file__).parent / "support" / "entry_handoff.cjs"
        result = subprocess.run([NODE, str(script)], text=True, capture_output=True, timeout=30,
                                input=json.dumps({"script": _inline_script(), "stub": Path(STUB).read_text(),
                                                  "responses": RESPONSES, "scenario": scenario}))
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])
        self.assertIn("entry handoffs passed", result.stdout)

    def test_frontend_user_paths(self):
        self.verify("handoff")

    def test_shared_link_destination_previews(self):
        self.verify("share")

    def test_copy_matching_group_links(self):
        self.verify("markdown")
