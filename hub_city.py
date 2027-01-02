"""What the player put up in HaloWebUI's 星港建设, out of its save, for the card 数字城市 on the home page.

Used twice: by the Hub right after it took the coins or the window was closed, and by tools/sync_city.py
on the Hermes host every few minutes (installed there side by side, so nothing of the Hub is imported).
"""
import re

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
