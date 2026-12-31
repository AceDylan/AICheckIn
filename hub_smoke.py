# -*- coding: utf-8 -*-
"""戒烟星球的数据规则：哪些天没抽、上一根是什么时候、扛过几次烟瘾、想买什么、哪天开始。

这里只有纯函数，不碰文件、不碰请求：读写 deck.json、鉴权和路由都在 app.py。
数据都在 deck.json 的 smoke 里：
- days           没抽烟的日子（YYYY-MM-DD，按浏览器本地日历），星球靠它生长
- cravings       想抽烟的时刻 [{"at": "YYYY-MM-DDTHH:MM:SS", "ok": 扛过去了没有, "hit": 敲下几块陨石}]，at 当主键，重发不会多记
- last           上一根烟是什么时候；从它开始计时，前 72 小时按小时到站
- far / laps     已经结束的那些「没抽的时段」里，最长的一段多少分钟 / 一共到过几个 8 小时以上的站（正在走的这段现算）
- tasks          每天的三件小事做了哪几件 {日期: [key]}
- opened / wear  拆开了几个盒子 / 星球现在穿着什么 {位置: key}
- goal / got     正在攒钱买的东西 {name, price} / 已经买到的 [{name, price, date}]
- start          约好哪天开始；到了那天零点自动开始计时
- cigs_per_day / pack_price / cigs_per_pack  平时每天几根、一包多少钱、一包几根（默认 20）

经验、等级、成就、彩蛋没有存档，全由上面这些现算。页面（static/smoke-game.js、smoke-planet.js）点下去就要有反应，自己算一遍；
这里也算一遍，给 Telegram / QQ 的回话和「买得起了没有」「有没有盒子可拆」的校验用。两边算得一样由 tests/test_smoke_planet.py 守着。
"""
import datetime
import json
import math
import re
from pathlib import Path

# 十年出头的量；再多只留最近的。
MAX_SMOKE_DAYS = 3700
MAX_CRAVINGS = 2000
MAX_GOT = 100
GOAL_NAME_MAX = 20
GOAL_PRICE_MAX = 1000000

SMOKE_MILESTONES = (1, 3, 7, 14, 21, 30, 60, 90, 100, 180, 365, 500, 730, 1000)
SMOKE_HEALTH_TIPS = (
    (365, "已满 1 年：心血管相关风险显著降低"),
    (180, "已满半年：呼吸道感染风险下降"),
    (90, "已满 3 个月：肺功能明显好转"),
    (60, "已满 2 个月：气喘减少，睡眠和精力更稳"),
    (30, "已满 1 个月：咳嗽与胸闷减轻，肺纤毛加速修复"),
    (21, "已满 3 周：日常习惯松动，烟瘾波峰变短"),
    (14, "已满 2 周：血液循环与体力逐步改善"),
    (7, "已满 1 周：味觉和嗅觉灵敏度开始恢复"),
    (3, "已过 72 小时：支气管开始放松，呼吸更轻松"),
    (1, "已过 24 小时：体内一氧化碳明显下降，血氧回升"),
)

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_KEY_RE = re.compile(r"^[a-z]{2,16}$")
MAX_FAR = 60 * 24 * 366 * 20      # 二十年，防脏数据
LONG_STOP = 480                   # 从 8 小时这站起，每次重新走到都算数；更短的只算第一次，不然抽得勤反而攒得快
SLOTS = ("sea", "land", "air", "ring", "sky", "pal")
_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
CATALOG_PATH = Path(__file__).resolve().parent / "static" / "smoke-catalog.js"


