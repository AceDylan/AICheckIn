"""Summarize completed suggestions locally. Only project codes and integers leave this script."""
import json
import re
import sys
import time
from pathlib import Path

PROJECTS = {
    'halowebui': 'tower', 'hermes': 'lab', 'aicheckin': 'plaza', 'hub': 'plaza',
    'llm-gateway': 'power', 'webobsidian': 'library', 'halocamera': 'studio',
    'cfsm-sao': 'radar',
}

# Fallback when older suggestions have no explicit `project` tag: only match clear service names.
TITLE_HINTS = (
    (re.compile(r'HaloWebUI', re.I), 'tower'),
    (re.compile(r'WebObsidian|Obsidian|知识库', re.I), 'library'),
    (re.compile(r'HaloCamera|相机', re.I), 'studio'),
    (re.compile(r'llm-gateway|模型网关', re.I), 'power'),
    (re.compile(r'cfsm-sao', re.I), 'radar'),
    (re.compile(r'AICheckIn|\bHub\b|书签|戒烟', re.I), 'plaza'),
    (re.compile(r'\bHermes\b', re.I), 'lab'),
)

REPAIR_RE = re.compile(r'修复|修正|修好|修补|纠正|bug|fix', re.I)
PMP_RE = re.compile(r'PMP|刷题站', re.I)


def _classify(project, title):
    if project in PROJECTS:
        return PROJECTS[project]
    if not project:
        for pattern, code in TITLE_HINTS:
            if pattern.search(title):
                return code
    return 'port'


def summarize(items, now=None):
    city = {}
    seen = set()
    cutoff = (time.time() if now is None else float(now)) - 7 * 86400
    for item in items:
        if item.get('state') != 'done' or item['id'] in seen:
            continue
        seen.add(item['id'])
        title = str(item.get('title', ''))
        project = str(item.get('project') or '').strip().lower()
        if 'pmp' in project or PMP_RE.search(title):
            continue
        code = _classify(project, title)
        at = max(0, int(item.get('at') or 0))
        row = city.setdefault(code, [0, 0, 0, 0])
        row[0] += 1
        row[1] += int(bool(REPAIR_RE.search(title)))
        row[2] = max(row[2], at)
        if at >= cutoff:
            row[3] += 1
    return city


if __name__ == '__main__':
    print(json.dumps(summarize(json.loads(Path(sys.argv[1]).read_text())['items']), sort_keys=True))
