"""Summarize completed suggestions locally. Only project codes and integers leave this script."""
import json
import re
import sys
from pathlib import Path

PROJECTS = {
    'halowebui': 'tower', 'hermes': 'lab', 'aicheckin': 'plaza', 'hub': 'plaza',
    'llm-gateway': 'power', 'webobsidian': 'library', 'halocamera': 'studio',
    'cfsm-sao': 'radar',
}


def summarize(items):
    city = {}
    seen = set()
    for item in items:
        if item.get('state') != 'done' or item['id'] in seen:
            continue
        seen.add(item['id'])
        title = str(item.get('title', ''))
        project = str(item.get('project') or '').lower()
        if 'pmp' in project or re.search('PMP|刷题站', title, re.I):
            continue
        code = PROJECTS.get(project, 'port')
        row = city.setdefault(code, [0, 0, 0])
        row[0] += 1
        row[1] += int(bool(re.search('修复|修正|修好|修补|纠正|bug|fix', title, re.I)))
        row[2] = max(row[2], int(item['at']))
    return city


if __name__ == '__main__':
    print(json.dumps(summarize(json.loads(Path(sys.argv[1]).read_text())['items']), sort_keys=True))
