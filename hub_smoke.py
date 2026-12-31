# -*- coding: utf-8 -*-
"""戒烟星球的数据规则：哪些天没抽、哪天抽了几根、扛过几次烟瘾、想买什么、哪天开始。

这里只有纯函数，不碰文件、不碰请求：读写 deck.json、鉴权和路由都在 app.py。
数据都在 deck.json 的 smoke 里：
- days           没抽烟的日子（YYYY-MM-DD，按浏览器本地日历），星球靠它生长
- counts         抽了几根 {日期: 根数}；和 days 互斥——同一天要么没抽，要么抽了 N 根
- cravings       想抽烟的时刻 [{"at": "YYYY-MM-DDTHH:MM:SS", "ok": 扛过去了没有}]，at 当主键，重发不会多记
- goal / got     正在攒钱买的东西 {name, price} / 已经买到的 [{name, price, date}]
- start          约好哪天开始
- cigs_per_day / pack_price / cigs_per_pack  平时每天几根、一包多少钱、一包几根（默认 20）

连续天数、热力图、彩蛋都在页面里现算；这里另算一份统计给 Telegram / QQ 的回话和「买得起了没有」的校验用。
"""
import datetime
import json
import re
from pathlib import Path

# 十年出头的量；再多只留最近的。
MAX_SMOKE_DAYS = 3700
MAX_CRAVINGS = 2000
MAX_GOT = 100
COUNT_MAX = 200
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
    (3, "已过 72 小时：尼古丁基本排出，呼吸更轻松"),
    (1, "已过 24 小时：体内一氧化碳明显下降，血氧回升"),
)

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
CATALOG_PATH = Path(__file__).resolve().parent / "static" / "smoke-catalog.js"


def load_catalog(path=CATALOG_PATH):
    """页面和这里共用一份文案。读不出来时回空目录：打卡照常，只是回话里不提星球长了什么。"""
    try:
        text = Path(path).read_text(encoding="utf-8")
        body = text[text.index("globalThis.SMOKE_CATALOG = ") + len("globalThis.SMOKE_CATALOG = "):]
        return json.loads(body.strip().rstrip(";"))
    except (OSError, ValueError):
        return {"stages": [], "items": [], "stars": [], "eggs": []}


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
    counts, taken = {}, set(days)
    for key, value in (raw.get("counts") if isinstance(raw.get("counts"), dict) else {}).items():
        date = valid_date(key)
        if date and date not in taken and isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= COUNT_MAX:
            counts[date] = value
    if counts:
        out["counts"] = dict(sorted(counts.items())[-MAX_SMOKE_DAYS:])
    cravings = {}
    for item in raw.get("cravings") if isinstance(raw.get("cravings"), list) else []:
        at = valid_at(item.get("at")) if isinstance(item, dict) else ""
        if at and isinstance(item.get("ok"), bool):
            cravings[at] = item["ok"]
    if cravings:
        out["cravings"] = [{"at": at, "ok": ok} for at, ok in sorted(cravings.items())[-MAX_CRAVINGS:]]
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
    return out


def set_day(smoke, date, done):
    """没抽 / 撤回。没抽和「抽了几根」互斥：记上没抽，那天的根数就去掉。"""
    updated = dict(smoke)
    days, counts = set(updated.get("days") or []), dict(updated.get("counts") or {})
    if done:
        days.add(date)
        counts.pop(date, None)
    else:
        days.discard(date)
    updated.update(days=sorted(days), counts=counts)
    return coerce(updated)


def set_count(smoke, date, count):
    """抽了几根；0 = 清掉这一天的根数（不等于打卡，没抽要自己点）。"""
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= COUNT_MAX:
        raise ValueError("根数需为 0–{0} 的整数".format(COUNT_MAX))
    updated = dict(smoke)
    days, counts = set(updated.get("days") or []), dict(updated.get("counts") or {})
    if count:
        counts[date] = count
        days.discard(date)
    else:
        counts.pop(date, None)
    updated.update(days=sorted(days), counts=counts)
    return coerce(updated)


def set_craving(smoke, at, ok):
    """记一次想抽烟：ok 扛过去了 / 没扛住；None = 去掉这一次。"""
    if ok is not None and not isinstance(ok, bool):
        raise ValueError("ok 需为 true、false 或 null")
    updated = dict(smoke)
    items = [x for x in updated.get("cravings") or [] if x["at"] != at]
    if ok is not None:
        items.append({"at": at, "ok": ok})
    updated["cravings"] = items
    return coerce(updated)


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
    """少抽了几根：没抽的日子算满平时的量，抽了 N 根的日子算差额（抽超了不倒扣）。没填平时几根就算不出来。"""
    cpd = smoke.get("cigs_per_day")
    if not cpd:
        return None
    return len(smoke.get("days") or []) * cpd + sum(max(0, cpd - n) for n in (smoke.get("counts") or {}).values())


def saved_yuan(smoke):
    avoided, price = avoided_cigs(smoke), smoke.get("pack_price")
    if avoided is None or not price:
        return None
    return round(avoided * price / (smoke.get("cigs_per_pack") or 20), 1)


def goal_progress(smoke):
    """正在攒的那一样：还能动的钱 = 省下的总数减去已经买到的。没设目标或算不出省了多少时回 None。"""
    goal, saved = smoke.get("goal"), saved_yuan(smoke)
    if not goal or saved is None:
        return None
    ready = round(max(0.0, saved - sum(x["price"] for x in smoke.get("got") or [])), 1)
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


def compute_stats(smoke, today=None):
    """连续、最长、累计、下一里程碑、健康提示、少抽 / 省钱，外加星球这一份：长了什么、什么阶段、还有几天开始。"""
    today_str = today or today_bjt()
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
    return {
        "today": today_str,
        "done_today": done_today,
        "count_today": (smoke.get("counts") or {}).get(today_str, 0),
        "streak": streak,
        "best": best,
        "total": total,
        "next_milestone": next((m for m in SMOKE_MILESTONES if m > streak), 0),
        "last_milestone": max((m for m in SMOKE_MILESTONES if m <= streak), default=0),
        "health_tip": health_tip,
        "avoided_cigs": avoided_cigs(smoke),
        "saved_yuan": saved_yuan(smoke),
        "usual_cigs": smoke.get("cigs_per_day"),
        "start": start,
        # 已经在连着了就不倒数：提前开始也是开始。
        "days_to_start": wait if wait > 0 and not streak else 0,
        "stage": stage_of(total),
        "grown": grown(total),
        "goal": goal_progress(smoke),
        "cravings_won": sum(1 for x in cravings if x["ok"]),
        "cravings_lost": sum(1 for x in cravings if not x["ok"]),
    }
