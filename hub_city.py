# -*- coding: utf-8 -*-
"""数字城市存档的规则：一份存档该长什么样、两台设备的存档怎么合。

这里只有纯函数，不碰文件、不碰请求：读写 city_game.json、鉴权和路由都在 app.py；玩法（价钱、心愿、开荒）在
static/city-rules.js 与 static/city-merge.js，服务端不重算——这是自己玩的城，没有要防的对手，只防存坏和存丢。

合并规则与页面的 CityRules.join 一致：计数、庆祝到第几项、拥有几件取大；填出来的地取并集；
摆放、心愿、没下完的棋各带一个 at（毫秒），取较新的一份。所以重发一次、或两台设备先后存，都不会少东西。
"""
import re

MAX_INT = 10 ** 14          # 毫秒时间戳放得下
MAX_KEYS = 120
MAX_SPOTS = 500
KEEP_DAYS = 14
CELLS = 36
PIECES = 17                 # 开荒的棋子编号 0–16

_KEY_RE = re.compile(r"^[a-z][a-z0-9]{0,15}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BLOCK_RE = re.compile(r"^[0-4]-[0-4]$")
_SPOT_RE = re.compile(r"^(?:\d|1\d|20)-(?:\d|1\d|20)$")


def _num(value, high=MAX_INT):
    return value if type(value) is int and 0 <= value <= high else 0


def _counts(raw):
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key, value in raw.items():
        if isinstance(key, str) and _KEY_RE.match(key) and _num(value) and len(out) < MAX_KEYS:
            out[key] = value
    return out


def _spot(raw):
    raw = raw if isinstance(raw, dict) else {}
    spots = raw.get("map") if isinstance(raw.get("map"), dict) else {}
    kept = [(k, v) for k, v in spots.items()
            if isinstance(k, str) and _SPOT_RE.match(k) and isinstance(v, str) and _KEY_RE.match(v)]
    return {"at": _num(raw.get("at")), "map": dict(kept[:MAX_SPOTS])}


def _wish(raw):
    raw = raw if isinstance(raw, dict) else {}
    slots = raw.get("slots") if isinstance(raw.get("slots"), list) else []
    kept = [s for s in slots if isinstance(s, list) and len(s) == 3 and all(type(v) is int and 0 <= v <= MAX_INT for v in s)]
    return {"at": _num(raw.get("at")), "slots": kept[:3]}


def _run(raw):
    """没下完的那盘开荒；不成形就当没有。"""
    if not isinstance(raw, dict):
        return None
    board = raw.get("b")
    if not (isinstance(board, list) and len(board) == CELLS and all(type(p) is int and 0 <= p < PIECES for p in board)):
        return None
    tools = raw.get("tools") if isinstance(raw.get("tools"), dict) else {}
    date = raw.get("date")
    out = {key: _num(raw.get(key)) for key in ("at", "seed", "score", "coins", "turn", "top", "over", "paid")}
    out.update(b=board, cur=_num(raw.get("cur"), PIECES - 1), hold=_num(raw.get("hold"), PIECES - 1),
               tools={key: _num(tools.get(key), 99) for key in ("undo", "crystal", "hammer")},
               kind="day" if raw.get("kind") == "day" else "free",
               date=date if isinstance(date, str) and _DATE_RE.match(date) else "")
    return out


def coerce(raw):
    """宽松规整：不抛错，不成形的丢掉。存档永远是这个样子，页面不用再逐项判空。"""
    raw = raw if isinstance(raw, dict) else {}
    days = raw.get("day") if isinstance(raw.get("day"), dict) else {}
    land = raw.get("land") if isinstance(raw.get("land"), list) else []
    kept = sorted(k for k in days if isinstance(k, str) and _DATE_RE.match(k))[-KEEP_DAYS:]
    return {
        "n": _counts(raw.get("n")), "seen": _counts(raw.get("seen")), "own": _counts(raw.get("own")),
        "land": list(dict.fromkeys(b for b in land if isinstance(b, str) and _BLOCK_RE.match(b))),
        "spot": _spot(raw.get("spot")), "tax": _num(raw.get("tax")),
        "day": {k: _counts(days[k]) for k in kept},
        "wish": _wish(raw.get("wish")), "run": _run(raw.get("run")),
    }


def _most(a, b):
    return {key: max(a.get(key, 0), b.get(key, 0)) for key in list(a) + [k for k in b if k not in a]}


def _newer(a, b):
    if a is None or b is None:
        return b if a is None else a
    return b if b["at"] > a["at"] else a


def join(a, b):
    """两份都已经 coerce 过。"""
    days = sorted(set(a["day"]) | set(b["day"]))[-KEEP_DAYS:]
    return {
        "n": _most(a["n"], b["n"]), "seen": _most(a["seen"], b["seen"]), "own": _most(a["own"], b["own"]),
        "land": list(dict.fromkeys(a["land"] + b["land"])),
        "spot": _newer(a["spot"], b["spot"]), "tax": max(a["tax"], b["tax"]),
        "day": {k: _most(a["day"].get(k, {}), b["day"].get(k, {})) for k in days},
        "wish": _newer(a["wish"], b["wish"]), "run": _newer(a["run"], b["run"]),
    }