def load_catalog(path=CATALOG_PATH):
    """页面和这里共用一份文案。读不出来时回空目录：打卡照常，只是回话里不提星球长了什么。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
        body = text[text.index("globalThis.SMOKE_CATALOG = ") + len("globalThis.SMOKE_CATALOG = "):]
        return json.loads(body.strip().rstrip(";"))
    except (OSError, ValueError):
        return {"stages": [], "stops": [], "items": [], "stars": [], "eggs": [], "series": [], "tasks": [], "gifts": [], "exp": {}}


CATALOG = load_catalog()


def valid_date(value):
    """'YYYY-MM-DD' 且真有这一天（1900–2200 年）才算数；否则回空串。"""
    m = _DATE_RE.match(str(value or "").strip())
    if not m or not 1900 <= int(m.group(1)) <= 2200:
        return ""
    try:
        datetime.date(*(int(x) for x in m.groups()))
    except ValueError:
        return ""
    return m.group(0)


def valid_at(value):
    text = str(value or "").strip()
    if not _AT_RE.match(text):
        return ""
    try:
        when = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return ""
    return text if 1900 <= when.year <= 2200 else ""


def today_bjt():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz).date().isoformat()


def now_bjt():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz).strftime("%Y-%m-%dT%H:%M:%S")


def latest_date():
    """最晚收到哪一天：全世界最早进入新一天的时区是 UTC+14。"""
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).date().isoformat()


def latest_now():
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).strftime("%Y-%m-%dT%H:%M:%S")


def clean_number(val, name, low, high, is_int=False):
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        raise ValueError("{0}无效".format(name))
    try:
        num = int(val) if is_int and not isinstance(val, float) else float(val)
    except (TypeError, ValueError):
        raise ValueError("{0}无效".format(name))
    if num != num or num in (float("inf"), float("-inf")):
        raise ValueError("{0}无效".format(name))
    if is_int:
        if num != int(num):
            raise ValueError("{0}需为整数".format(name))
        num = int(num)
    if num == 0:
        return None
    if not (low <= num <= high):
        raise ValueError("{0}需在 {1}–{2} 之间".format(name, low, high))
    return num if is_int else round(num, 2)


def clean_goal(raw):
    """严格校验：抛 ValueError；None / 空名字 = 不要目标了。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("目标格式不对")
    name = raw.get("name")
    if name is not None and not isinstance(name, str):
        raise ValueError("想买的东西需为文字")
    name = re.sub(r"[\x00-\x1f\x7f\s]+", " ", name or "").strip()
    if not name:
        return None
    if len(name) > GOAL_NAME_MAX:
        raise ValueError("想买的东西最多 {0} 个字".format(GOAL_NAME_MAX))
    price = clean_number(raw.get("price"), "价格", 1, GOAL_PRICE_MAX)
    if price is None:
        raise ValueError("给「{0}」填个价格".format(name))
    return {"name": name, "price": price}


def _loose_goal(raw):
    try:
        return clean_goal(raw)
    except ValueError:
        return None


def _loose_int(value, high):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= high else 0


def _coerce_run(raw):
    """计时这一份：last / far / laps，没有的不写出来。"""
    out = {"last": valid_at(raw.get("last")), "far": _loose_int(raw.get("far"), MAX_FAR), "laps": _loose_int(raw.get("laps"), 99999)}
    return {key: value for key, value in out.items() if value}


