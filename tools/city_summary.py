"""Summarize completed suggestions locally. Only project codes, integers and the layout of the city leave this script.

Hermes forgets a finished suggestion after 14 days, so the counts come from a ledger of every one
ever seen (`collect`), not from what the source still holds.
"""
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


def collect(ledger, items):
    """The ledger ({id: [building, repair, finished at]}) brought up to date with *items*.

    What the source no longer lists stays; what it lists as anything but done (reopened, turned
    down) goes, and so does a PMP item.
    """
    book = dict(ledger)
    for item in items:
        key = str(item['id'])
        title = str(item.get('title', ''))
        project = str(item.get('project') or '').strip().lower()
        if item.get('state') != 'done' or 'pmp' in project or PMP_RE.search(title):
            book.pop(key, None)
            continue
        book[key] = [_classify(project, title), int(bool(REPAIR_RE.search(title))), max(0, int(item.get('at') or 0))]
    return book


def waiting(items):
    """{building: how many suggestions still wait for the user's decision}. PMP stays out, as in the ledger."""
    counts = {}
    for item in items:
        title = str(item.get('title', ''))
        project = str(item.get('project') or '').strip().lower()
        if item.get('state') == 'open' and 'pmp' not in project and not PMP_RE.search(title):
            code = _classify(project, title)
            counts[code] = counts.get(code, 0) + 1
    return counts


def rollup(ledger, now=None, pending=None):
    """{building: [done, repairs, latest, done in the last 7 days, waiting]}."""
    city = {code: [0, 0, 0, 0, n] for code, n in (pending or {}).items()}
    cutoff = (time.time() if now is None else float(now)) - 7 * 86400
    for code, repair, at in ledger.values():
        row = city.setdefault(code, [0, 0, 0, 0, 0])
        row[0] += 1
        row[1] += repair
        row[2] = max(row[2], at)
        row[3] += int(at >= cutoff)
    return city


SPOT_RE = re.compile(r'^([a-z]{1,16})@(\d{1,2})\.(\d{1,2})(f?)$')
CITY_X = 20     # where the city begins on the map of 星港建设 (HaloWebUI, orbit/ground.ts)
CITY_SIZE = 21
DECK_SIZES = (8, 10, 12, 14, 16, 18)    # the deck beside it, by how often it was widened (orbit/base-data.ts)
DECK_START = 'dock@3.3 road@5.4 road@6.4 road@7.4 road@4.5 road@4.6 road@4.7'    # before anything was moved
LOOKS = ('deck', 'hour', 'things', 'people')    # of what is chosen under 设置 (orbit/yard-look.ts), what shows in a picture


def _count(save, key):
    """A counter of the save; 0 when it is missing or not a number."""
    value = (save.get('n') or {}).get(key)
    return max(0, int(value)) if isinstance(value, (int, float)) else 0


def yard(state):
    """What the player put up, out of HaloWebUI's orbit_state.json: {land, map, gift, deck, look, coin, till}.

    `map` counts in cells of the city itself, `deck.map` in cells of the deck. `till` is what the
    port earns an hour and when it was last emptied, once HaloWebUI wrote it down (noteRate). Only codes
    and integers; None when nobody has played.
    """
    games = [g for g in (state.get('games') or {}).values() if isinstance(g, dict)]
    if not games:
        return None
    save = max(games, key=lambda g: g.get('at') or 0)
    counts, chosen = save.get('n') or {}, save.get('pref') or {}
    size = DECK_SIZES[min(len(DECK_SIZES) - 1, _count(save, 'base.land'))]
    text = ((save.get('doc') or {}).get('base') or {}).get('v') or DECK_START
    rate = str(((save.get('doc') or {}).get('till') or {}).get('v') or '')
    city, deck = {}, {}
    for token in text.split(' '):
        m = SPOT_RE.match(token)
        if not m:
            continue
        x, y, kind = int(m[2]), int(m[3]), m[1] + ('.f' if m[4] else '')
        if x < size and y < size:
            deck[f'{x}-{y}'] = kind
        elif 0 <= x - CITY_X < CITY_SIZE and y < CITY_SIZE:
            city[f'{x - CITY_X}-{y}'] = kind
    return {
        'land': sorted(key[5:] for key in save.get('own') or [] if re.match(r'^plot\.[0-4]-[0-4]$', str(key))),
        'map': city,
        'gift': {key[5:]: _count(save, key) for key in counts if key.startswith('gift.')},
        'deck': {'size': size, 'map': deck, 'level': {**{key[3:]: _count(save, key) for key in counts if key.startswith('lv.')},
                                                     'dock': max(1, _count(save, 'lv.dock'))}},
        'look': {key: chosen[f'yard.{key}'] for key in LOOKS if re.fullmatch('[a-z]{1,8}', str(chosen.get(f'yard.{key}', '')))},
        'coin': max(0, _count(save, 'coin.in') - _count(save, 'coin.out')),
        **({'till': [int(rate), _count(save, 'base.at')]} if re.fullmatch(r'[0-9]{1,7}', rate) and _count(save, 'base.at') else {}),
    }


def summarize(items, now=None):
    return rollup(collect({}, items), now, waiting(items))


if __name__ == '__main__':
    print(json.dumps(summarize(json.loads(Path(sys.argv[1]).read_text())['items']), sort_keys=True))