def coerce(raw):
    """读取 / 导入路径的宽松规整：不抛错，丢掉不成形的项。没设过的项不写出来。"""
    raw = raw if isinstance(raw, dict) else {}
    items = raw.get("days") if isinstance(raw.get("days"), list) else []
    days = sorted({d for d in (valid_date(x) for x in items if isinstance(x, str)) if d})[-MAX_SMOKE_DAYS:]
    out = {"days": days}
    for key, low, high, is_int in (("cigs_per_day", 1, 200, True), ("pack_price", 0.1, 1000, False), ("cigs_per_pack", 1, 100, True)):
        try:
            value = clean_number(raw.get(key), key, low, high, is_int=is_int)
        except ValueError:
            value = None
        if value is not None:
            out[key] = value
    if out.get("cigs_per_pack") == 20:
        out.pop("cigs_per_pack")   # 20 就是默认值，不用记
    cravings = {}
    for item in raw.get("cravings") if isinstance(raw.get("cravings"), list) else []:
        at = valid_at(item.get("at")) if isinstance(item, dict) else ""
        if at and isinstance(item.get("ok"), bool):
            hit = _loose_int(item.get("hit"), 9999)
            cravings[at] = dict({"at": at, "ok": item["ok"]}, **({"hit": hit} if hit else {}))
    if cravings:
        out["cravings"] = [item for _, item in sorted(cravings.items())[-MAX_CRAVINGS:]]
    goal = _loose_goal(raw.get("goal"))
    if goal:
        out["goal"] = goal
    got = []
    for item in raw.get("got") if isinstance(raw.get("got"), list) else []:
        thing = _loose_goal(item) if isinstance(item, dict) else None
        if thing:
            got.append(dict(thing, date=valid_date(item.get("date"))))
    if got:
        out["got"] = got[-MAX_GOT:]
    start = valid_date(raw.get("start"))
    if start:
        out["start"] = start
    out.update(_coerce_run(raw))
    tasks = {}
    for key, value in (raw.get("tasks") if isinstance(raw.get("tasks"), dict) else {}).items():
        date = valid_date(key)
        picked = sorted({k for k in value if isinstance(k, str) and _KEY_RE.match(k)})[:3] if isinstance(value, list) else []
        if date and picked:
            tasks[date] = picked
    if tasks:
        out["tasks"] = dict(sorted(tasks.items())[-MAX_SMOKE_DAYS:])
    opened = _loose_int(raw.get("opened"), 999)
    if opened:
        out["opened"] = opened
    wear = raw.get("wear") if isinstance(raw.get("wear"), dict) else {}
    wear = {slot: wear[slot] for slot in SLOTS if isinstance(wear.get(slot), str) and _KEY_RE.match(wear[slot])}
    if wear:
        out["wear"] = wear
    return out


def _time(at):
    return datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%S")


def minutes_between(start, end):
    return max(0, int((_time(end) - _time(start)).total_seconds() // 60)) if start and end else 0


def _next_midnight(date):
    return (datetime.date.fromisoformat(date) + datetime.timedelta(days=1)).isoformat() + "T00:00:00"


def _runs(days):
    """把日期分成一段段连着的：[(第一天, 几天)]。"""
    out, prev = [], None
    for day in sorted(datetime.date.fromisoformat(d) for d in days):
        if prev is not None and (day - prev).days == 1:
            out[-1][1] += 1
        else:
            out.append([day, 1])
        prev = day
    return out


def run_since(smoke, now):
    """现在这段「没抽」从什么时候算起；说不准时回空串。

    报过「上一根」就从那一刻算；没报过就从这一轮连续打卡的第一天零点算；还没打卡、约好的开始日到了，就从那天零点算（隔天还没打卡就停）。"""
    today, last = now[:10], smoke.get("last") or ""
    if last and last <= now:
        return last
    age = lambda day: (datetime.date.fromisoformat(today) - day).days
    runs = _runs(d for d in smoke.get("days") or [] if d <= today)
    if runs and age(runs[-1][0]) - runs[-1][1] < 1:
        return runs[-1][0].isoformat() + "T00:00:00"
    start = smoke.get("start") or ""
    return start + "T00:00:00" if start and 0 <= age(datetime.date.fromisoformat(start)) <= 1 else ""


def _stops_until(minutes, low=0, catalog=None):
    return sum(1 for x in (catalog or CATALOG).get("stops") or [] if low <= x["min"] <= minutes)


def _finish_run(smoke, now, end):
    """这一段没抽的时间到 end 为止：记下最长的一段和到过的站。"""
    since = run_since(smoke, now)
    minutes = minutes_between(since, end)
    if minutes:
        smoke["far"] = max(smoke.get("far") or 0, minutes)
        smoke["laps"] = (smoke.get("laps") or 0) + _stops_until(minutes, LONG_STOP)


def set_last(smoke, at, now):
    """报「上一根」是什么时候；None = 不计时了。比现在这段开始得晚 = 中间又抽了：把那一段收好，当天的打卡也不算了；更早 = 改正。"""
    updated = dict(smoke)
    since = run_since(updated, now)
    if since and (at is None or at > since):
        _finish_run(updated, now, at or now)
        if at:
            updated["days"] = [d for d in updated.get("days") or [] if d != at[:10]]
    updated["last"] = at
    return coerce(updated)


def set_day(smoke, date, done):
    """没抽 / 撤回。"""
    days = set(smoke.get("days") or [])
    (days.add if done else days.discard)(date)
    return coerce(dict(smoke, days=sorted(days)))


def set_craving(smoke, at, ok, hit=None):
    """记一次想抽烟：ok 扛过去了 / 没扛住；None = 去掉这一次。hit = 这一次敲下了几块陨石。

    没扛住就是抽了：从那一刻重新计时，当天不算没抽（还没到约好的开始日时只留个坑）。"""
    if ok is not None and not isinstance(ok, bool):
        raise ValueError("ok 需为 true、false 或 null")
    if hit is not None and (isinstance(hit, bool) or not isinstance(hit, int) or not 0 <= hit <= 9999):
        raise ValueError("hit 需为 0–9999 的整数")
    updated = dict(smoke)
    items = [x for x in updated.get("cravings") or [] if x["at"] != at]
    if ok is not None:
        items.append({"at": at, "ok": ok, "hit": hit or 0})
    updated["cravings"] = items
    if ok is False and at > (updated.get("last") or "") and at[:10] >= (updated.get("start") or ""):
        updated = set_last(updated, at, at)
        updated["days"] = [d for d in updated["days"] if d != at[:10]]
    return coerce(updated)


def day_tasks(date, catalog=None):
    """这一天的三件小事：按日期从表里顺着取，十二天一轮。"""
    pool = (catalog or CATALOG).get("tasks") or []
    n = datetime.date.fromisoformat(date).toordinal() - 719163      # 1970-01-01 是第 0 天，和页面的 dayNum() 一样
    return [pool[(n * 3 + i) % len(pool)] for i in range(3)] if pool else []


def set_task(smoke, date, key, done):
    if not isinstance(done, bool):
        raise ValueError("done 需为 true 或 false")
    if key not in [x["key"] for x in day_tasks(date)]:
        raise ValueError("这件事不在那天的三件里")
    updated, tasks = dict(smoke), dict(smoke.get("tasks") or {})
    tasks[date] = sorted((set(tasks.get(date) or []) | {key}) if done else (set(tasks.get(date) or []) - {key}))
    updated["tasks"] = tasks
    return coerce(updated)


def open_box(smoke, n, now):
    """拆第 n 个盒子。已经拆过的再拆一次等于没做；每升一级才有一个。"""
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("n 需为正整数")
    opened = smoke.get("opened") or 0
    if n <= opened:
        return smoke
    if n != opened + 1 or game(smoke, now)["boxes"] < 1:
        raise ValueError("还没有盒子可拆，升一级就有")
    return coerce(dict(smoke, opened=n))


def set_wear(smoke, slot, key):
    """给星球换装扮；key 为 None = 换回原来的样子。只能穿拆出来的。"""
    if slot not in SLOTS:
        raise ValueError("没有这个位置")
    wear = dict(smoke.get("wear") or {})
    wear.pop(slot, None)
    if key is not None:
        if not any(x["key"] == key and x["slot"] == slot for x in (CATALOG.get("gifts") or [])[:smoke.get("opened") or 0]):
            raise ValueError("这件还没拆出来")
        wear[slot] = key
    return coerce(dict(smoke, wear=wear))


def apply_config(smoke, payload):
    """只改带来的那几项；null / 0 / 空名字 = 清掉。"""
    updated = dict(smoke)
    for key, name, low, high, is_int in (("cigs_per_day", "每日支数", 1, 200, True), ("pack_price", "每包价格", 0.1, 1000, False),
                                         ("cigs_per_pack", "每包支数", 1, 100, True)):
        if key in payload:
            updated[key] = clean_number(payload.get(key), name, low, high, is_int=is_int)
    if "goal" in payload:
        updated["goal"] = clean_goal(payload.get("goal"))
    if "start" in payload:
        raw = payload.get("start")
        start = valid_date(raw) if isinstance(raw, str) else ""
        if raw and not start:
            raise ValueError("开始的日子无效（格式 YYYY-MM-DD）")
        updated["start"] = start
    return coerce(updated)


CONFIG_KEYS = ("cigs_per_day", "pack_price", "cigs_per_pack", "goal", "start")


def avoided_cigs(smoke):
    """少抽了几根：没抽的日子 × 平时每天几根。没填平时几根就算不出来。"""
    cpd = smoke.get("cigs_per_day")
    return len(smoke.get("days") or []) * cpd if cpd else None


def _round1(num):
    """四舍五入到一位小数，和页面的 Math.round 一样（内置 round 逢五取偶，会和页面差一毛）。"""
    return math.floor(num * 10 + .5) / 10


def saved_yuan(smoke):
    avoided, price = avoided_cigs(smoke), smoke.get("pack_price")
    if avoided is None or not price:
        return None
    return _round1(avoided * (price / (smoke.get("cigs_per_pack") or 20)))


def goal_progress(smoke):
    """正在攒的那一样：还能动的钱 = 省下的总数减去已经买到的。没设目标或算不出省了多少时回 None。"""
    goal, saved = smoke.get("goal"), saved_yuan(smoke)
    if not goal or saved is None:
        return None
    ready = _round1(max(0.0, saved - sum(x["price"] for x in smoke.get("got") or [])))
    per_day = smoke["cigs_per_day"] * smoke["pack_price"] / (smoke.get("cigs_per_pack") or 20)
    lack = max(0.0, goal["price"] - ready)
    return dict(goal, saved=ready, reached=lack <= 0, days_left=int(-(-lack // per_day)) if per_day else None)


def claim_goal(smoke, name, date):
    """把买到的东西从「正在攒」挪到「已经买到」。name 要和现在的目标对得上：重复点、换过目标都不会错扣。"""
    progress = goal_progress(smoke)
    if not progress or progress["name"] != name:
        raise ValueError("目标已经变了，请刷新")
    if not progress["reached"]:
        raise ValueError("还差 ¥{0:g}，再攒攒".format(round(progress["price"] - progress["saved"], 1)))
    updated = dict(smoke)
    updated["got"] = list(updated.get("got") or []) + [{"name": progress["name"], "price": progress["price"], "date": date}]
    updated.pop("goal", None)
    return coerce(updated)


def grown(total, catalog=None):
    """第 total 个无烟日长出来的东西；目录里的都长完以后，每天点亮一颗星星。"""
    catalog = CATALOG if catalog is None else catalog
    items, stars = catalog.get("items") or [], catalog.get("stars") or []
    if total < 1 or not items:
        return None
    if total <= len(items):
        item = items[total - 1]
        return {"name": item["name"], "did": item["did"], "say": item["say"]}
    extra = total - len(items)
    return {"name": "星星", "did": "点亮第 {0} 颗星星".format(extra), "say": stars[(extra - 1) % len(stars)] if stars else ""}


def stage_of(total, catalog=None):
    catalog = CATALOG if catalog is None else catalog
    reached = [s for s in catalog.get("stages") or [] if s["days"] <= total]
    return dict(reached[-1]) if reached else None


def eggs_of(smoke):
    """发现了哪几个彩蛋（规则和页面的 eggsOf() 一样）。"""
    has, days = set(), {datetime.date.fromisoformat(d) for d in smoke.get("days") or []}
    one = datetime.timedelta(days=1)
    for day in days:
        if day.weekday() == 0:
            has.add("sunrise")
        if day.weekday() == 6 and day - one in days:
            has.add("camp")
        if (day.month, day.day) == (1, 1) and day - one in days:
            has.add("firework")
    if any(length >= 7 for _, length in _runs(smoke.get("days") or [])[1:]):
        has.add("stump")
    if sum(1 for x in smoke.get("cravings") or [] if x["ok"]) >= 10:
        has.add("shield")
    if (saved_yuan(smoke) or 0) >= 1000:
        has.add("piggy")
    if (avoided_cigs(smoke) or 0) >= 1000:
        has.add("stele")
    return has


def metrics(smoke, now):
    """每个成就系列现在的数。"""
    since = run_since(smoke, now)
    minutes = minutes_between(since, now)
    runs = _runs(smoke.get("days") or [])
    whole = max((length for _, length in _runs(d for d in smoke.get("days") or [] if d < now[:10])), default=0)      # 过完的整天
    far = max(smoke.get("far") or 0, minutes, whole * 1440)
    won = {}
    for item in smoke.get("cravings") or []:
        if item["ok"]:
            won[item["at"][:10]] = won.get(item["at"][:10], 0) + 1
    tasks = smoke.get("tasks") or {}
    return {
        "far": far,
        "streak": max((length for _, length in runs), default=0),
        "total": len(smoke.get("days") or []),
        "won": sum(won.values()),
        "wonday": max(won.values(), default=0),
        "hits": max((x.get("hit") or 0 for x in smoke.get("cravings") or []), default=0),
        "stops": max((smoke.get("laps") or 0) + _stops_until(minutes, LONG_STOP), _stops_until(far, LONG_STOP)),
        "avoided": avoided_cigs(smoke) or 0,
        "saved": saved_yuan(smoke) or 0,
        "tasks": sum(len(x) for x in tasks.values()),
        "full": sum(1 for x in tasks.values() if len(x) >= 3),
        "back": max(0, len(runs) - 1),
        "got": len(smoke.get("got") or []),
        "opened": smoke.get("opened") or 0,
        "eggs": len(eggs_of(smoke)),
    }


def level_of(exp, rule):
    """(等级, 这一级已经攒了多少, 这一级一共要多少)。"""
    level, need = 1, rule[0]
    while exp >= need:
        exp -= need
        level, need = level + 1, need + rule[1]
    return level, exp, need


def medal_text(series, need):
    return series["text"].replace("{t}", "{0} 小时".format(need // 60)).replace("{n}", format(need, ","))


def game(smoke, now, catalog=None):
    """经验、等级、盒子、成就，和离得最近的下一枚成就。"""
    catalog = CATALOG if catalog is None else catalog
    rule = catalog.get("exp") or {}
    values = metrics(smoke, now)
    if not rule:
        return {"exp": 0, "level": 1, "level_have": 0, "level_need": 0, "boxes": 0, "medals": [], "near": None}
    exp = (rule["stop"] * _stops_until(values["far"], 0, catalog) + rule["lap"] * values["stops"] + rule["day"] * values["total"]
           + rule["task"] * values["tasks"] + rule["full"] * values["full"] + rule["egg"] * values["eggs"] + rule["wish"] * values["got"])
    by_day = {}
    for item in smoke.get("cravings") or []:      # 扛过去的才有；一天里只算前几次，免得有人一直点
        date = item["at"][:10]
        by_day[date] = by_day.get(date, 0) + item["ok"]
        if item["ok"] and by_day[date] <= rule["cravingsPerDay"]:
            exp += rule["won"]
    medals, near = [], None
    for series in catalog.get("series") or []:
        value = values[series["key"]]
        for i, (need, name) in enumerate(series["tiers"]):
            if value >= need:
                medals.append(name)
                exp += rule["medal"] + rule["medalStep"] * i
            else:
                if value and (near is None or value / need > near["ratio"]):
                    near = {"name": name, "text": medal_text(series, need), "ratio": value / need}
                break
    level, have, need = level_of(exp, rule["level"])
    return {"exp": exp, "level": level, "level_have": have, "level_need": need,
            "boxes": max(0, min(level - 1, len(catalog.get("gifts") or [])) - values["opened"]), "medals": medals, "near": near}


def _progress(smoke, now):
    """给聊天那边看的：离上一根多久、到了哪站、几级、今天三件小事。"""
    since, stops = run_since(smoke, now), CATALOG.get("stops") or []
    minutes = minutes_between(since, now)
    reached, ahead = [x for x in stops if since and x["min"] <= minutes], [x for x in stops if since and x["min"] > minutes]
    done, play = set((smoke.get("tasks") or {}).get(now[:10]) or []), game(smoke, now)
    return {
        "since": since,
        "elapsed_min": minutes,
        "stop": dict(reached[-1]) if reached else None,
        "next_stop": dict(ahead[0], wait=ahead[0]["min"] - minutes) if ahead else None,
        "exp": play["exp"], "level": play["level"], "exp_left": play["level_need"] - play["level_have"], "boxes": play["boxes"],
        "medals": len(play["medals"]), "medals_total": sum(len(x["tiers"]) for x in CATALOG.get("series") or []),
        "near": play["near"] and {"name": play["near"]["name"], "text": play["near"]["text"]},
        "tasks_today": [dict(x, done=x["key"] in done) for x in day_tasks(now[:10])],
    }


def compute_stats(smoke, today=None, now=None):
    """连续、最长、累计、下一里程碑、健康提示、少抽 / 省钱，外加星球这一份：长了什么、什么阶段、还有几天开始、几级、到了哪站。"""
    now = now or (now_bjt() if today in (None, today_bjt()) else today + "T12:00:00")
    today_str = now[:10]
    today_d = datetime.date.fromisoformat(today_str)
    day_objs = sorted({datetime.date.fromisoformat(d) for d in smoke.get("days") or []})
    day_set = set(day_objs)
    done_today = today_d in day_set
    cursor = today_d if done_today else (today_d - datetime.timedelta(days=1))
    streak = 0
    while cursor in day_set:
        streak += 1
        cursor -= datetime.timedelta(days=1)
    best = run = 0
    prev = None
    for d in day_objs:
        run = run + 1 if (prev is not None and (d - prev).days == 1) else 1
        best = max(best, run)
        prev = d
    health_tip = next((tip for need, tip in SMOKE_HEALTH_TIPS if streak >= need), "打卡第 1 天，24 小时内一氧化碳水平开始回落")
    total = len(day_objs)
    start = smoke.get("start") or ""
    wait = (datetime.date.fromisoformat(start) - today_d).days if start else 0
    cravings = smoke.get("cravings") or []
    return dict(_progress(smoke, now), **{
        "today": today_str,
        "done_today": done_today,
        "streak": streak,
        "best": best,
        "total": total,
        "next_milestone": next((m for m in SMOKE_MILESTONES if m > streak), 0),
        "last_milestone": max((m for m in SMOKE_MILESTONES if m <= streak), default=0),
        "health_tip": health_tip,
        "avoided_cigs": avoided_cigs(smoke),
        "saved_yuan": saved_yuan(smoke),
        "start": start,
        # 已经在连着了就不倒数：提前开始也是开始。
        "days_to_start": wait if wait > 0 and not streak and not run_since(smoke, now) else 0,
        "stage": stage_of(total),
        "grown": grown(total),
        "goal": goal_progress(smoke),
        "cravings_won": sum(1 for x in cravings if x["ok"]),
        "cravings_lost": sum(1 for x in cravings if not x["ok"]),
    })
