#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
gyqd 签到逻辑的 Web 封装。

设计原则：
- 复用 gyqd.py 的 run_all / run_one / 格式化函数，不重写签到逻辑（DRY）。
- 配置持久化到挂载的 config.json，支持页面增删改查。
- 签到动作开放（一键直签）；配置写入 / 查看真实 token / 定时设置受可选管理密码保护。
- 内置每日定时自动签到 + 运行历史，做到无人值守。
"""

import base64
import binascii
import datetime
import gzip
import hashlib
import hmac
import html
import ipaddress
import json
import math
import os
import random
import re
import secrets
import stat
import string
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import weakref
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from urllib.parse import quote, urlencode, urljoin, urlparse
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request

# 镜像内 gyqd.py 与 app.py 同级；本地开发时回退到仓库根目录。
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))

import gyqd  # noqa: E402
import hub_city  # noqa: E402
import hub_library  # noqa: E402
import hub_smoke  # noqa: E402

app = Flask(__name__)

# 配置文件路径：默认指向容器内可写数据目录的挂载点。
CONFIG_FILE = os.environ.get("GYQD_CONFIG_FILE", "/app/data/config.json")
# 数据目录（历史记录与配置同目录），需对容器运行用户可写。
DATA_DIR = Path(CONFIG_FILE).resolve().parent
HISTORY_FILE = str(DATA_DIR / "history.json")
# 历史记录保留条数上限。
HISTORY_CAP = 50
# 配置文件按天留档的保留天数（0 = 只保留 .bak，不留每日快照）。
CONFIG_BACKUP_DAYS = max(0, int(os.environ.get("GYQD_BACKUP_DAYS", "7")))
# 每日备份文件名里的日期段，用于识别与清理归档（避免误删同目录下其它 .bak）。
_STAMP_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 指标快照文件：持久化每组配置上一次获取到的签到奖励/钱包余额/已用额度/请求数。
# 以 base_url|user_id 为键，独立于 configs 数组索引，避免增删改导入打乱对齐。
METRICS_FILE = str(DATA_DIR / "metrics.json")
# 每个签到账户每天留一个余额点（metrics.json 里的 daily），用来画走势、估「还能用多少天」。
METRIC_DAILY_KEEP = 90
# 页面上「运行全部签到」走后台任务：不同站点最多同时签几个（同一站点的多个账户仍然依次签，
# 免得同一台服务器同时收到一串请求）。环境变量 GYQD_CHECKIN_WORKERS 可调，限制在 1–8。
try:
    CHECKIN_WORKERS = max(1, min(8, int(os.environ.get("GYQD_CHECKIN_WORKERS", "3"))))
except ValueError:
    CHECKIN_WORKERS = 3

# 管理密码：保护配置写入 / 查看真实 token / 定时设置。留空表示完全开放（公网部署强烈建议设置）。
ADMIN_PASSWORD = os.environ.get("GYQD_ADMIN_PASSWORD", "").strip()
# 是否启用后台定时调度线程。
SCHEDULER_ENABLED = os.environ.get("GYQD_SCHEDULER", "1") == "1"

# 私密模式：连「只读浏览」也要先解锁——收藏、看板、AI 聊天入口统统登录后才出现，接口同样不给数据。
# 设了管理密码就默认如此。确实想把首页当公开导航页给路人看的，显式设 HUB_PUBLIC_LIBRARY=1。
#
# 旧开关 GYQD_PRIVATE 已停用：它的默认值是 0，而部署里的 .env 多半原样留着这一行，
# 继续认它就等于「默认公开」。现在 GYQD_PRIVATE=0 不再有任何作用；=1 仍然强制私密（压过 HUB_PUBLIC_LIBRARY）。
def _private_mode_from_env(private_flag, public_flag):
    """GYQD_PRIVATE / HUB_PUBLIC_LIBRARY 两个开关 → 是否私密。GYQD_PRIVATE=1 一票否决，其余看 HUB_PUBLIC_LIBRARY。"""
    return str(private_flag or "").strip() == "1" or str(public_flag or "").strip() != "1"


PRIVATE_MODE = _private_mode_from_env(os.environ.get("GYQD_PRIVATE", "0"), os.environ.get("HUB_PUBLIC_LIBRARY", "0"))

# 定时签到的当日补签：失败的账号隔一段时间再试几次。设 0 关闭。
SCHEDULE_RETRY_LIMIT = max(0, int(os.environ.get("GYQD_RETRY_LIMIT", "3")))
SCHEDULE_RETRY_DELAY_MIN = max(1, int(os.environ.get("GYQD_RETRY_DELAY_MINUTES", "30")))

# 请求体上限：没有上限时，一个几百 MB 的 JSON 就能把单 worker 的内存吃光。
# 导入整份配置是这里最大的合法载荷，4 MB 绰绰有余。
MAX_REQUEST_BYTES = max(64 * 1024, int(os.environ.get("GYQD_MAX_REQUEST_BYTES", str(4 * 1024 * 1024))))
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES

# 建议的最短管理密码长度：低于此值在启动时告警（不阻止启动，内网/本地部署仍可自便）。
MIN_ADMIN_PASSWORD_LEN = 12

if not ADMIN_PASSWORD:
    sys.stderr.write(
        "[gyqd-web] 警告：未设置 GYQD_ADMIN_PASSWORD。"
        "任何访问者都能编辑配置、查看真实 token、执行签到并读取运行历史。"
        "公网部署请立即设置（见 SECURITY.md）\n"
    )
    # 私密模式靠管理密码兜底，没有密码就无从校验，只能当作未开启（上面那条警告已经说了「全开放」）。
elif len(ADMIN_PASSWORD) < MIN_ADMIN_PASSWORD_LEN:
    sys.stderr.write(
        "[gyqd-web] 警告：GYQD_ADMIN_PASSWORD 短于 {0} 位，公网上容易被爆破。"
        "建议改用 python3 -c \"import secrets; print(secrets.token_urlsafe(24))\" 生成的随机口令\n"
        .format(MIN_ADMIN_PASSWORD_LEN)
    )

# 并发保护：配置写、历史写、签到执行各一把锁。
# 同一服务进程内，共用这把锁覆盖 config.json 的整个读—改—写，而不只锁最后的 rename。
# write_store 也会获取它：让直接替换、恢复与各类增量更新参加同一个事务顺序。
_store_lock = threading.RLock()
_history_lock = threading.Lock()
_run_lock = threading.Lock()
_metrics_lock = threading.Lock()
# 定时刷新用独立的锁：它和签到互不相干，没必要互相等待。
_refresh_lock = threading.Lock()
_sched_thread = None
# 后台签到任务（页面上的「运行全部签到」）：同一时刻只有一个，状态放在内存里供页面轮询。
_job_lock = threading.Lock()
_checkin_job = None

# =========================
# 配置存取（持久化层）
# =========================

# 站点看板自动刷新：可选的间隔（分钟）。给固定档位而不是任意数字，
# 避免有人填个 1 分钟把被监控的站点打爆。
REFRESH_INTERVALS = (15, 30, 60, 120, 360, 720, 1440)
DEFAULT_REFRESH_INTERVAL = 60


def normalize_refresh(raw):
    """归一化 refresh 配置：{enabled, interval_minutes, last_run_time, last_run_ts}。"""
    cfg = dict(raw or {}) if isinstance(raw, dict) else {}
    try:
        interval = int(cfg.get("interval_minutes") or DEFAULT_REFRESH_INTERVAL)
    except (TypeError, ValueError):
        interval = DEFAULT_REFRESH_INTERVAL
    if interval not in REFRESH_INTERVALS:
        interval = DEFAULT_REFRESH_INTERVAL
    try:
        last_ts = float(cfg.get("last_run_ts") or 0)
    except (TypeError, ValueError):
        last_ts = 0.0
    return {
        "enabled": bool(cfg.get("enabled")),
        "interval_minutes": interval,
        "last_run_time": str(cfg.get("last_run_time") or ""),
        "last_run_ts": last_ts,
    }


def read_store():
    """读取完整配置存储，归一化为 {configs, proxy_url, schedule, refresh}。

    config.json 兼容两种历史格式：数组 或 {proxy_url, configs}。
    文件缺失时回退到 gyqd.CONFIGS（仅占位，token 为假）。
    """
    path = Path(CONFIG_FILE)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise RuntimeError("读取配置文件失败：{0}".format(exc))
        if isinstance(raw, list):
            store = {"configs": list(raw), "proxy_url": "", "schedule": {}, "refresh": {},
                     "bookmarks": [], "link_groups": None}
        elif isinstance(raw, dict):
            store = {
                "configs": list(raw.get("configs") or []),
                "proxy_url": str(raw.get("proxy_url") or "").strip(),
                "schedule": dict(raw.get("schedule") or {}),
                "refresh": dict(raw.get("refresh") or {}),
                "bookmarks": list(raw.get("bookmarks") or []),
                # None 表示旧数据尚无此键（读取时合成默认分组）；[] 表示用户已清空。
                "link_groups": raw.get("link_groups"),
            }
        else:
            raise RuntimeError("config.json 格式应为数组或对象")
    else:
        store = {"configs": list(gyqd.CONFIGS), "proxy_url": "", "schedule": {}, "refresh": {},
                 "bookmarks": [], "link_groups": None}
    store.setdefault("configs", [])
    store.setdefault("proxy_url", "")
    store.setdefault("schedule", {})
    store["refresh"] = normalize_refresh(store.get("refresh"))
    store.setdefault("bookmarks", [])  # 仅收藏不签到的站点：[{name, url, fields}]
    # 统一为多字段结构：旧数据的单一 balance_config 合成为「余额」金额字段，并维持旧键镜像。
    store["bookmarks"] = [normalize_bookmark(b) for b in store["bookmarks"] if isinstance(b, dict)]
    # 收藏库子页面（自建服务 / 常用网站 / AI 服务 …）：键缺失时合成默认分组，写入时才落盘。
    store["link_groups"] = normalize_link_groups(store.get("link_groups"))
    return store


def _write_text_atomic(path, text):
    """只通过同目录临时文件替换目标；写入、刷盘或替换失败时，原文件不能动。

    直接 bind mount 单个文件不支持原子替换；请挂载它所在的可写目录。
    """
    # 新建时用 0600（里面是凭据）；文件已存在则沿用它的权限，不擅自改变部署现状。
    try:
        mode = stat.S_IMODE(os.stat(str(path)).st_mode)
    except OSError:
        mode = 0o600
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)  # fdopen 失败时 fd 不会被接管，必须自己关掉
            raise
        with handle as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, str(path))
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    # 目录项也刷一次，确保 rename 本身落盘（掉电后新文件名才真的存在）。
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _daily_backup_name(path, day):
    return path.with_name("{0}.{1}.bak".format(path.name, day))


def _rotate_daily_backup(path, previous_text):
    """每天第一次写入时，把「今天改动之前」的内容另存一份，最多保留 N 天。

    `.bak` 只保留上一次写入前的内容：误删一个分组之后又随手改了两下，
    好数据就被冲掉了，而这类问题往往隔天才发现。按天的回溯点才救得回来。
    """
    if CONFIG_BACKUP_DAYS <= 0:
        return
    today = _daily_backup_name(path, _today_str())
    if today.exists():
        return  # 今天已经留过快照，后续写入不再覆盖它
    _write_text_atomic(today, previous_text)
    # 只保留最近 N 份，其余删掉；文件名里带日期，按名字排序即按时间排序。
    prefix, suffix = path.name + ".", ".bak"
    snapshots = sorted(
        p for p in path.parent.glob(path.name + ".*.bak")
        if _STAMP_DAY_RE.match(p.name[len(prefix):-len(suffix)] or "")
    )
    for stale in snapshots[:-CONFIG_BACKUP_DAYS]:
        try:
            stale.unlink()
        except OSError:
            pass


def _backup_before_write(path):
    """改写一个数据文件之前：留一份「上一次写入前」（.bak），并按天留快照（与 config.json 相同的 N 天）。

    待办、首页组件（戒烟打卡）、放假安排以前只有 .bak——每点一下就被冲掉一次，
    误删之后再随手点两下就没了。失败只是少一份备份，不挡正常保存。
    """
    if not path.is_file():
        return
    try:
        previous = path.read_text(encoding="utf-8")
        _write_text_atomic(path.with_name(path.name + ".bak"), previous)
        _rotate_daily_backup(path, previous)
    except OSError:
        pass


def write_store(store):
    """持久化配置：写前自检 JSON、留备份，再原子替换目标文件。"""
    text = json.dumps(store, ensure_ascii=False, indent=2)
    json.loads(text)  # 写前自检，确保可往返。
    path = Path(CONFIG_FILE)
    with _store_lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file():
                try:
                    previous = path.read_text(encoding="utf-8")
                    _write_text_atomic(path.with_name(path.name + ".bak"), previous)
                    _rotate_daily_backup(path, previous)
                except OSError:
                    pass  # 备份失败不该挡住正常保存
            _write_text_atomic(path, text)
        except OSError as exc:
            raise RuntimeError(
                "配置写入失败（请挂载可写的数据目录，而非单个配置文件；检查可用空间和写权限）：{0}".format(exc)
            )


# =========================
# 配置恢复
# =========================
#
# config.json 读不出来时（磁盘故障、手工编辑写坏了）整个服务就是一堆 500，
# 而能救命的备份就躺在同一个目录里。这里把「有哪些备份、恢复哪一个」做成接口，
# 免得非得 SSH 上去手动 cp。

_BACKUP_LATEST_ID = "bak"
# 批量迁移数据之前另存的那一份（config.json.pre-import.bak）：`.bak` 会被后续任何一次写入冲掉，
# 而「迁进来一百条、过两天想整体撤回」需要一个不会被日常改动覆盖的回溯点。
# 本站自己不再生成这个文件——「从 WeTab 导入」是一次性迁移，做完后入口与接口都已移除；
# 这里只负责让那次迁移留下的回溯点还能在界面上恢复。文件不在就不会出现在列表里。
_BACKUP_PRE_IMPORT_ID = "pre-import"


def _pre_import_backup_path(path):
    return path.with_name(path.name + ".pre-import.bak")


def _backup_path(backup_id):
    """备份 id → 文件路径。

    id 只接受 "bak"、"pre-import" 或 YYYY-MM-DD —— **绝不能**把用户给的字符串拼进路径，
    否则就是一个任意文件读取（以及用任意文件覆盖 config.json）的洞。
    """
    path = Path(CONFIG_FILE)
    if backup_id == _BACKUP_LATEST_ID:
        return path.with_name(path.name + ".bak")
    if backup_id == _BACKUP_PRE_IMPORT_ID:
        return _pre_import_backup_path(path)
    if _STAMP_DAY_RE.match(str(backup_id or "")):
        return _daily_backup_name(path, backup_id)
    return None


def _describe_backup(path):
    """读一眼备份，回报它是否可用以及里面大概有什么。不含任何凭据。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        return False, "无法解析：{0}".format(exc)
    if isinstance(raw, list):
        return True, "签到 {0} 组（旧版数组格式）".format(len(raw))
    if not isinstance(raw, dict):
        return False, "格式不是数组或对象"
    groups = raw.get("link_groups") or []
    links = sum(len(g.get("links") or []) for g in groups if isinstance(g, dict))
    return True, "签到 {0} 组 · 看板 {1} 个 · 分组 {2} 个 · 网址 {3} 条".format(
        len(raw.get("configs") or []), len(raw.get("bookmarks") or []), len(groups), links)


def list_config_backups():
    """列出可用备份，最新的在前。"""
    path = Path(CONFIG_FILE)
    found = []
    candidates = [(_BACKUP_LATEST_ID, path.with_name(path.name + ".bak"), "上一次写入前"),
                  (_BACKUP_PRE_IMPORT_ID, _pre_import_backup_path(path), "最近一次批量导入前")]
    try:
        prefix, suffix = path.name + ".", ".bak"
        for snap in sorted(path.parent.glob(path.name + ".*.bak"), reverse=True):
            day = snap.name[len(prefix):-len(suffix)]
            if _STAMP_DAY_RE.match(day or ""):
                candidates.append((day, snap, "{0} 当天首次改动前".format(day)))
    except OSError:
        pass
    for backup_id, snap, label in candidates:
        try:
            stat_result = snap.stat()
        except OSError:
            continue
        valid, summary = _describe_backup(snap)
        found.append({
            "id": backup_id, "label": label, "valid": valid, "summary": summary,
            "size": stat_result.st_size,
            "at": datetime.datetime.fromtimestamp(stat_result.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return found


def clean_config(payload, existing=None):
    """校验并规整单组配置；只保留允许字段。token 留空且有 existing 时沿用旧值。"""
    name = str(payload.get("name") or "").strip()
    base_url = str(payload.get("base_url") or "").strip()
    user_id = str(payload.get("user_id") or "").strip()
    token = str(payload.get("access_token") or "").strip()
    if not token and existing:
        token = str(existing.get("access_token") or "")
    turnstile = str(payload.get("turnstile") or "").strip()
    enabled = bool(payload.get("enabled", True))

    errors = []
    if not name:
        errors.append("name 必填")
    if not base_url:
        errors.append("base_url 必填")
    elif not base_url.startswith(("http://", "https://")):
        errors.append("base_url 需以 http:// 或 https:// 开头")
    if not user_id:
        errors.append("user_id 必填")
    if not token:
        errors.append("access_token 必填")
    if errors:
        raise ValueError("；".join(errors))

    return {
        "name": name,
        "base_url": base_url,
        "user_id": user_id,
        "access_token": token,
        "enabled": enabled,
        "turnstile": turnstile,
    }


def _extract_by_path(obj, path):
    """按 . 分割的路径从嵌套 dict/list 中提取值，如 data.items.0.user.balance。"""
    keys = [k for k in path.split(".") if k]
    for key in keys:
        if isinstance(obj, dict):
            obj = obj.get(key)
            if obj is None:
                return None
        elif isinstance(obj, list):
            if not key.isdigit():
                return None
            idx = int(key)
            if idx >= len(obj):
                return None
            obj = obj[idx]
            if obj is None:
                return None
        else:
            return None
    return obj


# 取值路径也可以写成四则运算算式，路径当变量用，如
#   vibe_budget.initial_budget * (1 - vibe_budget.usage_percentage / 100)
# 含 + * / ( ) 或「空格-空格」才按算式算，其余一律当普通路径（键名里带 - 的旧配置不受影响）；
# 算式里的减号两边要留空格，否则 a-b 会被当成一个键名。
_EXPR_HINT_RE = re.compile(r"[+*/()]|\s-\s")
_EXPR_TOKEN_RE = re.compile(r"\s*(?:([+\-*/()])|([^\s+\-*/()][^\s+*/()]*))")
_EXPR_MAX_TOKENS = 64
_EXPR_NUM_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)$")


def _is_path_expr(path):
    return bool(_EXPR_HINT_RE.search(path or ""))


def _parse_path_expr(text):
    """把算式解析成嵌套元组：('num', x) / ('path', p) / ('neg', a) / (op, a, b)。语法错误抛 ValueError。"""
    tokens, pos, text = [], 0, str(text).strip()
    while pos < len(text):
        m = _EXPR_TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise ValueError("无法识别「{0}」".format(text[pos:pos + 12]))
        tokens.append(m.group(1) or m.group(2))
        pos = m.end()
    if len(tokens) > _EXPR_MAX_TOKENS:
        raise ValueError("算式过长（最多 {0} 项）".format(_EXPR_MAX_TOKENS))
    state = {"i": 0}

    def peek():
        return tokens[state["i"]] if state["i"] < len(tokens) else None

    def take():
        tok = peek()
        state["i"] += 1
        return tok

    def expr():
        node = term()
        while peek() in ("+", "-"):
            node = (take(), node, term())
        return node

    def term():
        node = factor()
        while peek() in ("*", "/"):
            node = (take(), node, factor())
        return node

    def factor():
        tok = take()
        if tok is None:
            raise ValueError("算式不完整")
        if tok in ("+", "-"):
            inner = factor()
            return ("neg", inner) if tok == "-" else inner
        if tok == "(":
            node = expr()
            if take() != ")":
                raise ValueError("括号没有闭合")
            return node
        if tok in ("*", "/", ")"):
            raise ValueError("「{0}」位置不对".format(tok))
        if _EXPR_NUM_RE.match(tok):
            return ("num", float(tok))
        return ("path", tok)

    node = expr()
    if peek() is not None:
        raise ValueError("多余的「{0}」".format(peek()))
    return node


def _eval_path_expr(node, data):
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "path":
        value = _extract_by_path(data, node[1])
        if value is None:
            raise LookupError("未找到路径 {0}".format(node[1]))
        if isinstance(value, bool):
            raise ValueError("路径 {0} 的值不是数字".format(node[1]))
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError("路径 {0} 的值不是数字：{1}".format(node[1], str(value)[:40]))
    if kind == "neg":
        return -_eval_path_expr(node[1], data)
    left, right = _eval_path_expr(node[1], data), _eval_path_expr(node[2], data)
    if kind == "+":
        return left + right
    if kind == "-":
        return left - right
    if kind == "*":
        return left * right
    if right == 0:
        raise ValueError("算式里除数为 0")
    return left / right


def resolve_json_path(data, json_path):
    """按取值路径或算式从响应里取值。返回 (value, error_msg)。"""
    if not _is_path_expr(json_path):
        value = _extract_by_path(data, json_path)
        if value is None:
            return None, "未找到路径 {0}".format(json_path)
        return value, None
    try:
        result = _eval_path_expr(_parse_path_expr(json_path), data)
    except LookupError as exc:
        return None, str(exc.args[0])
    except ValueError as exc:
        return None, "算式计算失败：{0}".format(exc)
    if result != result or result in (float("inf"), float("-inf")):
        return None, "算式结果不是有限数字"
    # 去掉浮点运算尾巴（252.32999999999998 → 252.33），不影响有效精度。
    return round(result, 10), None


def _fetch_url(method, url, headers, body, proxy_url="", timeout=15):
    """单次 HTTP 请求，支持 GET/POST 带 body。proxy_url 显式传入，不依赖全局态。

    返回 (status, body_str, error_msg)。只在没装 curl_cffi 时给 POST 字段兜底用；
    urllib 的 ProxyHandler 不支持 socks，所以这条路上 SOCKS 代理会明确报错。
    """
    import urllib.error
    import urllib.request

    data = body.encode("utf-8") if body else None
    req = urllib.request.Request(url, data=data, headers=dict(headers), method=method)

    proxy = (proxy_url or "").strip()
    # urllib 的 ProxyHandler 不支持 socks，POST 走此路径时显式报错而非静默直连。
    if proxy.lower().startswith("socks"):
        return 0, "", "没装 curl_cffi 时 SOCKS 代理下不支持 POST 余额接口，请安装 curl_cffi、改用 http(s) 代理或留空"
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    else:
        opener = urllib.request.build_opener()

    # build_opener 已自带验证型 HTTPSHandler；OpenerDirector.open 不接受 context 参数。
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            resp_body = resp.read().decode("utf-8", errors="replace")
            return int(status), resp_body, None
    except urllib.error.HTTPError as exc:
        resp_body = exc.read().decode("utf-8", errors="replace")
        return exc.code, resp_body, "HTTP {0}".format(exc.code)
    except Exception as exc:
        return 0, "", "网络请求失败：{0}".format(exc)


# 重放时会坏事、必须剥掉的请求头（小写）：
#  - accept-encoding：客户端不解压，保留会拿到 gzip/br 乱码。
#  - if-none-match / if-modified-since：条件请求，命中缓存时服务器回 304 空 body。
_DROP_REQUEST_HEADERS = {"accept-encoding", "if-none-match", "if-modified-since"}


def parse_curl(curl_text):
    """解析浏览器「Copy as cURL (bash)」命令为 {method, url, headers, body}。

    支持 -X/--request、-H/--header、-b/--cookie、-d/--data*（含 --data-raw）及反斜杠换行续行；
    单/双引号由 shlex 处理。未识别的标志（--compressed/-L/-k 等无参数标志）一律忽略。
    解析失败抛 ValueError。
    """
    import shlex

    text = (curl_text or "").strip()
    if not text:
        raise ValueError("curl 命令为空")
    # 去掉 shell 续行符（反斜杠+换行），否则 shlex 会把换行当字面量
    text = re.sub(r"\\\r?\n", " ", text)
    # Chrome 偶尔用 ANSI-C 引用 $'...' 包裹含特殊字符的值，shlex 不识别 $，先剥掉前缀 $
    text = text.replace("$'", "'")

    try:
        tokens = shlex.split(text, posix=True)
    except ValueError as exc:
        raise ValueError("引号未闭合或语法错误：{0}".format(exc))
    if not tokens:
        raise ValueError("未解析出任何参数")
    if tokens[0] == "curl":
        tokens = tokens[1:]

    method = ""
    url = ""
    headers = {}
    body = None
    data_flags = (
        "-d", "--data", "--data-raw", "--data-binary",
        "--data-ascii", "--data-urlencode",
    )

    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in ("-X", "--request") and i + 1 < n:
            method = tokens[i + 1].upper()
            i += 2
        elif tok in ("-H", "--header") and i + 1 < n:
            line = tokens[i + 1]
            ci = line.find(":")
            if ci > 0:
                key = line[:ci].strip()
                # 丢弃重放有害头（压缩头 / 条件请求头），见 _DROP_REQUEST_HEADERS。
                if key and key.lower() not in _DROP_REQUEST_HEADERS:
                    headers[key] = line[ci + 1:].strip()
            i += 2
        elif tok in ("-b", "--cookie") and i + 1 < n:
            headers["cookie"] = tokens[i + 1].strip()
            i += 2
        elif tok in data_flags and i + 1 < n:
            body = tokens[i + 1]
            if not method:
                method = "POST"
            i += 2
        elif tok.startswith(("http://", "https://")):
            url = tok
            i += 1
        elif tok.startswith("-"):
            # 未识别标志：当作无参开关跳过（Chrome 输出里常见 --compressed 等）
            i += 1
        else:
            # 裸 token：可能是被引号包裹但未带协议头的 URL
            if not url:
                url = tok
            i += 1

    if not url:
        raise ValueError("未找到 URL")
    if not method:
        method = "GET"
    return {"method": method, "url": url, "headers": headers, "body": body}


def _sign_nekocode(url, ts, nonce):
    """nekocode.ai 的请求签名：SHA256(ts + nonce + path + 密钥) 取 hex 前 16 位。

    path 为去掉 axios baseURL(/api)前缀、去 query 的相对路径，例如
    https://nekocode.ai/api/user/self → /user/self。密钥常量见前端 bundle。
    """
    path = urlparse(url).path
    if path.startswith("/api"):
        path = path[len("/api"):] or "/"
    raw = "{0}{1}{2}{3}".format(ts, nonce, path, "nekoneko")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# 需要动态请求签名的站点：host -> 签名函数。命中后每次请求实时重算，
# 覆盖 curl 抓到的过期 X-Sign，解决“签名几分钟后失效”问题。
_BALANCE_SIGNERS = {
    "nekocode.ai": _sign_nekocode,
}


def _apply_dynamic_signature(url, headers):
    """若 host 命中已知动态签名站点，就地刷新 X-Timestamp/X-Nonce/X-Sign。"""
    host = (urlparse(url).hostname or "").lower()
    signer = _BALANCE_SIGNERS.get(host)
    if not signer:
        return
    ts = str(int(time.time()))
    nonce = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(8))
    sign = signer(url, ts, nonce)
    # 删掉原有同名头(大小写不敏感)再写入新值，避免重复头。
    for hk in [k for k in headers if k.lower() in ("x-timestamp", "x-nonce", "x-sign")]:
        headers.pop(hk)
    headers["X-Timestamp"] = ts
    headers["X-Nonce"] = nonce
    headers["X-Sign"] = sign


def _fetch_json_value(cfg, proxy_url):
    """按接口配置请求并按 json_path 取值。返回 (value, error_msg)；error_msg 非空表示失败。"""
    method = str(cfg.get("method") or "GET").upper()
    url = cfg["url"]
    headers = dict(cfg.get("headers") or {})
    body = cfg.get("body")
    json_path = cfg.get("json_path") or ""

    # 剥掉重放有害头：accept-encoding（拿到压缩乱码）、if-none-match /
    # if-modified-since（命中缓存回 304 空 body）。覆盖 curl 抓来的旧配置。
    for hk in [k for k in headers if k.lower() in _DROP_REQUEST_HEADERS]:
        headers.pop(hk)

    # 动态签名站点（如 nekocode）：实时重算签名头，覆盖 curl 里的过期值。
    _apply_dynamic_signature(url, headers)

    if method == "POST":
        if body and not any(k.lower() == "content-type" for k in headers):
            headers["content-type"] = "application/json"
        # 装了 curl_cffi 就和 GET 一样走它：带浏览器 TLS 指纹，也支持 SOCKS 代理。
        # 以前 POST 只走 urllib，遇到 Cloudflare 一类防护容易被挡，SOCKS 代理下直接不支持。
        try:
            client = _build_client(proxy_url)
        except Exception:  # noqa: BLE001 - 客户端起不来就退回 urllib，不让 POST 字段直接挂掉。
            client = None
        if client is not None and client.curl_requests is not None:
            try:
                status, resp_body, _ = client._fetch_raw(method, url, headers, 15,
                                                         data=body.encode("utf-8") if body else None)
            except Exception as exc:
                return None, "请求失败：{0}".format(exc)
        else:
            status, resp_body, err = _fetch_url(method, url, headers, body, proxy_url)
            if err and not status:
                return None, err
        if int(status) >= 400:
            return None, "HTTP {0}".format(status)
    else:
        client = _build_client(proxy_url)
        headers.pop("content-type", None)
        try:
            status, resp_body, _ = client._fetch_raw(method, url, headers, 15)
        except Exception as exc:
            return None, "请求失败：{0}".format(exc)
        if int(status) >= 400:
            return None, "HTTP {0}".format(status)

    # 去掉可能的 UTF-8 BOM 和首尾空白，避免合法 JSON 因 BOM 被判非法。
    text = resp_body.lstrip("﻿").strip() if isinstance(resp_body, str) else resp_body
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError) as exc:
        # 附带响应片段，便于区分压缩乱码 / HTML 错误页 / 真正的非 JSON。
        snippet = str(resp_body)[:80].replace("\n", " ")
        return None, "响应不是合法 JSON：{0}（响应开头：{1}）".format(exc, snippet)

    return resolve_json_path(parsed, json_path)


# =========================
# 收藏接口字段：多字段 + 类型换算（金额 / 时间 / 原值）
# =========================

FIELD_TYPES = ("amount", "time", "raw")
TS_UNITS = ("auto", "s", "ms")
TIME_KINDS = ("expiry", "quota_reset", "ordinary")
DEFAULT_TZ = "Asia/Shanghai"
# 旧数据单一 balance_config 迁移后的字段 id，前端据此标识「由旧余额配置迁移」。
LEGACY_FIELD_ID = "balance"
MAX_FIELDS_PER_BOOKMARK = 20
_SNAPSHOT_KEYS = ("value", "raw", "updated_at", "error")
_FIELD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def _gen_field_id(taken=()):
    while True:
        fid = "f_" + "".join(random.choice("0123456789abcdef") for _ in range(8))
        if fid not in taken:
            return fid


def _resolve_tz(name):
    """解析时区名为 tzinfo；镜像缺少 tzdata 时对中国常用时区回退为固定 +08:00。"""
    name = str(name or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError / ImportError 等统一回退。
        if name in ("Asia/Shanghai", "Asia/Chongqing", "Asia/Harbin", "Asia/Hong_Kong",
                    "Asia/Macau", "Asia/Taipei", "PRC"):
            return datetime.timezone(datetime.timedelta(hours=8), "UTC+8")
        if name.upper() == "UTC":
            return datetime.timezone.utc
        raise ValueError("无法识别的时区：{0}".format(name))


def _epoch_from_value(value, ts_unit="auto"):
    """把接口原始值解析为 epoch 秒（float）或 datetime。

    - 数字 / 数字字符串：按 ts_unit 换算；auto 按数量级识别秒(<1e11)/毫秒(<1e14)/微秒(<1e17)/纳秒。
    - ISO 8601 字符串（含 Z / 偏移）：返回 datetime；无时区信息时由调用方按目标时区解释。
    """
    if isinstance(value, bool):
        raise ValueError("布尔值不是时间")
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        text = str(value).strip()
        if not text:
            raise ValueError("空值")
        try:
            num = float(text)
        except ValueError:
            iso = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
            try:
                return datetime.datetime.fromisoformat(iso)
            except ValueError:
                raise ValueError("无法识别的时间格式：{0}".format(text[:40]))
    unit = str(ts_unit or "auto").lower()
    if unit == "auto":
        mag = abs(num)
        if mag < 1e11:
            unit = "s"
        elif mag < 1e14:
            unit = "ms"
        elif mag < 1e17:
            unit = "us"
        else:
            unit = "ns"
    return num / {"s": 1.0, "ms": 1e3, "us": 1e6, "ns": 1e9}[unit]


def convert_value(value, field):
    """按字段类型换算接口原始值。返回 (display_str, raw, error)；error 非空表示失败。

    - amount：沿用旧余额逻辑（可选除数，保留两位小数；字符串仅在配置除数时数值化）。
    - time：秒/毫秒时间戳或 ISO 字符串 → 目标时区（默认 Asia/Shanghai）的 YYYY-MM-DD HH:MM:SS，raw 为 epoch 秒。
    - raw：原样文本（对象/数组转 JSON），最长 200 字。
    """
    ftype = str(field.get("type") or "amount")
    if ftype == "time":
        try:
            tz = _resolve_tz(field.get("tz") or DEFAULT_TZ)
            parsed = _epoch_from_value(value, field.get("ts_unit") or "auto")
            if isinstance(parsed, datetime.datetime):
                dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)
                dt = dt.astimezone(tz)
            else:
                dt = datetime.datetime.fromtimestamp(parsed, tz)
        except (ValueError, OverflowError, OSError) as exc:
            return None, None, "时间换算失败：{0}".format(exc)
        return dt.strftime("%Y-%m-%d %H:%M:%S"), round(dt.timestamp(), 3), ""
    if ftype == "raw":
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False)
        else:
            text = str(value).strip()
        return text[:200], None, ""
    # amount
    if isinstance(value, bool):
        return None, None, "布尔值不是金额"
    try:
        divisor = float(field.get("divisor"))
        if divisor <= 0:
            divisor = 1.0
    except (TypeError, ValueError):
        divisor = 1.0
    if isinstance(value, (int, float)):
        return "{0:.2f}".format(float(value) / divisor), float(value), ""
    text = str(value).strip()
    if divisor != 1.0:
        try:
            num = float(text)
        except (TypeError, ValueError):
            pass
        else:
            return "{0:.2f}".format(num / divisor), num, ""
    return text, None, ""


def _fetch_balance(balance_cfg, proxy_url):
    """兼容旧调用：按金额类型获取并换算。返回 (balance_str_or_None, error_msg)。"""
    value, err = _fetch_json_value(balance_cfg, proxy_url)
    if err:
        return None, err
    display, _raw, cerr = convert_value(value, {"type": "amount", "divisor": balance_cfg.get("divisor")})
    if cerr:
        return None, cerr
    return display, ""


def _request_config(src):
    """从字段或旧 balance_config 中抽取请求配置部分（method/url/headers/body/json_path/curl/divisor）。"""
    cfg = {
        "method": str(src.get("method") or "GET").strip().upper(),
        "url": str(src.get("url") or "").strip(),
        "headers": dict(src.get("headers") or {}),
        "body": src.get("body"),
        "json_path": str(src.get("json_path") or "").strip(),
    }
    if src.get("curl"):
        cfg["curl"] = str(src["curl"])
    divisor = src.get("divisor")
    if divisor not in (None, ""):
        try:
            cfg["divisor"] = float(divisor)
        except (TypeError, ValueError):
            pass
    return cfg


def legacy_field_from_balance(bookmark):
    """把旧的单一 balance_config（含 balance 快照）表示为一个标签为「余额」的金额字段。"""
    cfg = bookmark.get("balance_config") or {}
    field = {"id": LEGACY_FIELD_ID, "label": "余额", "type": "amount", "enabled": True}
    field.update(_request_config(cfg))
    if bookmark.get("balance") is not None:
        field["value"] = bookmark.get("balance")
    if bookmark.get("balance_updated_at"):
        field["updated_at"] = bookmark["balance_updated_at"]
    if bookmark.get("balance_error"):
        field["error"] = bookmark["balance_error"]
    return field


def sync_legacy_balance(bookmark):
    """把首个启用的金额字段镜像回旧键 balance_config/balance 等，使回滚到旧版本仍可用；没有则清除旧键。"""
    primary = None
    for f in bookmark.get("fields") or []:
        if f.get("enabled", True) and f.get("type") == "amount":
            primary = f
            break
    if primary is None:
        for k in ("balance_config", "balance", "balance_updated_at", "balance_error"):
            bookmark.pop(k, None)
        return bookmark
    bookmark["balance_config"] = _request_config(primary)
    for src_key, dst_key in (("value", "balance"), ("updated_at", "balance_updated_at"), ("error", "balance_error")):
        if primary.get(src_key) not in (None, ""):
            bookmark[dst_key] = primary[src_key]
        else:
            bookmark.pop(dst_key, None)
    return bookmark


def normalize_bookmark(bookmark):
    """读取时统一为多字段结构：无 fields 的旧数据由 balance_config 合成；补齐 id/type/enabled 并同步旧键镜像。"""
    if not isinstance(bookmark, dict):
        return bookmark
    fields = bookmark.get("fields")
    if not isinstance(fields, list):
        fields = [legacy_field_from_balance(bookmark)] if bookmark.get("balance_config") else []
    cleaned, taken = [], set()
    for f in fields:
        if not isinstance(f, dict):
            continue
        f = dict(f)
        fid = str(f.get("id") or "").strip()
        if not _FIELD_ID_RE.match(fid) or fid in taken:
            fid = _gen_field_id(taken)
        f["id"] = fid
        taken.add(fid)
        if not str(f.get("label") or "").strip():
            f["label"] = "余额" if fid == LEGACY_FIELD_ID else "字段"
        if f.get("type") not in FIELD_TYPES:
            f["type"] = "amount"
        f["enabled"] = bool(f.get("enabled", True))
        cleaned.append(f)
    bookmark["fields"] = cleaned
    # 旧数据没有这个键；统一成 bool，首页选择与网址分组里的 show_on_home 同义。
    bookmark["show_on_home"] = bool(bookmark.get("show_on_home"))
    return sync_legacy_balance(bookmark)


def _field_signature(field):
    """影响取值结果的配置签名；变化时丢弃旧快照，避免把旧值当新配置的结果展示。"""
    return (
        field.get("type"), field.get("method"), field.get("url"), field.get("json_path"),
        json.dumps(field.get("headers") or {}, sort_keys=True), field.get("body"),
        field.get("divisor"), field.get("ts_unit"), field.get("tz"),
    )


def clean_field(raw, existing=None, taken=()):
    """校验并规整单个接口字段配置。

    - 请求部分与旧 balance_config 同规则：优先解析 curl，否则接受分字段 method/url/headers/body。
    - 类型专属：amount 可选 divisor(>0)/unit；time 可选 ts_unit(auto/s/ms)/tz（默认 Asia/Shanghai）。
    - 快照（value/raw/updated_at/error）：优先沿用同 id 旧字段（配置签名未变时），否则接受 payload 自带（导入）。
    """
    if not isinstance(raw, dict):
        raise ValueError("字段需为对象")
    errors = []
    label = str(raw.get("label") or "").strip()
    if not label:
        errors.append("字段标签必填")
    elif len(label) > 40:
        errors.append("字段标签过长（最多 40 字）")
    ftype = str(raw.get("type") or "amount").strip().lower()
    if ftype not in FIELD_TYPES:
        errors.append("转换类型无效（amount / time / raw）")
    enabled = bool(raw.get("enabled", True))

    json_path = str(raw.get("json_path") or "").strip()
    curl_text = str(raw.get("curl") or "").strip()
    raw_url = str(raw.get("url") or "").strip()
    # 「不传即沿用」：payload 既没给 curl 也没给 url 时，整段请求配置从同 id 的旧字段继承。
    # /api/configs 下发的是脱敏视图（没有 curl / url / headers / json_path），
    # 前端只改标签或启用开关时因此可以原样回存，不必重新粘贴 curl。
    if existing and not curl_text and not raw_url:
        method = str(existing.get("method") or "").strip().upper()
        api_url = str(existing.get("url") or "").strip()
        headers = dict(existing.get("headers") or {})
        body = existing.get("body")
        curl_text = str(existing.get("curl") or "").strip()
        json_path = json_path or str(existing.get("json_path") or "").strip()
    elif curl_text:
        try:
            parsed = parse_curl(curl_text)
            method, api_url, headers, body = parsed["method"], parsed["url"], parsed["headers"], parsed["body"]
        except ValueError as exc:
            errors.append("curl 解析失败：{0}".format(exc))
            method, api_url, headers, body = "", "", {}, None
    else:
        method = str(raw.get("method") or "").strip().upper()
        api_url = raw_url
        headers = raw.get("headers")
        # 显式给了请求配置但没带 body：沿用同 id 旧字段的请求体。
        # 想清空请传 body: null —— 那时 "body" 在 raw 里，取到的就是 None。
        body = raw["body"] if "body" in raw else (existing or {}).get("body")
    if method not in ("GET", "POST"):
        errors.append("method 需为 GET 或 POST")
    if not api_url:
        errors.append("接口 URL 必填（粘贴 curl 命令）")
    elif not api_url.startswith(("http://", "https://")):
        errors.append("接口 URL 需以 http:// 或 https:// 开头")
    if not isinstance(headers, dict):
        errors.append("headers 需为对象")
    if body is not None and not isinstance(body, str):
        errors.append("body 需为字符串或 null")
    if not json_path:
        errors.append("JSON 取值路径必填")
    elif _is_path_expr(json_path):
        try:
            _parse_path_expr(json_path)
        except ValueError as exc:
            errors.append("取值算式有误：{0}".format(exc))

    field = {
        "id": "", "label": label, "type": ftype, "enabled": enabled,
        "method": method, "url": api_url, "headers": dict(headers or {}), "body": body, "json_path": json_path,
    }
    if curl_text:
        field["curl"] = curl_text

    # Older clients do not know these display/reminder options. Missing retains the
    # previous setting; null / empty explicitly clears it. Never infer from a label.
    old_options = existing if existing and existing.get("type") == ftype else {}
    if ftype == "amount":
        ref = raw.get("reset_field_id", old_options.get("reset_field_id"))
        if ref not in (None, ""):
            if not isinstance(ref, str) or not _FIELD_ID_RE.fullmatch(ref):
                errors.append("关联的额度重置字段 ID 无效")
            else:
                field["reset_field_id"] = ref
        divisor_raw = raw.get("divisor")
        if divisor_raw is not None and str(divisor_raw).strip() != "":
            try:
                divisor = float(divisor_raw)
            except (TypeError, ValueError):
                errors.append("金额换算除数需为数字")
            else:
                if divisor <= 0:
                    errors.append("金额换算除数需大于 0")
                elif divisor != 1:
                    field["divisor"] = divisor
        unit = str(raw.get("unit") or "").strip()
        if len(unit) > 12:
            errors.append("单位过长（最多 12 字）")
        elif unit:
            field["unit"] = unit
        # 低于多少时在看板上标「余额偏低」（可选）。
        warn_raw = raw.get("warn_below", old_options.get("warn_below"))
        if warn_raw is not None and str(warn_raw).strip() != "":
            try:
                warn_below = float(warn_raw)
            except (TypeError, ValueError):
                warn_below = None
            if warn_below is None or warn_below != warn_below or warn_below in (float("inf"), float("-inf")):
                errors.append("余额提醒阈值需为数字")
            else:
                field["warn_below"] = warn_below
    elif ftype == "time":
        kind = raw.get("time_kind", old_options.get("time_kind"))
        if kind not in (None, ""):
            if kind not in TIME_KINDS:
                errors.append("日期用途需为到期 / 续费、额度重置或普通日期")
            else:
                field["time_kind"] = kind
        ts_unit = str(raw.get("ts_unit") or "auto").strip().lower()
        if ts_unit not in TS_UNITS:
            errors.append("时间戳单位需为 auto / s / ms")
        field["ts_unit"] = ts_unit
        tz = str(raw.get("tz") or DEFAULT_TZ).strip() or DEFAULT_TZ
        try:
            _resolve_tz(tz)
        except ValueError as exc:
            errors.append(str(exc))
        field["tz"] = tz
        # 到期前几天开始提醒（可选，默认 7 天）：VPS、域名续费往往要提前更久。
        # 0 = 不提醒，只显示倒计时：「额度重置时间」这类每天 / 每月都会到的时间，按到期算会永远「快到期」。
        days_raw = raw.get("warn_days", old_options.get("warn_days"))
        if days_raw is not None and str(days_raw).strip() != "":
            try:
                warn_days = int(str(days_raw).strip())
            except (TypeError, ValueError):
                warn_days = -1
            if not 0 <= warn_days <= 365:
                errors.append("到期提醒天数需为 0–365 的整数（0 = 不提醒）")
            else:
                field["warn_days"] = warn_days

    if errors:
        raise ValueError("；".join(errors))

    fid = str(raw.get("id") or "").strip()
    if not _FIELD_ID_RE.match(fid) or fid in taken:
        fid = _gen_field_id(taken)
    field["id"] = fid

    # 快照沿用：同 id 旧字段且配置签名未变 → 沿用旧快照；无旧字段（导入）→ 接受 payload 自带。
    snapshot_src = None
    if existing and existing.get("id") == fid:
        if _field_signature(existing) == _field_signature(field):
            snapshot_src = existing
    else:
        snapshot_src = raw
    if snapshot_src:
        for k in _SNAPSHOT_KEYS:
            v = snapshot_src.get(k)
            if v not in (None, "") and isinstance(v, (str, int, float)) and not isinstance(v, bool):
                field[k] = v
        # 「先不管」的暂停提醒跟着快照走：请求配置没变就沿用（改了 cURL 多半是修好了，重新开始提醒）；导入时接受自带的。
        until = _clean_snooze_until(snapshot_src.get("snooze_until"))
        if until:
            field["snooze_until"] = until
    return field


# 取数失败的字段可以「先不管」几天：页面照样显示失败，只是不再计入首页 / 看板的提醒。
FIELD_SNOOZE_MAX_DAYS = 30


def _clean_snooze_until(value):
    """暂停提醒的截止时间戳；无效、已过期或远得离谱（超过上限天数）的一律当作没有。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    now = time.time()
    if not now < value <= now + (FIELD_SNOOZE_MAX_DAYS + 1) * 86400:
        return 0
    return int(value)


def clean_bookmark(payload, existing=None):
    """校验并规整单条收藏站点；保留 name/url 与多字段配置 fields（含快照）。

    字段来源优先级：
      1. payload.fields（数组，null 视为清空）→ 逐条校验，同 id 旧字段沿用快照
      2. payload.balance_config（旧客户端/旧导出）→ 合成「余额」金额字段替换旧的迁移字段；null 表示删除该字段
      3. 都不传 → 沿用 existing 的字段
    始终把首个启用的金额字段镜像回 balance_config/balance 旧键，保证旧版本可回滚读取。
    """
    name = str(payload.get("name") or "").strip()
    url = str(payload.get("url") or "").strip()

    errors = []
    if not name:
        errors.append("name 必填")
    if not url:
        errors.append("url 必填")
    elif not url.startswith(("http://", "https://")):
        errors.append("url 需以 http:// 或 https:// 开头")

    existing_norm = normalize_bookmark(json.loads(json.dumps(existing))) if isinstance(existing, dict) else None
    existing_fields = list((existing_norm or {}).get("fields") or [])
    existing_by_id = {f["id"]: f for f in existing_fields}

    fields = existing_fields
    if "fields" in payload:
        raw_fields = payload["fields"]
        if raw_fields is None:
            raw_fields = []
        if not isinstance(raw_fields, list):
            errors.append("fields 需为数组")
        elif len(raw_fields) > MAX_FIELDS_PER_BOOKMARK:
            errors.append("字段数量过多（最多 {0} 个）".format(MAX_FIELDS_PER_BOOKMARK))
        else:
            fields, taken = [], set()
            for i, rf in enumerate(raw_fields):
                rid = str(rf.get("id") or "").strip() if isinstance(rf, dict) else ""
                try:
                    f = clean_field(rf, existing_by_id.get(rid), taken)
                except ValueError as exc:
                    errors.append("字段 {0}：{1}".format(i + 1, exc))
                    continue
                taken.add(f["id"])
                fields.append(f)
    elif "balance_config" in payload:
        bc = payload["balance_config"]
        others = [f for f in existing_fields if f["id"] != LEGACY_FIELD_ID]
        if bc is None:
            fields = others
        elif not isinstance(bc, dict):
            errors.append("balance_config 需为对象或 null")
        else:
            raw_field = legacy_field_from_balance(payload)
            try:
                f = clean_field(raw_field, existing_by_id.get(LEGACY_FIELD_ID), {o["id"] for o in others})
            except ValueError as exc:
                errors.append("balance_config：{0}".format(exc))
            else:
                pos = next((i for i, o in enumerate(existing_fields) if o["id"] == LEGACY_FIELD_ID), 0)
                fields = others[:pos] + [f] + others[pos:]

    # Validate after all fields have stable IDs; forward references and reordering
    # are valid, but links across sites, to a deleted date or to an expiry are not.
    resets = {f["id"] for f in fields if f.get("type") == "time" and f.get("time_kind") == "quota_reset"}
    for f in fields:
        if f.get("reset_field_id") and f["reset_field_id"] not in resets:
            errors.append("字段「{0}」关联的额度重置日期不存在或用途已变，请重新选择或取消关联".format(f["label"]))
    if errors:
        raise ValueError("；".join(errors))

    # 编辑弹窗不带 show_on_home：缺省沿用旧值，免得改个名字就把站点从首页摘掉。
    show_on_home = bool(payload.get("show_on_home", (existing_norm or {}).get("show_on_home", False)))
    item = {"name": name, "url": url, "fields": fields, "show_on_home": show_on_home}
    return sync_legacy_balance(item)


def _apply_field(field, proxy_url):
    """拉取并就地写回单个字段的快照。返回 (ok, value_or_errmsg)。

    成功：写 value（+raw）与 updated_at，清除 error。失败：写 error + updated_at，保留上次 value 不动。
    """
    display, raw, err = None, None, None
    try:
        value, err = _fetch_json_value(field, proxy_url)
        if not err:
            display, raw, err = convert_value(value, field)
    except Exception as exc:  # noqa: BLE001 - 单个字段异常不应影响批量流程。
        err = "刷新失败：{0}".format(exc)
    field["updated_at"] = _now_str()
    if err:
        field["error"] = err
        return False, err
    field["value"] = display
    if raw is not None:
        field["raw"] = raw
    else:
        field.pop("raw", None)
    field.pop("error", None)
    return True, display


def bookmark_snapshot_key(bookmark):
    """收藏的稳定标识：网址 + 名称。独立于数组下标，增删改导入都不会错位。"""
    return "{0}|{1}".format(
        str(bookmark.get("url") or "").strip(),
        str(bookmark.get("name") or "").strip(),
    )


# 单 worker、多线程：只保留正在处理的请求。较新的请求即使已结束，旧请求也不会再是当前请求。
_latest_field_refresh = weakref.WeakValueDictionary()


def _field_target(bookmark, field):
    # 分项比对，不用显示 / 历史键的分隔符拼接来识别配置。
    return bookmark.get("url"), bookmark.get("name"), field.get("id")


def _refresh_signature(field):
    return _field_signature(field), field.get("enabled", True), field.get("unit")


class _FieldSample:
    """一次实际取数。登记顺序先于网络 I/O，快照只属于这个字段，没有整站缓存副本。"""

    def __init__(self, bookmark, field, proxy_url):
        self.target = _field_target(bookmark, field)
        self.signature = _refresh_signature(field)
        self.proxy_url = proxy_url
        self.field = dict(field)
        self.ok = None
        self.accepted = False

    def fetch(self):
        self.ok, _ = _apply_field(self.field, self.proxy_url)


def _begin_field_refresh(bookmark, proxy_url, field_id=None):
    """在 _store_lock 内登记（一组请求一起登记）；返回后放锁，再发请求。"""
    samples = []
    for field in bookmark.get("fields") or []:
        if field_id is None and not field.get("enabled", True):
            continue
        if field_id is not None and field.get("id") != field_id:
            continue
        sample = _FieldSample(bookmark, field, proxy_url)
        _latest_field_refresh[sample.target] = sample
        samples.append(sample)
    return samples


# 看板金额字段的每日余额点：data/field_history.json = {"<网址|名称>|<字段 id>": [["YYYY-MM-DD", 12.34], …]}。
# 每次取数成功（手动刷新、后台自动刷新）把当前值记成「今天」的一个点，同一天只留最后一次；
# 页面据此画走势、估「近 N 天日均用多少 · 约还能用几天」（签到账户的余额走势同一个做法）。
# 这是派生数据：不进 config.json、不随导出走，删掉只是走势从头记起。
FIELD_HISTORY_KEEP = 90
FIELD_HISTORY_SEND = 30
_field_history_cache = {}
_AMOUNT_NUM_RE = re.compile(r"^-?[\d,]*\.?\d+$")


def _field_history_path():
    return Path(DATA_DIR) / "field_history.json"


def read_field_history():
    """读每日余额点；按文件修改时间缓存（首页每次打开都要读，文件没变就不重新解析）。"""
    path = _field_history_path()
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    cached = _field_history_cache.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    _field_history_cache.clear()
    _field_history_cache[str(path)] = (mtime, data)
    return data


def _amount_number(value):
    text = str(value if value is not None else "").strip()
    if not _AMOUNT_NUM_RE.match(text):
        return None
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def record_field_history(points_to_add):
    """只接收这次成功合并的金额采样；沿用的展示值、失败和空调度都不能产生新点。"""
    history = dict(read_field_history())
    changed = False
    for key, day, number in points_to_add:
        old = history.get(key) or []
        points = [p for p in old if isinstance(p, list) and len(p) == 2 and p[0] != day]
        points.append([day, round(number, 6)])
        points = sorted(points, key=lambda p: str(p[0]))[-FIELD_HISTORY_KEEP:]
        if points != old:
            history[key] = points
            changed = True
    # 改名 / 删掉的站点留下的旧序列：最后一个点也在保留期之外的就清掉。
    cutoff = (datetime.date.today() - datetime.timedelta(days=FIELD_HISTORY_KEEP)).isoformat()
    for key in [k for k, v in history.items() if not v or not isinstance(v[-1], list) or str(v[-1][0]) < cutoff]:
        del history[key]
        changed = True
    if not changed:
        return
    try:
        _write_text_atomic(_field_history_path(), json.dumps(history, ensure_ascii=False))
    except OSError:
        pass   # 走势只是锦上添花，写不进去不影响取数


def persist_field_snapshots(snapshots, schedule_run=None, refresh_run=False):
    """重新读取配置，只合并本次采样；返回写入后的 store（失败则 None）。不在锁内请求上游。"""
    with _store_lock:
        return _persist_field_snapshots_locked(snapshots, schedule_run, refresh_run)


def _persist_field_snapshots_locked(samples, schedule_run, refresh_run):
    try:
        store = read_store()
    except RuntimeError:
        return None
    targets = {}
    for bookmark in store.get("bookmarks") or []:
        for field in bookmark.get("fields") or []:
            key = _field_target(bookmark, field)
            # 导入的重复站点甚至可能共享字段 id。不能分辨是哪条时不猜。
            targets[key] = (bookmark, field) if key not in targets else None

    points, changed = [], False
    for sample in samples:
        target = targets.get(sample.target)
        if _latest_field_refresh.get(sample.target) is not sample:
            continue
        del _latest_field_refresh[sample.target]
        if target is None or sample.ok is None:
            continue
        bookmark, field = target
        if _refresh_signature(field) != sample.signature or store.get("proxy_url", "") != sample.proxy_url:
            continue
        # 失败只贴错误和尝试时间，绝不拿请求开始时缓存的 value/raw 替换最新值。
        for key in (_SNAPSHOT_KEYS if sample.ok else ("error", "updated_at")):
            if key in sample.field:
                field[key] = sample.field[key]
            else:
                field.pop(key, None)
        sample.accepted = changed = True
        sync_legacy_balance(bookmark)
        if sample.ok and field.get("type") == "amount":
            number = _amount_number(field.get("value"))
            if number is not None:
                points.append(("%s|%s" % (bookmark_snapshot_key(bookmark), field["id"]),
                               field["updated_at"][:10], number))
    if schedule_run:
        schedule = dict(store.get("schedule") or {})
        schedule.update(schedule_run)
        store["schedule"] = schedule
    if refresh_run:
        refresh = dict(store.get("refresh") or {})
        refresh["last_run_time"] = _now_str()
        refresh["last_run_ts"] = time.time()
        store["refresh"] = refresh
    if changed or schedule_run or refresh_run:
        try:
            write_store(store)
        except RuntimeError:
            return None
    record_field_history(points)
    return store


def refresh_all_bookmarks(_trigger_store):
    """全量刷新从最新配置一次登记各个启用字段，之后不持锁取数。签到期间的配置可能已变。"""
    with _store_lock:
        store = read_store()
        samples = [sample for bookmark in store.get("bookmarks") or []
                   for sample in _begin_field_refresh(bookmark, store.get("proxy_url", ""))]
    for sample in samples:
        sample.fetch()
    return samples


# 完全不透露内容的占位掩码：长度也固定，免得从掩码长度反推出 token 长度。
OPAQUE_TOKEN_MASK = "•" * 8


def mask_token(token, reveal=False):
    """token 脱敏。

    reveal=True（已通过管理鉴权）时保留首尾各 4 位，便于在多组配置里认出是哪一个。
    未解锁的访客只拿到固定长度的占位符——给路人看 8 个真实字符没有任何必要，
    而且首尾片段对撞库是有用的信息。
    """
    token = str(token or "")
    if not token:
        return ""
    if not reveal:
        return OPAQUE_TOKEN_MASK
    if len(token) <= 8:
        return "•" * len(token)
    return "{0}…{1}".format(token[:4], token[-4:])


def public_config(item, reveal=False):
    """对外暴露的脱敏配置视图（不含真实 token）。

    reveal=True 仅在已通过管理鉴权时使用：额外带上 turnstile 原文，供编辑弹窗回填。
    """
    out = {
        "name": item.get("name", ""),
        "base_url": item.get("base_url", ""),
        "user_id": item.get("user_id", ""),
        "enabled": bool(item.get("enabled", True)),
        "token_masked": mask_token(item.get("access_token", ""), reveal=reveal),
        "has_token": bool(item.get("access_token")),
        "has_turnstile": bool(str(item.get("turnstile") or "").strip()),
    }
    out["turnstile"] = item.get("turnstile", "") if reveal else ""
    # 稳定键（base_url|user_id）：页面按下标调接口时带上它，服务端对不上号就拒绝（见 _stale_target）。
    out["key"] = metrics_key(item)
    return out


# 收藏字段里承载凭据的键：请求头（Authorization / Cookie）、原始 curl 命令、
# 请求体、接口 URL（常带 key / token 查询参数）。这些一律不出现在开放接口里。
_FIELD_SECRET_KEYS = ("headers", "curl", "body", "url", "method")
# 展示用的非敏感元信息（缺失则不输出，保持响应精简）。
_FIELD_PUBLIC_META = ("unit", "divisor", "ts_unit", "tz", "warn_below", "warn_days", "snooze_until", "time_kind", "reset_field_id")


def public_error(message):
    """错误文案脱敏：去掉附在末尾的上游响应片段，只保留可公开的失败原因。"""
    text = str(message or "")
    cut = text.find("（响应开头：")
    return text[:cut] if cut >= 0 else text


def public_field(field):
    """字段的对外视图：只留标签 / 类型 / 取值快照，整段请求配置与凭据一律剥离。"""
    out = {
        "id": field.get("id", ""),
        "label": field.get("label", ""),
        "type": field.get("type", "amount"),
        "enabled": bool(field.get("enabled", True)),
        # 前端据此判断「已配置接口但还没刷新过」与「压根没配接口」。
        "has_request": bool(field.get("url")),
    }
    for key in _FIELD_PUBLIC_META:
        if field.get(key) not in (None, ""):
            out[key] = field[key]
    for key in _SNAPSHOT_KEYS:  # value / raw / updated_at / error
        if field.get(key) not in (None, ""):
            out[key] = public_error(field[key]) if key == "error" else field[key]
    return out


def public_bookmark(bookmark):
    """收藏站点的对外视图：名称 / 网址 / 字段展示值；不含 fields 的请求配置，也不含 balance_config。"""
    history, bkey = read_field_history(), bookmark_snapshot_key(bookmark)
    fields = []
    for f in bookmark.get("fields") or []:
        if not isinstance(f, dict):
            continue
        pf = public_field(f)
        pts = history.get("{0}|{1}".format(bkey, f.get("id")))
        if pts and (f.get("type") or "amount") == "amount":
            pf["daily"] = pts[-FIELD_HISTORY_SEND:]   # 画走势、估日均用量；只是历史数值，不含任何请求配置
        fields.append(pf)
    return {
        "name": bookmark.get("name", ""),
        "url": bookmark.get("url", ""),
        "fields": fields,
        "show_on_home": bool(bookmark.get("show_on_home")),
        # 旧键镜像仅用于展示，本身不含凭据；balance_config（含请求头）刻意不下发。
        "balance": bookmark.get("balance", ""),
        "balance_updated_at": bookmark.get("balance_updated_at", ""),
        # 稳定键（网址|名称），用途同签到账户的 key。
        "key": bookmark_snapshot_key(bookmark),
    }


# =========================
# 签到执行（复用 gyqd）
# =========================

def _build_client(proxy_url):
    gyqd.PROXY_URL = proxy_url or ""
    client = gyqd.HttpClient()
    gyqd.ensure_client_ready(client)
    return client


def run_checkin(configs, proxy_url):
    return gyqd.run_all(configs, client=_build_client(proxy_url))


def run_single(config, proxy_url):
    return gyqd.run_one(config, _build_client(proxy_url))


def _site_of(config):
    """账户所在站点（主机名，不分大小写），用来决定哪些账户不能同时签。"""
    base = str(config.get("base_url") or "").strip()
    try:
        host = (urlparse(base).hostname or "").lower()
    except ValueError:
        host = ""
    return host or base.lower()


def run_checkin_parallel(configs, proxy_url, on_start=None, on_done=None, workers=None):
    """按站点分组并发签到，结果顺序与 configs 一致。

    同一站点的账户依次签（别让一台服务器同时收到同一个人的一串请求），
    不同站点最多 workers 个同时进行：一个连不上的站点（约 64 秒才放弃）不再拖住其余账户。
    客户端只建一次、各线程共用：它不在请求之间保存状态，curl_cffi 的模块级请求函数也是线程安全的。
    """
    client = _build_client(proxy_url)  # 依赖缺失等启动错误在这里就抛出，一个账户都不发
    groups = {}
    for i, cfg in enumerate(configs):
        groups.setdefault(_site_of(cfg), []).append(i)
    results = [None] * len(configs)

    def work(indices):
        for i in indices:
            if on_start:
                on_start(i)
            try:
                result = gyqd.run_one(configs[i], client)
            except Exception as exc:  # noqa: BLE001 - run_one 自己兜底，这里防的是意外
                name = str(configs[i].get("name") or configs[i].get("base_url") or "未命名平台")
                result = gyqd.result_item(name, "failed", "签到执行异常：{0}".format(exc))
            results[i] = result
            if on_done:
                on_done(i, result)

    if groups:
        size = max(1, min(workers or CHECKIN_WORKERS, len(groups)))
        with ThreadPoolExecutor(max_workers=size) as pool:
            list(pool.map(work, groups.values()))
    return results


def test_single(config, proxy_url):
    """仅查钱包额度，作为「测试连接」，不执行签到。"""
    return gyqd.get_wallet(config, _build_client(proxy_url))


def serialize(item):
    """把 gyqd 结果字典转成前端友好的 JSON（含格式化后的额度字段）。"""
    label, color = gyqd.STATUS_STYLE.get(item.get("status"), (item.get("status"), "gray"))
    wallet = item.get("wallet") or {}
    return {
        "name": item.get("name"),
        "status": item.get("status"),
        "status_label": label,
        "color": color,
        "message": gyqd.result_note(item),
        "quota_awarded": gyqd.format_quota(item.get("quota")),
        "wallet_balance": gyqd.format_quota(wallet.get("quota")),
        "used_quota": gyqd.format_quota(wallet.get("used_quota")),
        "request_count": gyqd.format_count(wallet.get("request_count")),
        "wallet_status": item.get("wallet_status"),
    }


def summarize(results):
    """汇总统计，复用 gyqd 的合计格式化逻辑。"""
    return {
        "total": len(results),
        "signed": sum(1 for r in results if r.get("status") == "signed"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
        "disabled": sum(1 for r in results if r.get("status") == "disabled"),
        "failed": sum(1 for r in results if r.get("status") == "failed"),
        "quota_total": gyqd.format_quota_total([r.get("quota") for r in results]),
        "wallet_total": gyqd.format_quota_total([gyqd.wallet_value(r, "quota") for r in results]),
    }


# =========================
# 历史记录
# =========================

def _now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def server_clock(now=None):
    """服务器本地时间与时区：定时签到按它执行，页面拿来和浏览器所在时区比对。"""
    now = (now or datetime.datetime.now()).astimezone()
    offset = now.utcoffset() or datetime.timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    return {
        "now": now.strftime("%Y-%m-%d %H:%M:%S"),
        "offset_minutes": minutes,
        "utc_offset": "{0}{1:02d}:{2:02d}".format(sign, abs(minutes) // 60, abs(minutes) % 60),
        "tz": now.tzname() or "",
    }


def _today_str():
    return datetime.datetime.now().strftime("%Y-%m-%d")


def read_history():
    path = Path(HISTORY_FILE)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    return data if isinstance(data, list) else []


def _write_history_entry(entry):
    with _history_lock:
        data = read_history()
        data.insert(0, entry)
        data = data[:HISTORY_CAP]
        try:
            Path(HISTORY_FILE).parent.mkdir(parents=True, exist_ok=True)
            # 与 config.json 同样先写临时文件再替换：写到一半崩溃不会留下半截 JSON。
            _write_text_atomic(Path(HISTORY_FILE), json.dumps(data, ensure_ascii=False, indent=2))
        except OSError:
            pass  # 历史写失败不影响主流程。


def record_history(trigger, results=None, error=None):
    entry = {
        "time": _now_str(),
        "trigger": trigger,
        "summary": summarize(results) if results is not None else None,
        "results": [serialize(r) for r in results] if results is not None else [],
        "error": error,
    }
    _write_history_entry(entry)


# =========================
# 指标快照（持久化每组配置上一次获取到的额度数据）
# =========================

def metrics_key(config):
    """以 base_url|user_id 作为稳定键，独立于配置数组索引，增删改导入均不丢失。"""
    return "{0}|{1}".format(
        str(config.get("base_url") or "").strip(),
        str(config.get("user_id") or "").strip(),
    )


def read_metrics(strict=False):
    """展示可回退为空；写人工标记时必须能完整读回快照，不能覆盖读坏的原文件。"""
    try:
        data = json.loads(Path(METRICS_FILE).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("快照不是对象")
        return data
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        if strict:
            raise
        return {}


def update_metric(config, serialized, mark_signed=False, outcome=False):
    """从一次签到/测试结果提取四项指标，合并写入快照。

    - 钱包三项（余额/已用/请求数）：只要本次取到有效值就刷新。
    - 签到奖励：仅签到成功时有值，测试不产生；无有效值时保留旧值，不覆盖为 '-'。
    - mark_signed=True：额外记录今日已签到日期（last_checkin_date），供「待签到」统计；
      测试连接不传此参数，故不会把站点标记为已签到。
    - outcome=True：这是一次真正的签到结果（serialized 带 status / message），
      另记「最近一次签到」的状态、原因和时间，刷新页面后卡片仍能显示「失败 + 原因」。
      失败时只记这三项，不动指标与 updated_at，保留上一次的有效快照。
    """
    key = metrics_key(config)
    if not key.strip("|"):
        return
    failed = outcome and serialized.get("status") == "failed"
    with _metrics_lock:
        metrics = read_metrics()
        snap = dict(metrics.get(key) or {})
        now = _now_str()
        if not failed:
            for field in ("wallet_balance", "used_quota", "request_count"):
                value = serialized.get(field)
                if value not in (None, "", "-"):
                    snap[field] = value
            balance = serialized.get("wallet_balance")
            if balance not in (None, "", "-"):
                # 同一天只留最后一次；运行记录最多 50 条、回看不了几天，这里单独按天存 90 天。
                today = _today_str()
                daily = [d for d in snap.get("daily") or []
                         if isinstance(d, list) and len(d) == 2 and d[0] != today]
                daily.append([today, balance])
                snap["daily"] = daily[-METRIC_DAILY_KEEP:]
            awarded = serialized.get("quota_awarded")
            if awarded not in (None, "", "-"):
                snap["quota_awarded"] = awarded
            if mark_signed:
                snap["last_checkin_date"] = _today_str()
            snap["updated_at"] = now
        if outcome:
            snap["last_status"] = str(serialized.get("status") or "")
            snap["last_message"] = public_error(serialized.get("message") or "")[:300]
            snap["last_run_at"] = now
        metrics[key] = snap
        try:
            Path(METRICS_FILE).parent.mkdir(parents=True, exist_ok=True)
            _write_text_atomic(Path(METRICS_FILE), json.dumps(metrics, ensure_ascii=False, indent=2))
        except OSError:
            pass  # 指标写失败不影响主流程。


def record_outcomes(configs, results):
    """把一轮签到结果逐个账户写回快照：成功 / 已签刷新指标并记今日已签，失败只记状态与原因。

    禁用项不记（它根本没去签）。
    """
    for cfg, r in zip(configs, results):
        status = r.get("status")
        if status == "disabled":
            continue
        update_metric(cfg, serialize(r), mark_signed=status in ("signed", "skipped"), outcome=True)


# =========================
# 鉴权（仅管理操作）
# =========================

# 会话 Cookie：解锁成功后由服务端签发一个带有效期的 HMAC 令牌，写入 HttpOnly Cookie。
# 这样浏览器关闭再打开仍保持解锁，而浏览器端不保存任何明文管理密码。
SESSION_COOKIE = "gyqd_session"
SESSION_MAX_AGE = 30 * 24 * 3600  # 令牌有效期 30 天。
SESSION_SECRET_FILE = DATA_DIR / ".session_secret"

_secret_lock = threading.Lock()
_session_secret_cache = None


def _session_secret():
    """持久化的随机密钥；落盘失败时退回进程内随机值（仅表现为重启后需重新解锁）。"""
    global _session_secret_cache
    with _secret_lock:
        if _session_secret_cache:
            return _session_secret_cache
        try:
            if SESSION_SECRET_FILE.is_file():
                raw = SESSION_SECRET_FILE.read_text(encoding="utf-8").strip()
                if raw:
                    _session_secret_cache = raw
                    return raw
        except OSError:
            pass
        raw = secrets.token_hex(32)
        try:
            # O_EXCL 独占创建：多个 gunicorn worker 同时首启时只有一个写入成功，
            # 其余读回同一份密钥，避免各 worker 拿着不同密钥互相判定令牌无效。
            fd = os.open(str(SESSION_SECRET_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(raw)
        except FileExistsError:
            try:
                raw = SESSION_SECRET_FILE.read_text(encoding="utf-8").strip() or raw
            except OSError:
                pass
        except OSError:
            sys.stderr.write("[gyqd-web] 警告：会话密钥无法写入数据目录，服务重启后需重新解锁\n")
        _session_secret_cache = raw
        return raw


def _session_key():
    """签名密钥 = 持久随机密钥 + 当前管理密码；改密码即让全部旧会话立刻失效。"""
    return hashlib.sha256((_session_secret() + "|" + ADMIN_PASSWORD).encode("utf-8")).digest()


def _issue_session_token(max_age=SESSION_MAX_AGE):
    exp = str(int(time.time()) + max_age)
    return exp + "." + hmac.new(_session_key(), exp.encode("utf-8"), hashlib.sha256).hexdigest()


def _session_token_exp(token):
    """有效令牌的到期时间戳；无效 / 过期返回 0。"""
    exp, sep, sig = str(token or "").partition(".")
    if not sep or not exp.isdigit():
        return 0
    expected = hmac.new(_session_key(), exp.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return 0
    return int(exp) if int(exp) > time.time() else 0


def _session_token_ok(token):
    return bool(_session_token_exp(token))


# 滑动续期：起始页每天都会打开，固定 30 天到期的话，每个浏览器每月都要被踢出来重输一次密码。
# 已登录的人打开首页（GET /api/configs）时，令牌签发超过一天就换一张新的 30 天令牌——
# 于是只有 30 天没打开过才需要重新解锁。改管理密码仍然让全部旧令牌立刻失效。
SESSION_RENEW_AFTER = 24 * 3600


def _maybe_renew_session(resp):
    if not ADMIN_PASSWORD:
        return resp
    exp = _session_token_exp(request.cookies.get(SESSION_COOKIE, ""))
    if exp and exp - time.time() < SESSION_MAX_AGE - SESSION_RENEW_AFTER:
        _set_session_cookie(resp)
    return resp


def _request_is_https():
    """反代（nginx）转发的是明文 http，真实协议看 X-Forwarded-Proto。"""
    proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    return proto == "https" if proto else bool(request.is_secure)


def _set_session_cookie(resp, max_age=SESSION_MAX_AGE):
    # HttpOnly：JS 读不到，避免 XSS 直接窃取；SameSite=Lax：阻断跨站写操作携带该 Cookie（CSRF）。
    resp.set_cookie(
        SESSION_COOKIE,
        _issue_session_token(max_age),
        max_age=max_age,
        path="/",
        httponly=True,
        samesite="Lax",
        secure=_request_is_https(),
    )
    return resp


def _clear_session_cookie(resp):
    resp.set_cookie(
        SESSION_COOKIE,
        "",
        max_age=0,
        path="/",
        httponly=True,
        samesite="Lax",
        secure=_request_is_https(),
    )
    return resp


def _lockout_wait():
    """本请求进来时是否处于锁定（秒数，0 = 没锁）。同一请求里只算一次：
    本请求自己猜错记下的那一笔不该让它自己从 403 变成 429，第 N+1 次才锁。"""
    wait = getattr(g, "_admin_lockout_wait", None)
    if wait is None:
        wait = g._admin_lockout_wait = login_retry_after()
    return wait


def _header_password_ok():
    """请求头里的管理密码对不对。没带头回 None。

    每个接口（含开放的 /api/configs、/vault/open、/monitor/open、/gateway/open）都经这里核对密码头，所以：
    - 猜错一律计入失败次数（同一个请求只计一次，结论记在 g 上）；
    - 锁定期间连对的也不认——否则锁定只挡住了 /api/auth，别处照样能「错回 429、对回 200」地一直试。
    已解锁浏览器靠 Cookie，不走这里，锁定期间照常使用。
    """
    header = request.headers.get("X-Admin-Password", "")
    if not header:
        return None
    cached = getattr(g, "_admin_header_ok", None)
    if cached is not None:
        return cached
    if _lockout_wait():
        ok = False
    else:
        # 按字节比较：请求头里有非 ASCII 字符时，str 版 compare_digest 会抛 TypeError（变成 500）。
        ok = hmac.compare_digest(header.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8"))
        if not ok:
            record_login_failure()
    g._admin_header_ok = ok
    return ok


def admin_ok():
    """管理鉴权：持有有效会话 Cookie，或请求头带管理密码（兼容命令行脚本）。未设密码则完全放行。"""
    if not ADMIN_PASSWORD:
        return True
    if _session_token_ok(request.cookies.get(SESSION_COOKIE, "")):
        return True
    return bool(_header_password_ok())


# =========================
# AI 聊天：把自己的 HaloWebUI 嵌进「AI 聊天」标签页
# =========================
#
# 方向：本站是外层页面，HaloWebUI 在 iframe 里（上一版反过来——HaloWebUI 嵌本站——已整体撤掉，
# 连同 /embed/enter 与 /api/embed/handshake）。
#
#   1. HUB_CHAT_URL = HaloWebUI 的完整源（协议 + 主机 + 端口）。页面 CSP 的 frame-src 只为它放开；
#      对面要在自己的 frame-ancestors 里写上本站的源（HaloWebUI 的 HUB_URL），否则浏览器拒绝渲染。
#      留空 = 没有这个标签页。入口和地址都只给已解锁的人（私密模式下未解锁什么都拿不到）。
#
#   2. 免登录（可选）：本站管理员已解锁 = HaloWebUI 已登录。两个站不同主机，Cookie 互相读不到，
#      靠一张签名票据过桥。部署时现场生成一个随机密钥，分别放进两边的环境变量
#      HUB_TRUSTED_EMBED_ADMIN_SECRET（同名）；它绝不入库、不进前端、不出现在任何 URL 里。
#      已解锁的管理员打开标签页时，POST /api/chat/ticket 签一张：
#
#          v2.<用途>.<过期时间戳>.<nonce>.<签发方源>.<接收方源>.<HMAC-SHA256 十六进制>
#
#      两个源是 base64url；用途 chat = 换取会话，probe = 只验证两边密钥一致（握手用，换不到任何东西）。
#      iframe 指向 <HUB_CHAT_URL>/auth#hub_ticket=<票据>——放在 # 后面，不进任何服务器日志，也不进 Referer。
#      HaloWebUI 验签、验用途、验有效期、验签发方 = 它配置的 Hub、验接收方 = 浏览器填的 Origin、
#      验 nonce 没用过，全部通过才签发它自己的（短期）会话。票据 60 秒、一次性。
#
# 这条通道把「本站的管理密码」变成了「HaloWebUI 管理员」的钥匙，所以比解锁本身多三道闸：
#   - 没设管理密码（= 人人都是管理员）时绝不签票；
#   - 管理密码短于 MIN_ADMIN_PASSWORD_LEN 时不签；
#   - 管理密码曾以明文出现在本仓库的公开历史里时不签——那个密码等于人尽皆知，换掉之前
#     它只配打开本站，不配替 HaloWebUI 开门。标签页照常可用，只是要在框里自己登录 HaloWebUI。
CHAT_SECRET = os.environ.get("HUB_TRUSTED_EMBED_ADMIN_SECRET", "").strip()
CHAT_SECRET_MIN_LEN = 32           # 少于 32 个字符一律视为没配：宁可功能不生效，也不接受一个能被猜出来的密钥
CHAT_TICKET_TTL = 60               # 秒。HaloWebUI 最长只认 120 秒
CHAT_TICKET_VERSION = "v2"
CHAT_PURPOSE_ENTER = "chat"
CHAT_PURPOSE_PROBE = "probe"
CHAT_HANDSHAKE_TIMEOUT = 5
CHAT_HANDSHAKE_RETRY = 60          # 没成功的握手，管理员打开标签页时重试，最多这么频繁（秒）
CHAT_HANDSHAKE_REFRESH = 600       # 成功的握手隔这么久在后台重做一次，对面改了白名单不用重启这边

# 曾以明文出现在本仓库公开历史里的管理密码（SHA-256）。明文早就在历史里，这里不增加任何信息。
_PUBLICLY_KNOWN_PASSWORD_SHA256 = frozenset({
    "e3999bc2c4bdbbf9a306d7292e1540fa6c5a1bc38197617c936eb987d794ab52",
})

# 完整的源：https 任意主机，http 只放行回环地址（本机调试）。不接受通配符、路径、裸域名、账号密码。
_ORIGIN_RE = re.compile(
    r"^(?:https://(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    r"|http://(?:localhost|127\.0\.0\.1))(?::[0-9]{1,5})?$"
)


def _clean_origin(value):
    """「协议://主机[:端口]」的小写形式；不是这个形状就回空串。"""
    origin = str(value or "").strip().rstrip("/").lower()
    if not origin or len(origin) > 300 or not _ORIGIN_RE.match(origin):
        return ""
    return origin


def _parse_chat_url(raw):
    if not str(raw or "").strip():
        return ""
    origin = _clean_origin(raw)
    if not origin:
        sys.stderr.write("[gyqd-web] 警告：HUB_CHAT_URL 不是完整的源（形如 https://host:port，"
                         "不带路径、不支持通配符），已忽略，「AI 聊天」标签页不会出现\n")
    return origin


CHAT_URL = _parse_chat_url(os.environ.get("HUB_CHAT_URL", ""))

# 从本站送过去的问题用哪个模型（可选）。只作用于「带着一个问题跳过去」这一条路径：
# 地址里多一个 models=<模型>，HaloWebUI 的落地页认这个参数（Chat.svelte 读 ?models=，逗号分隔）。
# 不带问题地打开「AI 聊天」标签页时不加，所以对面的默认模型、新建对话、别的入口一概不受影响。
#
# 默认 gpt-chat：从这里问的是一句话的问题，要的是马上回一段话；HaloWebUI 那边的默认模型
# 可能是一个跑长任务的 agent（hermes-agent），并不适合这种一问一答。留空 = 不加这个参数，
# 用对面的默认模型。写完整的连接限定 id（modelref::…::gpt-chat）最稳；写裸名字要求对面
# 只有一个同名模型，否则它会判成「不知道是哪一个」，反而问不出去。
CHAT_MODEL_MAX = 200


def _parse_chat_model(raw):
    """地址里 models= 的值。去掉空白与控制字符；洗完为空或超长 = 不加这个参数。

    值到了地址里是整体百分号编码的，拆不散地址；这里只挡「明显不是一个模型名」的输入。
    """
    text = re.sub(r"[\x00-\x20\x7f]", "", str(raw or ""))
    if len(text) > CHAT_MODEL_MAX:
        sys.stderr.write("[gyqd-web] 警告：HUB_CHAT_MODEL 超过 {0} 个字符，已忽略；"
                         "从本站问过去的问题将使用 HaloWebUI 的默认模型\n".format(CHAT_MODEL_MAX))
        return ""
    return text


CHAT_MODEL = _parse_chat_model(os.environ.get("HUB_CHAT_MODEL", "gpt-chat"))
# 「点选改界面」的需求交给哪个模型：要能派发 /officlaude 这类命令的那个 agent，普通聊天模型只会把它当一句话回答。
# 留空 = 没有这个功能。对面只把文字填进输入框，发不发仍由人点（见 static/design-pick.js）。
DESIGN_MODEL = _parse_chat_model(os.environ.get("HUB_DESIGN_MODEL", "hermes-agent"))

# 本站对外的源，写进票据的「签发方」。通常不用配：直接取浏览器请求里的 Origin。
# 反代改写了 Host / 协议、取出来不对时才需要显式写。
PUBLIC_ORIGIN = _clean_origin(os.environ.get("HUB_PUBLIC_ORIGIN", ""))

if CHAT_SECRET and len(CHAT_SECRET) < CHAT_SECRET_MIN_LEN:
    sys.stderr.write("[gyqd-web] 警告：HUB_TRUSTED_EMBED_ADMIN_SECRET 少于 {0} 个字符，已忽略；"
                     "请用 python3 -c \"import secrets; print(secrets.token_hex(32))\" 重新生成\n"
                     .format(CHAT_SECRET_MIN_LEN))

_chat_lock = threading.Lock()
# 最近一次握手的结论；不含任何密钥材料。ok：True 对面认我们的票 / False 明确不认 / None 不知道（多半是从这台机器连不上）。
_chat_handshake = {"ok": None, "reason": "not_run", "checked_at": None, "frame_ancestors": None, "running": False}


def chat_enabled():
    return bool(CHAT_URL)


def _admin_password_blocker():
    """本站的管理密码配不配替别的站开门（AI 聊天、笔记两座桥共用）。配 → 空串；不配 → 一个词的原因。"""
    if not ADMIN_PASSWORD:
        return "no_password"          # 没有管理密码 = 任何访客都算「管理员」，绝不能替他们开别人的门
    if hashlib.sha256(ADMIN_PASSWORD.encode("utf-8")).hexdigest() in _PUBLICLY_KNOWN_PASSWORD_SHA256:
        return "password_public"
    if len(ADMIN_PASSWORD) < MIN_ADMIN_PASSWORD_LEN:
        return "password_short"
    return ""


def chat_sso_blocker():
    """现在能不能替管理员签 HaloWebUI 的票。能 → 空串；不能 → 一个词的原因（页面据此给出提示）。"""
    if not chat_enabled():
        return "chat_off"
    if len(CHAT_SECRET) < CHAT_SECRET_MIN_LEN:
        return "secret_unset"
    return _admin_password_blocker()


def _chat_key():
    # 加前缀派生：同一个密钥即便被别处拿去做 HMAC，也签不出对面认的票据。
    # 前缀与已撤掉的反方向（hub-embed-admin|）不同，那个方向的旧票据在这里一文不值。
    return hashlib.sha256(("hub-chat-admin|" + CHAT_SECRET).encode("utf-8")).digest()


def _b64_origin(origin):
    return base64.urlsafe_b64encode(origin.encode("utf-8")).decode("ascii").rstrip("=")


def _sign_ticket(key, purpose, issuer, audience, ttl, now):
    exp = str(int(now if now is not None else time.time()) + int(ttl))
    message = ".".join((CHAT_TICKET_VERSION, purpose, exp, secrets.token_urlsafe(18),
                        _b64_origin(issuer), _b64_origin(audience)))
    return message + "." + hmac.new(key, message.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_chat_ticket(purpose, issuer, audience, ttl=CHAT_TICKET_TTL, now=None):
    """签一张票据。调用方负责确认「现在可以签」（chat_sso_blocker）。"""
    return _sign_ticket(_chat_key(), purpose, issuer, audience, ttl, now)


# ---- 带着一个问题进聊天 ----
#
# HaloWebUI 的 /auth 认 ?redirect=（它那边只许站内路径），落地页的 Chat.svelte 认 ?q= 且
# 拿到就自动发出去。所以「发送到 AI 聊天」不用对面改一行代码，地址长这样：
#
#     <CHAT_URL>/auth?redirect=<「/?q=<问题>[&models=<模型>]」整体编码>#hub_ticket=<票据>
#
# 问题被编码两次（先当 q 的值，再当 redirect 的值），所以 & # % + 和中文都不会把地址拆散。
# 代价是长度：一个汉字编码两次要 15 个字符。因此下面按「编码后的长度」限长，
# 而不是按字数——按字数算出来的上限对中文和英文会差一个数量级。
CHAT_PROMPT_MAX = 4000   # 编码前先砍到这么多字；真正的闸门是下面两条
CHAT_URL_MAX = 6000      # 整条地址的上限。nginx 默认只给请求行 8KB，这里留足余量
# redirect 解码之后那一段（「/?q=…&models=…」）的上限。对面 safeRedirectPath() 的
# MAX_REDIRECT_LENGTH 就是 2048，**超了不是截断而是整条丢掉、跳回首页**——问题一个字都到不了。
# 两条闸门里先撞上哪条都要截断：中文问题撞的几乎总是这一条（一个汉字在这里只算 9 个字符，
# 所以它比 CHAT_URL_MAX 先到）。
CHAT_REDIRECT_MAX = 2048


def clean_chat_prompt(value):
    """送进聊天的问题：保留换行，去掉其余控制字符，掐掉首尾空白并限长。"""
    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:CHAT_PROMPT_MAX]


# 框里的 HaloWebUI 会话过期后请本站重新登录时，落回它刚才停着的那个对话（见 /api/chat/ticket 的 back）。
# 只认 /c/<对话 id>：不带查询串——「/?q=」会把那句问题再发一遍。
# id 里可能有下划线：从 TG / QQ 导入的对话沿用会话 id（20261205_123456_abcd1234）。
CHAT_BACK_RE = re.compile(r"/c/[A-Za-z0-9_-]{1,64}")


def clean_chat_back(value):
    return value if isinstance(value, str) and CHAT_BACK_RE.fullmatch(value) else ""


def chat_target_url(base, prompt="", ticket="", model="", back=""):
    """iframe / 新标签页要打开的地址。返回 (地址, 真正带过去的问题, 是否被截断)。

    没有问题时保持老行为：有票据就 /auth#hub_ticket=…，没有就首页——**也不带 models=**。
    「打开聊天标签页」用的仍是 HaloWebUI 自己的默认模型，这边一个字都不改它。
    back（已过 clean_chat_back 的 /c/<id>）：登录后落到那个对话，而不是首页；带问题时不用它。

    有问题时才在落地地址后面挂 models=<model>（model 为空就不挂）：从这里问出去的是
    一句话的问题，要的是马上回一段话，不该落到对面那个跑长任务的默认 agent 上。

    放不下时截断到放得下为止，并在末尾留一个省略号——宁可少带几个字，
    也不发一个会被对面整条丢掉、或被反代截成半截的地址。
    """
    fragment = ("#hub_ticket=" + ticket) if ticket else ""
    plain = (base + "/auth" + fragment) if ticket else (base + "/")
    tail = ("&models=" + quote(model, safe="")) if model else ""

    def landing(text):                    # redirect 解码之后对面看到的那一段
        return "/?q=" + quote(text, safe="") + tail

    def build(text):
        return base + "/auth?redirect=" + quote(landing(text), safe="") + fragment

    def fits(text):                       # 两条闸门都要过
        return len(build(text)) <= CHAT_URL_MAX and len(landing(text)) <= CHAT_REDIRECT_MAX

    if not prompt:
        if back:
            return (base + "/auth?redirect=" + quote(back, safe="") + fragment) if ticket else (base + back), "", False
        return plain, "", False
    if fits(prompt):
        return build(prompt), prompt, False
    low, high = 0, len(prompt)
    while low < high:                     # 最长的、放得下的前缀
        mid = (low + high + 1) // 2
        if fits(prompt[:mid] + "\u2026"):
            low = mid
        else:
            high = mid - 1
    if not low:
        return plain, "", True            # 域名 / 模型名长到连一个字都放不下：宁可不带问题
    text = prompt[:low] + "\u2026"
    return build(text), text, True


def request_public_origin():
    """本站在浏览器眼里的源。优先显式配置，其次浏览器自己填的 Origin（页面脚本改不了），最后按反代头拼。"""
    if PUBLIC_ORIGIN:
        return PUBLIC_ORIGIN
    origin = _clean_origin(request.headers.get("Origin", ""))
    if origin:
        return origin
    scheme = "https" if _request_is_https() else "http"
    return _clean_origin(scheme + "://" + request.host)


def chat_handshake_state():
    with _chat_lock:
        return {k: _chat_handshake[k] for k in ("ok", "reason", "checked_at", "frame_ancestors")}


def _record_chat_handshake(ok, reason, frame_ancestors=None):
    with _chat_lock:
        _chat_handshake.update(ok=ok, reason=reason, checked_at=int(time.time()),
                               frame_ancestors=frame_ancestors, running=False)


def run_chat_handshake(issuer):
    """问一声 HaloWebUI：我们签的票你认不认。只做诊断，从不抛异常，也换不到任何东西。"""
    try:
        body = json.dumps({"ticket": issue_chat_ticket(CHAT_PURPOSE_PROBE, issuer, CHAT_URL)}).encode("utf-8")
        req = urllib.request.Request(CHAT_URL + "/api/v1/hub/handshake", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        status, payload = 0, {}
        try:
            with urllib.request.build_opener().open(req, timeout=CHAT_HANDSHAKE_TIMEOUT) as resp:
                status, raw = resp.status, resp.read(65536)
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read(65536)
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            payload = {}
        payload = payload if isinstance(payload, dict) else {}
        if status == 200 and payload.get("ok") is True:
            ancestors = payload.get("frame_ancestors")
            ancestors = [str(a)[:300] for a in ancestors[:16]] if isinstance(ancestors, list) else None
            if payload.get("session_user_ready") is False:
                _record_chat_handshake(False, "no_session_user", ancestors)
            else:
                _record_chat_handshake(True, "ok", ancestors)
        elif status == 404:
            _record_chat_handshake(False, "peer_not_configured")   # 对面没配密钥，或还是旧版本
        elif status == 401:
            detail = payload.get("detail") if isinstance(payload.get("detail"), dict) else {}
            # 对面回的原因会进日志和页面：只留小写字母和下划线。
            reason = re.sub(r"[^a-z_]", "", str(detail.get("reason") or "").lower())[:32] or "rejected"
            _record_chat_handshake(False, "secret_mismatch" if reason == "signature" else reason)
        elif status == 429:
            _record_chat_handshake(None, "throttled")
        else:
            _record_chat_handshake(None, "http_{0}".format(status))
    except Exception as exc:  # noqa: BLE001 - 连不上不算错：管理员的浏览器是自己直连 HaloWebUI 的。
        _record_chat_handshake(None, "unreachable")
        sys.stderr.write("[gyqd-web] AI 聊天握手：连不上 {0}（{1}）\n".format(CHAT_URL, type(exc).__name__))
        return
    state = chat_handshake_state()
    if state["ok"] is not True:
        sys.stderr.write("[gyqd-web] AI 聊天握手未通过：{0}\n".format(state["reason"]))


def ensure_chat_handshake(issuer):
    """需要时在后台（重新）握一次手，立刻返回当前结论——签票从不等它。"""
    if chat_sso_blocker() or not issuer:
        return chat_handshake_state()
    now = time.time()
    with _chat_lock:
        checked = _chat_handshake["checked_at"]
        age = None if checked is None else now - checked
        due = age is None or age >= (CHAT_HANDSHAKE_REFRESH if _chat_handshake["ok"] is True else CHAT_HANDSHAKE_RETRY)
        start = due and not _chat_handshake["running"]
        if start:
            _chat_handshake["running"] = True
    if start:
        threading.Thread(target=run_chat_handshake, args=(issuer,), name="gyqd-chat-handshake", daemon=True).start()
    return chat_handshake_state()


def start_chat_handshake():
    """启动握手：配了 HUB_PUBLIC_ORIGIN 才知道自己对外叫什么，才能在没有请求的时候就握手；
    没配就等第一个管理员打开标签页时再握（那时从请求里取）。"""
    if PUBLIC_ORIGIN:
        ensure_chat_handshake(PUBLIC_ORIGIN)


# =========================
# 笔记（WebObsidian）
# =========================
#
# 单向、窄通道：本站往 Vault 里写「速记」和一篇待办镜像，并替已解锁的管理员搜笔记。
# 走的是 WebObsidian 自带的 Agent API（/api/v1，API key + scope + 每 key 限流），
# 不是 iframe——WebObsidian 的 helmet 把 frame-ancestors 设成了 'none'，嵌不进来。
#
#   HUB_VAULT_URL       WebObsidian 的完整源（https://host:port）。留空 = 整个功能不存在。
#   HUB_VAULT_API_KEY   那边「设置 → API Keys」生成的 key。只进请求头，不入库、不下发前端、不进地址。
#   HUB_VAULT_INBOX     收件箱文件夹，默认「收件箱」。本站**只**往这个文件夹底下写。
#   HUB_VAULT_TIMEOUT   出站超时秒数，默认 5。跨机一次冷调用约 0.6 秒，gunicorn 只有 8 个线程，
#                       所以宁可超时也不能挂住一个工作线程。
#   HUB_VAULT_TODO_MIRROR  置 1 时，待办每次变动都在后台重写一遍镜像（默认不写；key 要有 read + write）。
#
# 为什么写入只许一个文件夹：给本站一把 write key 就等于「攻破本站的管理密码 = 能写整个 Vault」。
# 路径由后端自己拼（日期 / 固定文件名），前端连参数都递不进来；vault_writable_path() 是最后一道闸。
# 部署前请先在 WebObsidian 打开 git 的自动提交，否则误写没有版本可回滚。
VAULT_API_KEY = os.environ.get("HUB_VAULT_API_KEY", "").strip()
VAULT_TODO_NOTE = "待办.md"      # 收件箱里的镜像文件名，写死在代码里
VAULT_CAPTURE_MAX = 4000         # 一条速记的字数上限
VAULT_SEARCH_LIMIT = 8           # 一次最多回几条搜索结果
VAULT_RESPONSE_MAX = 256 * 1024  # 读这么多字节就够了，别把整个 Vault 拉进内存
VAULT_PATH_MAX = 400

# 一段路径：不许有斜杠、反斜杠和控制字符，也不许太长。
_VAULT_SEGMENT_RE = re.compile(r"^[^\x00-\x1f\x7f/\\]{1,80}$")
# 速记的来源：只认这张表里的词，别的一律不写进笔记（来源是要出现在正文里的）。
_VAULT_SOURCES = {
    "memo": "便签", "todo": "待办", "link": "收藏",
    "search": "搜索", "chat": "AI 聊天", "note": "随手记",
}
_VAULT_ERRORS = {
    0: "连不上笔记服务（WebObsidian）。",
    401: "笔记服务不认这把 API key（检查 HUB_VAULT_API_KEY）。",
    403: "这把 API key 缺少所需的 scope（速记要 write，待办镜像要 read + write，搜要 search）。",
    404: "笔记服务没有这个接口（版本太旧？）。",
    429: "笔记服务正在限流，稍后再试。",
}


def _parse_vault_url(raw):
    if not str(raw or "").strip():
        return ""
    origin = _clean_origin(raw)
    if not origin:
        sys.stderr.write("[gyqd-web] 警告：HUB_VAULT_URL 不是完整的源"
                         "（形如 https://host:port），已忽略，笔记功能不会出现\n")
    return origin


def _parse_vault_folder(raw):
    """收件箱文件夹：一段或多段，每段都不许是 . / .. / 以点开头 / 带斜杠或控制字符。"""
    folder = str(raw or "").strip().replace("\\", "/").strip("/")
    if not folder or len(folder) > 120:
        return ""
    parts = folder.split("/")
    if any(not _VAULT_SEGMENT_RE.match(p) or p.startswith(".") for p in parts):
        sys.stderr.write("[gyqd-web] 警告：HUB_VAULT_INBOX 不是一个干净的"
                         "文件夹名，已忽略\n")
        return ""
    return "/".join(parts)


def _parse_vault_timeout(raw):
    try:
        return max(1.0, min(float(str(raw or "5").strip() or "5"), 15.0))
    except ValueError:
        return 5.0


VAULT_URL = _parse_vault_url(os.environ.get("HUB_VAULT_URL", ""))
VAULT_INBOX = _parse_vault_folder(os.environ.get("HUB_VAULT_INBOX", "收件箱"))
VAULT_TIMEOUT = _parse_vault_timeout(os.environ.get("HUB_VAULT_TIMEOUT", "5"))
VAULT_TODO_MIRROR = os.environ.get("HUB_VAULT_TODO_MIRROR", "").strip().lower() in ("1", "true", "yes", "on")


def vault_enabled():
    return bool(VAULT_URL and VAULT_API_KEY and VAULT_INBOX)


# ---- 「笔记」标签页：把 WebObsidian 整个嵌进来，并替已解锁的管理员登录（可选）----
#
# 与「AI 聊天」同一种票据（v2.<用途>.<过期>.<nonce>.<签发方源>.<接收方源>.<HMAC>，60 秒、一次性），三处不同：
#   1. 票据不经过页面脚本，也不进任何地址：框先打开本站自己的 /vault/open，后端在这一页里渲染一个
#      自动提交的表单，把票据放在隐藏字段里 POST 给 <HUB_VAULT_URL>/auth/hub/sso。对面验
#      Origin = 本站、签名、用途、有效期、签发方 = 它配置的本站、接收方 = 它自己、nonce 没用过，
#      全部通过才给它自己的 httpOnly 会话 Cookie（默认 12 小时），再 303 跳到要去的页面。
#   2. 另起一把密钥：HUB_VAULT_EMBED_SECRET（对面 WEBOBSIDIAN_HUB_EMBED_SECRET 填同一个值），
#      派生前缀 hub-vault-admin|。与 HaloWebUI 那把互不通用：哪边泄露都不连累另一边。
#   3. 锁定本站时，页面顺手请对面结束「由本站登录的」会话（POST <HUB_VAULT_URL>/auth/hub/logout）。
#
# 没配密钥 = 没有这个标签页：WebObsidian 前面的 nginx 还有 Basic Auth，浏览器不会在跨源框里弹那个框，
# 不能替你登录的话框里只会是一片空白。管理密码不合格（没设 / 太短 / 曾公开）时同样绝不签票。
VAULT_EMBED_SECRET = os.environ.get("HUB_VAULT_EMBED_SECRET", "").strip()
VAULT_TICKET_PURPOSE = "vault"
VAULT_RETURN_MAX = 1024

if VAULT_EMBED_SECRET and len(VAULT_EMBED_SECRET) < CHAT_SECRET_MIN_LEN:
    sys.stderr.write("[gyqd-web] 警告：HUB_VAULT_EMBED_SECRET 少于 {0} 个字符，已忽略；"
                     "请用 python3 -c \"import secrets; print(secrets.token_hex(32))\" 重新生成\n"
                     .format(CHAT_SECRET_MIN_LEN))


def vault_embed_enabled():
    """有没有「笔记」标签页。配了地址和密钥就有；密钥不合格时标签页照样在，框里说明原因。"""
    return bool(VAULT_URL and VAULT_EMBED_SECRET)


def vault_sso_blocker():
    """现在能不能替管理员登录 WebObsidian。能 → 空串；不能 → 一个词的原因。"""
    if not vault_embed_enabled():
        return "vault_off"
    if len(VAULT_EMBED_SECRET) < CHAT_SECRET_MIN_LEN:
        return "secret_unset"
    return _admin_password_blocker()


def _vault_key():
    return hashlib.sha256(("hub-vault-admin|" + VAULT_EMBED_SECRET).encode("utf-8")).digest()


def issue_vault_ticket(issuer, audience, ttl=CHAT_TICKET_TTL, now=None):
    """签一张登录 WebObsidian 的票。调用方负责确认「现在可以签」（vault_sso_blocker）。"""
    return _sign_ticket(_vault_key(), VAULT_TICKET_PURPOSE, issuer, audience, ttl, now)


# ---- 「监控」标签页：把 CF-Server-Monitor 整个嵌进来，并替已解锁的管理员登录（可选）----
#
# 与「笔记」同一种票据和同一条路（/monitor/open 的隐藏表单 POST 给 <HUB_MONITOR_URL>/auth/hub/sso），另起一把密钥：
#   HUB_MONITOR_EMBED_SECRET（Worker 的 HUB_MONITOR_EMBED_SECRET 填同一个值），派生前缀 hub-monitor-admin|。
# 那边给的是完整管理员会话（12 小时）。它只有这一种登录身份，这也是管理密码不合格时绝不签票的原因。
MONITOR_URL = _clean_origin(os.environ.get("HUB_MONITOR_URL", "")) if os.environ.get("HUB_MONITOR_URL", "").strip() else ""
MONITOR_EMBED_SECRET = os.environ.get("HUB_MONITOR_EMBED_SECRET", "").strip()
MONITOR_TICKET_PURPOSE = "monitor"

if os.environ.get("HUB_MONITOR_URL", "").strip() and not MONITOR_URL:
    sys.stderr.write("[gyqd-web] 警告：HUB_MONITOR_URL 不是完整的源（形如 https://host:port），"
                     "已忽略，监控标签页不会出现\n")
if MONITOR_EMBED_SECRET and len(MONITOR_EMBED_SECRET) < CHAT_SECRET_MIN_LEN:
    sys.stderr.write("[gyqd-web] 警告：HUB_MONITOR_EMBED_SECRET 少于 {0} 个字符，已忽略；"
                     "请用 python3 -c \"import secrets; print(secrets.token_hex(32))\" 重新生成\n"
                     .format(CHAT_SECRET_MIN_LEN))


def monitor_embed_enabled():
    """有没有「监控」标签页。配了地址和密钥就有；密钥不合格时标签页照样在，框里说明原因。"""
    return bool(MONITOR_URL and MONITOR_EMBED_SECRET)


def monitor_sso_blocker():
    """现在能不能替管理员登录监控站。能 → 空串；不能 → 一个词的原因。"""
    if not monitor_embed_enabled():
        return "monitor_off"
    if len(MONITOR_EMBED_SECRET) < CHAT_SECRET_MIN_LEN:
        return "secret_unset"
    return _admin_password_blocker()


def _monitor_key():
    return hashlib.sha256(("hub-monitor-admin|" + MONITOR_EMBED_SECRET).encode("utf-8")).digest()


def issue_monitor_ticket(issuer, audience, ttl=CHAT_TICKET_TTL, now=None):
    """签一张登录监控站的票。调用方负责确认「现在可以签」（monitor_sso_blocker）。"""
    return _sign_ticket(_monitor_key(), MONITOR_TICKET_PURPOSE, issuer, audience, ttl, now)


def public_monitor_embed():
    """/api/configs 里「监控」标签页那一段：地址 + 能不能免登录。没有任何凭据。"""
    blocker = monitor_sso_blocker()
    return {"url": MONITOR_URL, "sso": not blocker, "reason": blocker}


# ---- 「网关」标签页：把自研 LLM 网关（llm-gateway）的管理页整个嵌进来，并替已解锁的管理员登录（可选）----
#
# 与「监控」同一种票据和同一条路（/gateway/open 的隐藏表单 POST 给 <HUB_GATEWAY_URL>/auth/hub/sso，
# 字段 ticket + to，to 固定 /admin/），另起一把密钥：HUB_GATEWAY_EMBED_SECRET（网关那边填同一个值），
# 派生前缀 hub-gateway-admin|。网关管理页能改上游、密钥和路由，管理密码不合格时同样绝不签票。
# 主题挂在表单地址的 # 上（hub_theme=dark / light，星核场景下是 starcore / starcore-light），同「笔记」。
GATEWAY_URL = _clean_origin(os.environ.get("HUB_GATEWAY_URL", "")) if os.environ.get("HUB_GATEWAY_URL", "").strip() else ""
GATEWAY_EMBED_SECRET = os.environ.get("HUB_GATEWAY_EMBED_SECRET", "").strip()
GATEWAY_TICKET_PURPOSE = "gateway"
GATEWAY_LANDING = "/admin/"   # 登录后落在哪一页：固定是网关的管理页

if os.environ.get("HUB_GATEWAY_URL", "").strip() and not GATEWAY_URL:
    sys.stderr.write("[gyqd-web] 警告：HUB_GATEWAY_URL 不是完整的源（形如 https://host:port），"
                     "已忽略，网关标签页不会出现\n")
if GATEWAY_EMBED_SECRET and len(GATEWAY_EMBED_SECRET) < CHAT_SECRET_MIN_LEN:
    sys.stderr.write("[gyqd-web] 警告：HUB_GATEWAY_EMBED_SECRET 少于 {0} 个字符，已忽略；"
                     "请用 python3 -c \"import secrets; print(secrets.token_hex(32))\" 重新生成\n"
                     .format(CHAT_SECRET_MIN_LEN))


def gateway_embed_enabled():
    """有没有「网关」标签页。配了地址和密钥就有；密钥不合格时标签页照样在，框里说明原因。"""
    return bool(GATEWAY_URL and GATEWAY_EMBED_SECRET)


def gateway_sso_blocker():
    """现在能不能替管理员登录网关管理页。能 → 空串；不能 → 一个词的原因。"""
    if not gateway_embed_enabled():
        return "gateway_off"
    if len(GATEWAY_EMBED_SECRET) < CHAT_SECRET_MIN_LEN:
        return "secret_unset"
    return _admin_password_blocker()


def _gateway_key():
    return hashlib.sha256(("hub-gateway-admin|" + GATEWAY_EMBED_SECRET).encode("utf-8")).digest()


def issue_gateway_ticket(issuer, audience, ttl=CHAT_TICKET_TTL, now=None):
    """签一张登录网关管理页的票。调用方负责确认「现在可以签」（gateway_sso_blocker）。"""
    return _sign_ticket(_gateway_key(), GATEWAY_TICKET_PURPOSE, issuer, audience, ttl, now)


def public_gateway_embed():
    """/api/configs 里「网关」标签页那一段：地址 + 能不能免登录。没有任何凭据。"""
    blocker = gateway_sso_blocker()
    return {"url": GATEWAY_URL, "sso": not blocker, "reason": blocker}


def public_vault_embed():
    """/api/configs 里「笔记」标签页那一段：地址 + 能不能免登录 + 不能时的原因。没有任何凭据。"""
    blocker = vault_sso_blocker()
    return {"url": VAULT_URL, "sso": not blocker, "reason": blocker, "hint": _VAULT_SSO_HINTS.get(blocker, "")}


def clean_vault_return(value):
    """登录后落在 WebObsidian 的哪一页：只许它站内的路径（如 /note/…），别的一律回首页。对面还会再验一遍。"""
    text = str(value or "").strip()
    if (not text.startswith("/") or text.startswith("//") or "\\" in text
            or len(text) > VAULT_RETURN_MAX or re.search(r"[\x00-\x1f\x7f]", text)):
        return "/"
    return text


def clean_vault_path(value):
    """任意一篇笔记的 Vault 相对路径（搜索结果走这里）。不合法回空串。

    不许穿越、不许绝对路径、不许点开头的目录（.git / .trash / .obsidian）。
    """
    if not isinstance(value, str):
        return ""
    text = value.strip().replace("\\", "/").lstrip("/")
    if not text or len(text) > VAULT_PATH_MAX:
        return ""
    parts = text.split("/")
    if any(not _VAULT_SEGMENT_RE.match(p) or p.startswith(".") for p in parts):
        return ""
    return text


def vault_writable_path(value):
    """本站允许写的路径 = 收件箱底下的一篇笔记。别的一律回空串。

    这是最后一道闸：写入路径本来就由后端自己拼，前端递不进来，但拼错一次的代价是
    「管理密码 = 整个 Vault 的写权限」，所以还是每次都验一遍。
    """
    path = clean_vault_path(value)
    if not path or not VAULT_INBOX:
        return ""
    prefix = VAULT_INBOX + "/"
    return path if path.startswith(prefix) and len(path) > len(prefix) else ""


def vault_note_path(name):
    """收件箱里的一篇笔记。name 由后端自己给（日期 / 固定文件名），绝不来自请求。"""
    return vault_writable_path(VAULT_INBOX + "/" + str(name))


def vault_capture_note():
    return vault_note_path(_today_str() + ".md")


def vault_todo_note():
    return vault_note_path(VAULT_TODO_NOTE)


def vault_note_url(path):
    """在 WebObsidian 里打开这篇笔记的深链（web/src/lib/urlsync.ts 定的形状）。"""
    if not VAULT_URL or not path:
        return ""
    return VAULT_URL + "/note/" + "/".join(quote(part, safe="") for part in path.split("/"))


def _vault_error(status):
    return _VAULT_ERRORS.get(status) or "笔记服务返回 HTTP {0}。".format(status)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟重定向。跟了就等于把 X-API-Key 原样递给 Location 指的那台机器——
    笔记服务是自己的，但一条被改坏的反代规则不该让这把 key 跑到别人家去。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _vault_opener():
    """每次现建一个不跟重定向的 opener。开销可以忽略，省得把状态挂在模块上。"""
    return urllib.request.build_opener(_NoRedirect)


def vault_call(method, path, payload=None, params="", headers=None):
    """向 Agent API 发一次请求。返回 (状态码, 字典)；连不上回 (0, {})。headers：额外的请求头（速记的 Idempotency-Key）。

    key 只进请求头：地址会进对面的访问日志，请求头不会。超时是硬性的——
    这台机器上跑的是 gunicorn 的 8 个线程，一次卡死的出站调用就少一个能干活的线程。
    """
    # safe="/%" 是幂等的：已经 percent-encode 过的路径原样通过，没编过的（中文、空格）补上。
    # 不做这一步，一个带中文的路径会让 urllib 直接抛 UnicodeEncodeError。
    url = VAULT_URL + "/api/v1" + quote(path, safe="/%") + (("?" + params) if params else "")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    extra = headers or {}
    headers = {"X-API-Key": VAULT_API_KEY, "Accept": "application/json"}
    headers.update({k: v for k, v in extra.items() if k.lower() not in ("x-api-key", "accept", "content-type")})
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _vault_opener().open(req, timeout=VAULT_TIMEOUT) as resp:
            status, raw = resp.status, resp.read(VAULT_RESPONSE_MAX)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(VAULT_RESPONSE_MAX)
    except Exception as exc:  # noqa: BLE001 - 连不上、超时、证书不对：都只是「这次没写成」
        sys.stderr.write("[gyqd-web] 笔记服务调用失败：{0} {1}\n"
                         .format(method, type(exc).__name__))
        return 0, {}
    try:
        body = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        body = {}
    return status, body if isinstance(body, dict) else {}


def vault_append(path, text):
    """往收件箱里的一篇笔记追加一段（那边的 PATCH 语义就是「追加，没有就新建」）。

    返回 (成功?, 出错时给人看的一句话)。
    """
    ok, err, _ = vault_append_once(path, text, "")
    return ok, err


def vault_append_once(path, text, key):
    """同上，带这次提交的幂等键（见 clean_capture_key）：原样放进请求头 Idempotency-Key，同一把键对面只写一次，
    重复的请求回 200 且带 deduped:true；旧版 WebObsidian 不认这个头，照常追加。key 为空就不带。

    返回 (成功?, 出错时给人看的一句话, 对面是不是说「这次是重复的、没再写」)。
    """
    safe = vault_writable_path(path)
    if not safe:
        return False, "笔记路径不合法", False
    extra = {"headers": {"Idempotency-Key": key}} if key else {}
    status, body = vault_call("PATCH", "/notes/" + quote(safe, safe="/"), {"append": text}, **extra)
    if not 200 <= status < 300:
        return False, _vault_error(status), False
    return True, "", body.get("deduped") is True


# 速记的幂等键：浏览器每次「提交」生成一把（crypto.randomUUID()，不可用时退回随机 hex），同一次提交失败 / 超时后
# 重试沿用，改了字或成功之后再发换新的。格式不对就当没带（照旧追加，不拒绝）。
_CAPTURE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
# 本站也记住最近的键（单进程多线程，见 Dockerfile 的 --workers 1）：
#   - 同一把键已经写成功过：直接回上次的结果（deduped），不再打扰对面——「写成了、回执在手机上丢了、再点一次」
#     这种重复，旧版 WebObsidian 也防得住；
#   - 同一把键第一次落在哪篇笔记，重试就一直写那篇：跨过零点的重试不会换到第二天的笔记，对面也就认得出是同一条。
# 只记 CAPTURE_KEYS_MAX 把、各留 CAPTURE_KEY_TTL 秒；重启后就忘了，剩下的交给对面按键去重。
CAPTURE_KEYS_MAX = 512
CAPTURE_KEY_TTL = 24 * 3600
_capture_keys = {}
_capture_keys_lock = threading.Lock()


def clean_capture_key(raw):
    key = str(raw or "").strip()
    return key if _CAPTURE_KEY_RE.match(key) else ""


def capture_key_claim(key, path):
    """登记一把键：返回 (这次该写哪篇, 上次已经写成功的结果或 None)。"""
    now = time.time()
    with _capture_keys_lock:
        for old in [k for k, v in _capture_keys.items() if now - v["at"] > CAPTURE_KEY_TTL]:
            _capture_keys.pop(old, None)
        seen = _capture_keys.get(key)
        if seen:
            return seen["path"], (seen if seen["ok"] else None)
        while len(_capture_keys) >= CAPTURE_KEYS_MAX:
            _capture_keys.pop(next(iter(_capture_keys)))
        _capture_keys[key] = {"path": path, "ok": False, "at": now}
        return path, None


def capture_key_done(key):
    with _capture_keys_lock:
        if key in _capture_keys:
            _capture_keys[key]["ok"] = True


_MIRROR_HINT = "> 这篇笔记由 Bookmark Hub 单向写入。手工修改后镜像会暂停，不会覆盖修改。"
_LEGACY_MIRROR_HINT = ("> 这篇笔记由 Bookmark Hub 单向写入，每次同步整篇覆盖。"
                       "在这里改动不会回到 Hub，下一次同步就没了。")
_MIRROR_DIGEST = re.compile(r"<!-- bookmark-hub:todo:v1:([a-f0-9]{64}) -->\n\Z")
_MIRROR_TIME = re.compile(r"(?m)^> 最近同步：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _replaceable_mirror(current, generated):
    """只接管自己写过且未手改的正文；旧格式只接受与本次待办逐字相同的版本（忽略生成时间）。"""
    if not isinstance(current, str):
        return False
    saved = _MIRROR_DIGEST.search(current)
    if saved:
        return hashlib.sha256(current[:saved.start()].encode("utf-8")).hexdigest() == saved.group(1)
    marker = _MIRROR_DIGEST.search(generated)
    if not marker:
        return False
    legacy = generated[:marker.start()].replace(_MIRROR_HINT, _LEGACY_MIRROR_HINT, 1)
    return _MIRROR_TIME.sub("> 最近同步：", current, count=1) == _MIRROR_TIME.sub("> 最近同步：", legacy, count=1)


def vault_overwrite(path, text):
    """待办镜像；只更新未被手改且版本未变的笔记，缺失时只在支持排他创建的新服务上创建。"""
    safe = vault_writable_path(path)
    if not safe:
        return 500, "笔记路径不合法"
    endpoint = "/notes/" + quote(safe, safe="/")
    status, body = vault_call("GET", endpoint)
    payload = {"content": text}
    upgrade = "未确认笔记服务支持安全写入；请先升级 WebObsidian。镜像未写入。"
    if status == 404:
        # 老服务同样叫 v1，但无版本 PUT 会覆盖。不能用真实笔记试探写入语义。
        health_status, health = vault_call("GET", "/health")
        caps = health.get("capabilities")
        if not 200 <= health_status < 300:
            return 502, _vault_error(health_status)
        if not isinstance(caps, dict) or caps.get("conditionalNoteWrites") is not True:
            return 502, upgrade
    elif status == 200:
        version = body.get("version")
        if not isinstance(version, str) or not version.strip():
            return 502, upgrade
        if not _replaceable_mirror(body.get("content"), text):
            return 409, "原笔记不是可确认的未修改镜像。请先将它移到别处保留，再同步；未覆盖原笔记。"
        payload["expectedVersion"] = version
    else:
        return 502, _vault_error(status)
    status, _ = vault_call("PUT", endpoint, payload)
    if status == 409:
        return 409, "笔记在同步时已被创建、移走或修改；没有覆盖。请先查看笔记再同步。"
    return (200, "") if 200 <= status < 300 else (502, _vault_error(status))


def vault_capture_block(text, source=""):
    """一条速记在笔记里长什么样：时间 + 来源做标题行，正文整体缩进成它的子块。

    正文原样保留（只做缩进），不做 Markdown 转义：写进去的是自己的笔记，
    保留原格式比防住一个根本不存在的「注入」有用。
    """
    label = _VAULT_SOURCES.get(source, "")
    head = "- **{0}**{1}".format(datetime.datetime.now().strftime("%H:%M"),
                                 (" · " + label) if label else "")
    body = "\n".join(("  " + line).rstrip() for line in str(text).split("\n"))
    return "\n" + head + "\n" + body + "\n"


def _vault_one_line(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def vault_todo_markdown(items):
    """待办镜像的**全部**内容：本站是真相源，每次同步整篇覆盖。"""
    pending = [t for t in items if not t.get("done")]
    done = [t for t in items if t.get("done")]
    lines = [
        "# 待办（来自 Bookmark Hub）",
        "",
        _MIRROR_HINT,
        "> 最近同步：" + _now_str(),
        "",
        "## 未完成（{0}）".format(len(pending)),
        "",
    ]
    lines.extend("- [ ] " + _vault_one_line(t.get("text")) for t in pending)
    if not pending:
        lines.append("（空）")
    lines.extend(["", "## 已完成（{0}）".format(len(done)), ""])
    lines.extend("- [x] " + _vault_one_line(t.get("text")) for t in done)
    if not done:
        lines.append("（空）")
    body = "\n".join(lines) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return body + "<!-- bookmark-hub:todo:v1:" + digest + " -->\n"


class _TodoMirror:
    """待办镜像的后台写手：只有一个线程、按顺序写，待写的永远只留最新一份快照。

    以前每次变动起一个线程整篇覆盖：连着改几下时后发的可能先到，镜像就停在旧状态。现在新快照直接顶掉
    还没写的那份，写手写完一份再取下一份，最后落盘的一定是最后一次的状态。闲下来 IDLE_S 秒线程自己退出，
    下次有活再起。
    """

    IDLE_S = 30

    def __init__(self):
        self._cond = threading.Condition()
        self._pending = None    # (序号, 快照)：还没写的最新一份
        self._seq = 0           # 交进来的最新序号
        self._done = 0          # 已经处理完（写成、写败都算）的序号；被顶掉的旧快照随之算完
        self._worker = None

    def submit(self, snapshot):
        with self._cond:
            self._seq += 1
            self._pending = (self._seq, snapshot)
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="gyqd-vault-mirror", daemon=True)
                self._worker.start()
            self._cond.notify_all()
            return _MirrorTicket(self, self._seq)

    def _run(self):
        while True:
            with self._cond:
                if self._pending is None and not self._cond.wait_for(lambda: self._pending is not None, self.IDLE_S):
                    self._worker = None
                    return
                seq, snapshot = self._pending
                self._pending = None
            try:
                status, err = vault_overwrite(vault_todo_note(), vault_todo_markdown(snapshot))
                if status != 200:
                    sys.stderr.write("[gyqd-web] 待办镜像写入失败：{0}\n".format(err))
            except Exception as exc:  # noqa: BLE001 - 镜像失败只进日志，写手不能因此停掉
                sys.stderr.write("[gyqd-web] 待办镜像写入失败：{0}\n".format(type(exc).__name__))
            with self._cond:
                self._done = seq
                self._cond.notify_all()

    def wait(self, seq, timeout=None):
        with self._cond:
            return self._cond.wait_for(lambda: self._done >= seq, timeout)


class _MirrorTicket:
    """mirror_todos_later 的回执：join() 等到这一份（或顶掉它的更新的一份）处理完。"""

    def __init__(self, mirror, seq):
        self._mirror, self._seq = mirror, seq

    def join(self, timeout=None):
        return self._mirror.wait(self._seq, timeout)


_todo_mirror = _TodoMirror()


def mirror_todos_later(items):
    """待办变了就在后台把镜像重写一遍（HUB_VAULT_TODO_MIRROR=1 才开）。

    交给唯一的后台写手、不等结果、失败只进日志：Hub 才是真相源，笔记那边差一次不影响任何事，
    但一个卡住的出站调用会让「加一条待办」也跟着卡住。连着改几次只保证最后一次落盘（见 _TodoMirror）。
    返回一个可以 join 的回执（测试要等它）。
    """
    if not (VAULT_TODO_MIRROR and vault_enabled()):
        return None
    return _todo_mirror.submit([dict(t) for t in items])


def log_vault_state():
    """启动时说一句这台部署会不会碰 Vault。不含任何密钥材料。"""
    if not VAULT_URL:
        return
    if not VAULT_API_KEY:
        sys.stderr.write("[gyqd-web] 笔记：配了 HUB_VAULT_URL 但没配 "
                         "HUB_VAULT_API_KEY，功能仍然关着\n")
        return
    sys.stderr.write("[gyqd-web] 笔记：{0}，只写 {1}/，超时 {2}s，"
                     "待办镜像 {3}\n"
                     .format(VAULT_URL, VAULT_INBOX, VAULT_TIMEOUT,
                             "自动" if VAULT_TODO_MIRROR else "关"))


# =========================
# 管理密码防爆破
# =========================
#
# 公网部署下 /api/auth 与任何带 X-Admin-Password 的请求都是在线爆破入口。
# 这里按「客户端 IP + 全局」双维度计数：窗口内失败次数超限即锁定并回 429。
# 全局维度是兜底——X-Forwarded-For 可伪造，只按 IP 计数挡不住换头重试。

LOGIN_MAX_FAILS = max(1, int(os.environ.get("GYQD_LOGIN_MAX_FAILS", "8")))
LOGIN_WINDOW = max(30, int(os.environ.get("GYQD_LOGIN_WINDOW", "900")))
LOGIN_GLOBAL_MAX_FAILS = max(LOGIN_MAX_FAILS, int(os.environ.get("GYQD_LOGIN_GLOBAL_MAX_FAILS", "40")))
_LOGIN_GLOBAL_KEY = "*"
_LOGIN_MAX_KEYS = 4096  # 计数表上限，防止伪造 IP 把内存撑爆

_login_lock = threading.Lock()
_login_fails = {}  # key -> [失败时间戳]（升序）


def _from_local_proxy(addr):
    """直接连进来的是不是本机 / 内网的反代（宿主机 nginx 经 Docker 网桥进来就是内网地址）。"""
    try:
        ip = ipaddress.ip_address(str(addr or "").strip())
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def client_ip():
    """反代后的真实来源 IP，用于登录限流。

    X-Forwarded-For 最左一跳是客户端自己填的，换一个就能重新拿到一轮尝试次数，所以不用它：
    - 只有直连方是本机 / 内网反代时才看转发头：优先 nginx 自己写的 X-Real-IP（$remote_addr），
      没有就取 X-Forwarded-For 最右一跳（$proxy_add_x_forwarded_for 追加的正是 nginx 看到的地址）；
    - 直连方是公网地址（端口被直接暴露）时，头一律不信，用 remote_addr。
    """
    remote = str(request.remote_addr or "")
    if _from_local_proxy(remote):
        real = request.headers.get("X-Real-IP", "").strip()
        if real:
            return real[:64]
        hops = [h.strip() for h in request.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
        if hops:
            return hops[-1][:64]
    return (remote or "?")[:64]


def _login_prune(now):
    """就地清掉过期时间戳与空桶；表过大时整体丢弃（等价于放宽一次窗口，可接受）。"""
    for key in list(_login_fails):
        kept = [t for t in _login_fails[key] if now - t < LOGIN_WINDOW]
        if kept:
            _login_fails[key] = kept
        else:
            del _login_fails[key]
    if len(_login_fails) > _LOGIN_MAX_KEYS:
        _login_fails.clear()


def login_retry_after(key=None):
    """当前是否被锁定：返回还需等待的秒数，0 表示可以尝试。"""
    now = time.time()
    key = key or client_ip()
    with _login_lock:
        _login_prune(now)
        for bucket, limit in ((key, LOGIN_MAX_FAILS), (_LOGIN_GLOBAL_KEY, LOGIN_GLOBAL_MAX_FAILS)):
            stamps = _login_fails.get(bucket) or []
            if len(stamps) >= limit:
                wait = int(LOGIN_WINDOW - (now - stamps[-1])) + 1
                if wait > 0:
                    return wait
    return 0


def record_login_failure(key=None):
    now = time.time()
    key = key or client_ip()
    with _login_lock:
        _login_prune(now)
        for bucket, limit in ((key, LOGIN_MAX_FAILS), (_LOGIN_GLOBAL_KEY, LOGIN_GLOBAL_MAX_FAILS)):
            stamps = _login_fails.get(bucket) or []
            stamps.append(now)
            _login_fails[bucket] = stamps[-(limit + 1):]


def clear_login_failures(key=None):
    """本次鉴权成功：清掉该来源的失败计数（全局桶不清，避免一次成功抹掉爆破痕迹）。"""
    with _login_lock:
        _login_fails.pop(key or client_ip(), None)


def _credential_presented():
    """请求是否真的带了凭据。没带就只是「未解锁」，不该计入爆破失败。"""
    return bool(request.headers.get("X-Admin-Password") or request.cookies.get(SESSION_COOKIE))


def _locked_response(wait):
    resp = jsonify({"ok": False, "error": "管理密码尝试过于频繁，请 {0} 秒后再试".format(wait)})
    resp.headers["Retry-After"] = str(wait)
    return resp, 429


def _guard_admin():
    """管理接口统一入口：未解锁回 403，爆破中回 429。返回 None 表示放行。"""
    if admin_ok():
        return None
    if not ADMIN_PASSWORD:  # 理论上到不了这里（未设密码时 admin_ok 恒真），保守处理。
        return None
    wait = _lockout_wait()
    if wait:
        return _locked_response(wait)
    # 密码头猜错已在 _header_password_ok 里记过；这里只补「只带了失效 Cookie」的情况。
    if _credential_presented() and not request.headers.get("X-Admin-Password"):
        record_login_failure()
    return jsonify({"ok": False, "error": "需要管理密码"}), 403


# =========================
# 响应安全头
# =========================
#
# 页面内联了全部脚本与样式（单文件模板），因此 script-src / style-src 必须放行
# 'unsafe-inline'；其余方向一律收紧到同源。connect-src / frame-src / frame-ancestors 由 content_security_policy() 按配置拼。
CONTENT_SECURITY_POLICY_BASE = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; "
    "form-action 'self'; "
    "base-uri 'none'; "
)


def content_security_policy():
    """本站是外层页面：
    - frame-src：default-src 'self' 下外站一律嵌不进来，只为「AI 聊天」（HUB_CHAT_URL）、「笔记」
      （HUB_VAULT_URL，配了 HUB_VAULT_EMBED_SECRET 才算）、「监控」（HUB_MONITOR_URL + 密钥）与
      「网关」（HUB_GATEWAY_URL + 密钥）这几个配置的源开口；
    - connect-src：同源，外加「笔记」「监控」「网关」的源——锁定时页面要请它们结束由本站登录的会话（一次 no-cors 的 POST）；
    - frame-ancestors 'none'：本站自己不被任何人嵌（外壳、解锁面板、票据签发都不该出现在别人的框里）。
      唯一的例外是 /vault/open、/monitor/open、/gateway/open 自己的响应头：它们就是要待在本站自己的框里。"""
    vault = VAULT_URL if vault_embed_enabled() else ""
    monitor = MONITOR_URL if monitor_embed_enabled() else ""
    gateway = GATEWAY_URL if gateway_embed_enabled() else ""
    connect_src = "connect-src 'self'{0}; ".format("".join(" " + o for o in (vault, monitor, gateway) if o))
    frame_src = "frame-src 'self'{0}; ".format("".join(" " + o for o in (CHAT_URL, vault, monitor, gateway) if o))
    return CONTENT_SECURITY_POLICY_BASE + connect_src + frame_src + "frame-ancestors 'none'"


# HSTS 会把整个域名（含其它端口的服务）锁到 https，默认不开，由部署方按需打开。
HSTS_ENABLED = os.environ.get("GYQD_HSTS", "0") == "1"


# 私密模式下仍然开放的端点：
#  - index / static / service_worker：应用外壳本身，不含任何数据，解锁界面要靠它渲染；
#  - health：容器 HEALTHCHECK 在调，堵掉会让容器被判定为不健康；
#  - api_auth / api_logout：解锁与锁定的入口，堵掉就没法解锁了；
#  - api_configs：自己会在未解锁时返回空壳（见函数内），不走这里的拦截。
#  - vault_open：「笔记」框的第一页，自己会在未解锁时只回一张「请先解锁」的说明页（不签票），
#    比这里统一回的 JSON 403 更适合出现在框里。monitor_open、gateway_open（「监控」「网关」框的第一页）同理。
_PRIVATE_OPEN_ENDPOINTS = frozenset({
    "index", "static", "service_worker", "health", "api_auth", "api_logout", "api_configs",
    "vault_open", "monitor_open", "gateway_open",
    # 路由器上报线路快照：自己验 Bearer 密钥（不是会话），见 api_route_status_report。
    "api_route_status_report",
    # 戒烟打卡外部联动（Hermes / TG / QQ）：自己验 Bearer 密钥，只读写 smoke。
    "api_smoke_status",
    "api_smoke_checkin",
})


def private_mode_active():
    """私密模式是否真的生效：没有管理密码时无从校验，视为未开启。"""
    return PRIVATE_MODE and bool(ADMIN_PASSWORD)


# 只验 Bearer 密钥、不认会话 Cookie 的外部接口：本来就不是浏览器在调，也不会被借 Cookie 冒用。
_FOREIGN_WRITE_OK_ENDPOINTS = frozenset({"api_route_status_report", "api_smoke_checkin"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@app.before_request
def reject_foreign_writes():
    """改动类请求只收本站页面自己发的。

    会话 Cookie 是 SameSite=Lax：跨站（另一个注册域名）带不上，但「同站」的别的端口 / 子域
    （同一个域名下的 HaloWebUI、笔记、监控……）照样带得上。那些页面里只要跑了一段别人的脚本，
    就能替你发没有请求体的 POST（运行全部签到、清除已完成待办）。浏览器会用 Sec-Fetch-Site
    标明请求来自哪里：不是 same-origin（本站页面）或 none（地址栏、书签）一律拒绝。
    没有这个头的老浏览器再看 Origin；命令行脚本两个头都不带，不受影响。
    """
    if request.method in _SAFE_METHODS or request.endpoint in _FOREIGN_WRITE_OK_ENDPOINTS:
        return None
    site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if site:
        if site in ("same-origin", "none"):
            return None
    else:
        origin = request.headers.get("Origin", "").strip()
        if not origin:
            return None
        # 只比主机名：反代若用 Host $host 会丢掉端口，比端口反而误伤自己。
        # 反代没转发 Host 时 request.host 是 127.0.0.1:5525，再看反代给的 X-Forwarded-Host。
        own = [request.host] + request.headers.get("X-Forwarded-Host", "").split(",")
        try:
            origin_host = urlparse(origin).hostname or ""
            own_hosts = {urlparse("//" + h.strip()).hostname for h in own if h.strip()}
        except ValueError:
            origin_host, own_hosts = "", set()
        if origin_host and origin_host in own_hosts:
            return None
    return jsonify({"ok": False, "error": "只接受本站页面发起的修改请求"}), 403


@app.before_request
def enforce_private_mode():
    """私密模式：未解锁时连只读接口也不给，避免公网路人看到站点清单与自建服务地址。"""
    if not private_mode_active():
        return None
    if request.endpoint in _PRIVATE_OPEN_ENDPOINTS:
        return None
    if admin_ok():
        return None
    return _guard_admin()


def _wants_json():
    """/api/* 一律回 JSON；页面路由保持 Flask 默认的 HTML 错误页。"""
    return request.path.startswith("/api/")


@app.errorhandler(404)
def _handle_not_found(exc):
    if _wants_json():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    return exc


@app.errorhandler(405)
def _handle_method_not_allowed(exc):
    if _wants_json():
        return jsonify({"ok": False, "error": "请求方法不被允许"}), 405
    return exc


@app.errorhandler(413)
def _handle_too_large(exc):
    limit_mb = MAX_REQUEST_BYTES / 1024.0 / 1024.0
    message = "请求体过大（上限 {0:.1f} MB）".format(limit_mb)
    if _wants_json():
        return jsonify({"ok": False, "error": message}), 413
    return message, 413


@app.errorhandler(500)
def _handle_server_error(exc):
    # 细节留在服务端日志里；回给前端的只有一句话，避免堆栈泄漏内部路径与配置。
    if _wants_json():
        return jsonify({"ok": False, "error": "服务器内部错误"}), 500
    return exc


@app.after_request
def apply_security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    # 与 CSP 的 frame-ancestors 'none' 一致：本站不被任何页面嵌入（老浏览器看这个头）。
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    resp.headers.setdefault("Content-Security-Policy", content_security_policy())
    if HSTS_ENABLED and _request_is_https():
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    # 接口响应可能含配置与运行数据，不允许中间层或浏览器留存；
    # /api/favicon 自带长缓存头，这里不覆盖已显式设置的值。
    if request.path.startswith("/api/") and "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store"
    return resp


# =========================
# 传输压缩与外壳再验证
# =========================
#
# 这是个起始页：每开一个标签页就要一次外壳（/ 与 app-v3.css，合计五百多 KB）。gunicorn 直接对外、
# 前面没有反代时没人替它压缩，首页 HTML 也没有任何校验头——Service Worker 每次后台刷新都是整份重传。
#  - gzip：文本类响应（HTML / CSS / JS / JSON）压到原来的三成左右；
#  - 首页带内容哈希的 ETag：内容没变就是一个 304，几百字节。
# 前面已有反代在压缩也不冲突：反代看到 Content-Encoding 会原样透传。
GZIP_MIN_BYTES = 1024      # 再小就不值得：压缩头本身几十字节，还要搭上 CPU
GZIP_LEVEL = 6
_GZIP_MIMETYPES = frozenset({
    "text/html", "text/css", "text/plain", "text/javascript", "application/javascript",
    "application/json", "application/manifest+json",
})
# 会回真实凭据的接口不压缩：「压缩 + 密文长度可观测」是 BREACH 一类攻击的前提。这些响应里没有
# 攻击者可控的回显、会话 Cookie 也是 SameSite=Lax，本就构不成条件；不压只是把这条路彻底关死。
# /vault/open 的页面里有一张登录 WebObsidian 的票据，旁边还回显着请求里的 to=，同理不压。
_GZIP_SKIP_ENDPOINTS = frozenset({"api_config_secret", "api_bookmark_secret", "api_export", "vault_open", "monitor_open",
                                  "gateway_open"})
# 带 ETag 的响应（首页外壳、静态文件）内容不变、压缩结果也不变：按 (路径, ETag) 记下来，
# 不必每个请求重压一遍。条目只有外壳那几个文件，设个上限防意外膨胀。
_GZIP_CACHE_MAX = 32
_gzip_cache = {}
_gzip_cache_lock = threading.Lock()
_shell_build_memo = {}   # (上一次渲染出的外壳 + 静态文件的改动时间, 它的版本)，只有一个键 ""；整个元组一次换掉，读的人不会看到半新半旧


def _accepts_gzip():
    return request.accept_encodings["gzip"] > 0


def _gzip_pack(data):
    # mtime=0：同样的内容压出同样的字节，不把服务器时间写进响应里。
    return gzip.compress(data, compresslevel=GZIP_LEVEL, mtime=0)


def _gzip_cache_get(key):
    with _gzip_cache_lock:
        return _gzip_cache.get(key)


def _gzip_cache_put(key, packed):
    with _gzip_cache_lock:
        if len(_gzip_cache) >= _GZIP_CACHE_MAX:
            _gzip_cache.clear()
        _gzip_cache[key] = packed


@app.after_request
def compress_response(resp):
    """按需 gzip 文本类响应。只压完整的 200：206 / 已编码的原样放行，304 只补上 Vary。"""
    if (resp.status_code not in (200, 304) or resp.mimetype not in _GZIP_MIMETYPES
            or "Content-Encoding" in resp.headers or request.endpoint in _GZIP_SKIP_ENDPOINTS
            or (resp.is_streamed and not resp.direct_passthrough)):   # 真正的流式响应不攒；send_file 的直通文件流除外
        return resp
    # 同一个地址会按请求头给出两种表示，缓存（浏览器 / 反代）必须分开存；304 要和它对应的 200 说法一致。
    resp.vary.add("Accept-Encoding")
    if resp.status_code != 200 or request.method == "HEAD" or not _accepts_gzip():
        return resp
    length = resp.content_length
    if length is not None and length < GZIP_MIN_BYTES:
        return resp
    etag = resp.get_etag()[0]
    key = (request.path, etag) if etag else None
    packed = _gzip_cache_get(key) if key else None
    if packed is None:
        # send_file 给的是直通的文件流，要先读出来才压得了。
        resp.direct_passthrough = False
        data = resp.get_data()
        if len(data) < GZIP_MIN_BYTES:
            return resp
        packed = _gzip_pack(data)
        if len(packed) >= len(data):
            return resp
        if key:
            _gzip_cache_put(key, packed)
    else:
        # 命中缓存：原来那个文件流用不上了，当场关掉，别让句柄等到垃圾回收才释放。
        closer = getattr(resp.response, "close", None)
        if closer:
            closer()
        resp.direct_passthrough = False
    resp.set_data(packed)
    resp.headers["Content-Encoding"] = "gzip"
    if etag:
        # 压缩后的字节和原文不是同一份表示，强 ETag 不能共用：降成弱校验（nginx 也是这么做的）。
        # If-None-Match 按规范用弱比较，304 照常命中。
        resp.set_etag(etag, weak=True)
    return resp


# 内置壁纸几乎不变，Flask 默认给静态文件的却是 no-cache：没有 Service Worker 的环境（http 直连不是
# 安全上下文，注册不了）每开一个标签页都要先回源问一次才画得出背景。给一天的新鲜期，和站点图标一致；
# 代价是重画壁纸后旧图最多再留一天。
STATIC_WALLPAPER_MAX_AGE = 24 * 3600


@app.after_request
def cache_builtin_wallpapers(resp):
    if (request.endpoint == "static" and request.path.startswith("/static/wallpapers/")
            and resp.status_code in (200, 304)):
        resp.headers["Cache-Control"] = "public, max-age={0}".format(STATIC_WALLPAPER_MAX_AGE)
    return resp


# =========================
# 路由：页面
# =========================

# 开着的页面靠外壳的版本知道「部署过了」（见 templates/index.html「部署后自动换新版」）。版本 = 渲染结果加这几个
# 静态文件的内容哈希：只改样式 / 脚本、页面正文一个字没动，也算新版。写进 <meta name="bh-build">，同时就是首页的 ETag。
SHELL_FILES = ("app-v3.css", "city.js", "halo-motion.js", "library.js", "smoke-catalog.js", "smoke-game.js", "smoke-planet.js", "design-pick.js", "sw.js")
SHELL_BUILD_SLOT = b"__BH_BUILD__"


def _shell_build(body):
    """外壳的版本；正文和静态文件都没变就不重算（整段字节比较远比哈希便宜）。"""
    paths = [os.path.join(app.static_folder, name) for name in SHELL_FILES]
    key = (body, tuple(os.stat(path).st_mtime_ns for path in paths))
    memo = _shell_build_memo.get("")
    if memo is None or memo[0] != key:
        digest = hashlib.sha256(body)
        for path in paths:
            with open(path, "rb") as fh:
                digest.update(hashlib.sha256(fh.read()).digest())
        memo = _shell_build_memo[""] = (key, digest.hexdigest()[:32])
    return memo[1]


@app.get("/")
def index():
    """应用外壳：不含任何数据，可以放心让浏览器留着——但每次都要回来问一句有没有新版本。"""
    body = render_template("index.html").encode("utf-8")
    build = _shell_build(body)
    resp = app.response_class(body.replace(SHELL_BUILD_SLOT, build.encode("ascii"), 1), mimetype="text/html")
    resp.set_etag(build)
    resp.headers["Cache-Control"] = "no-cache"
    return resp.make_conditional(request)


@app.get("/sw.js")
def service_worker():
    """Service Worker 必须从根路径提供：放在 /static/ 下作用域只有 /static/，
    盖不住首页。文件本体仍在 static/ 里，这里只是换个路径吐出去。"""
    resp = app.send_static_file("sw.js")
    resp.headers["Content-Type"] = "application/javascript; charset=utf-8"
    # SW 自身不缓存，否则改了缓存策略却要等旧 SW 过期才生效。
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.get("/api/health")
def health():
    """容器 HEALTHCHECK 用的轻量探针。

    永远只回 {ok: true}，不带任何状态——它是未鉴权可达的（私密模式下也是），
    多一个字段就多一分信息泄漏。需要细节看 /api/diagnostics（需管理密码）。
    """
    return jsonify({"ok": True})


def _check(status, label, detail):
    return {"status": status, "label": label, "detail": detail}


def _data_dir_writable():
    """真的试着写一下，而不是看权限位——只读挂载、磁盘写满都只有写了才知道。"""
    try:
        fd, tmp = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".healthcheck-", suffix=".tmp")
        os.close(fd)
        os.unlink(tmp)
        return True, ""
    except OSError as exc:
        return False, str(exc)


def collect_diagnostics(request_is_https=None):
    """部署后自检：把「装好了没有、会不会按时跑」这些问题一次性答清楚。

    只输出名称、计数与布尔值——不含任何 token、Cookie、密码或完整网址。

    request_is_https 由调用方显式传入（而不是在这里读 request），这样本函数不依赖
    请求上下文，可以在任何地方调用；传 None 表示「无从判断」，跳过传输安全那一项。
    """
    checks = []

    # 1. 管理密码
    if not ADMIN_PASSWORD:
        checks.append(_check("error", "管理密码", "未设置：任何访问者都能编辑配置、查看真实 token、执行签到"))
    elif len(ADMIN_PASSWORD) < MIN_ADMIN_PASSWORD_LEN:
        checks.append(_check("warn", "管理密码", "已设置，但短于 {0} 位，公网上容易被爆破".format(MIN_ADMIN_PASSWORD_LEN)))
    else:
        checks.append(_check("ok", "管理密码", "已设置（{0} 位）".format(len(ADMIN_PASSWORD))))

    # 2. 私密模式
    if PRIVATE_MODE and not ADMIN_PASSWORD:
        checks.append(_check("error", "私密模式", "没有管理密码，无从校验：收藏库对所有人可见"))
    elif private_mode_active():
        checks.append(_check("ok", "私密模式", "已开启：收藏库、看板与 AI 聊天入口都在登录后才出现"))
    else:
        checks.append(_check("warn", "私密模式", "HUB_PUBLIC_LIBRARY=1：收藏库可被公开浏览（凭据始终不下发）"))

    # 3. 传输安全
    if request_is_https is True:
        checks.append(_check("ok", "传输", "https" + ("（已下发 HSTS）" if HSTS_ENABLED else "")))
    elif request_is_https is False:
        checks.append(_check("warn", "传输", "当前请求不是 https：反代需转发 X-Forwarded-Proto，否则会话 Cookie 不带 Secure"))

    # 4. 数据目录
    writable, why = _data_dir_writable()
    checks.append(_check("ok", "数据目录", "可写") if writable
                  else _check("error", "数据目录", "不可写，所有编辑都会失败：{0}".format(why)))

    # 5. 配置文件
    try:
        store = read_store()
    except RuntimeError as exc:
        store = None
        usable = [b for b in list_config_backups() if b["valid"]]
        hint = ("；可在「系统设置 → 配置恢复」里用 {0} 份可用备份中的一份恢复".format(len(usable))
                if usable else "；且没有找到可用备份")
        checks.append(_check("error", "配置文件", "读取失败：{0}{1}".format(exc, hint)))
    if store is not None:
        links = sum(len(g.get("links") or []) for g in store.get("link_groups") or [])
        checks.append(_check("ok", "配置文件", "签到 {0} 组 · 看板 {1} 个 · 分组 {2} 个 · 网址 {3} 条".format(
            len(store.get("configs") or []), len(store.get("bookmarks") or []),
            len(store.get("link_groups") or []), links)))

    # 6. 配置备份
    if CONFIG_BACKUP_DAYS <= 0:
        checks.append(_check("warn", "配置备份", "每日留档已关闭（GYQD_BACKUP_DAYS=0），只有一份 .bak"))
    else:
        try:
            snaps = sorted(Path(CONFIG_FILE).parent.glob(Path(CONFIG_FILE).name + ".*.bak"))
            days = [p for p in snaps if _STAMP_DAY_RE.match(
                p.name[len(Path(CONFIG_FILE).name) + 1:-len(".bak")] or "")]
        except OSError:
            days = []
        checks.append(_check("ok", "配置备份", "保留 {0} 天，现有 {1} 份每日留档".format(
            CONFIG_BACKUP_DAYS, len(days))))

    # 7. 会话密钥
    try:
        exists = SESSION_SECRET_FILE.is_file()
        mode = stat.S_IMODE(os.stat(str(SESSION_SECRET_FILE)).st_mode) if exists else None
    except OSError:
        exists, mode = False, None
    if not exists:
        checks.append(_check("warn", "会话密钥", "尚未落盘（还没人解锁过）；重启后需重新解锁"))
    elif mode & 0o077:
        checks.append(_check("warn", "会话密钥", "权限为 {0}，建议 600".format(oct(mode))))
    else:
        checks.append(_check("ok", "会话密钥", "已持久化，权限 600"))

    # 8. 后台调度
    alive = bool(_sched_thread and _sched_thread.is_alive())
    schedule = (store or {}).get("schedule") or {}
    refresh = (store or {}).get("refresh") or {}
    wants_background = bool(schedule.get("enabled") or refresh.get("enabled"))
    if not SCHEDULER_ENABLED:
        checks.append(_check("error" if wants_background else "ok", "后台调度",
                             "已被 GYQD_SCHEDULER=0 关闭" + ("，但定时签到 / 自动刷新是开着的，不会执行" if wants_background else "")))
    elif not alive:
        checks.append(_check("error", "后台调度", "线程未在运行，定时任务不会执行"))
    else:
        checks.append(_check("ok", "后台调度", "运行中"))

    # 8.5 服务器时区：定时签到按服务器本地时间执行。页面带上浏览器的 UTC 偏移（分钟）时顺带比对。
    clock = server_clock()
    detail = "UTC{0}{1} · 服务器现在 {2}".format(
        clock["utc_offset"], "（{0}）".format(clock["tz"]) if clock["tz"] else "", clock["now"][11:16])
    try:
        client_offset = int(request.args.get("client_offset", ""))
    except (TypeError, ValueError, RuntimeError):
        client_offset = None
    if client_offset is not None and client_offset != clock["offset_minutes"] and schedule.get("enabled"):
        checks.append(_check("warn", "服务器时区", detail + " · 与你的浏览器时区不同，定时按服务器时间执行；"
                             "想按本地时间请给容器设置 TZ（如 TZ=Asia/Shanghai）"))
    else:
        checks.append(_check("ok", "服务器时区", detail))

    # 9. 定时签到 / 补签
    if store is not None:
        if not schedule.get("enabled"):
            checks.append(_check("ok", "定时签到", "未启用"))
        else:
            detail = "每天 {0}".format(schedule.get("time") or "--:--")
            if schedule.get("last_run_time"):
                detail += " · 上次 {0}".format(schedule["last_run_time"])
            ran_today = schedule.get("last_run_date") == _today_str()
            pending = len(pending_configs(store))
            state = _batch_state(schedule, _today_str())
            if state == "running":
                checks.append(_check("ok", "定时签到", detail + " · 本轮正在执行"))
            elif state == "unconfirmed" and pending:
                left = max(0, SCHEDULE_RETRY_LIMIT - int(schedule.get("retry_count") or 0))
                checks.append(_check("error", "定时签到", detail + " · 今日有未确认的轮次，" + (
                    "稍后自动补签（剩 {0} 次）".format(left) if left else "自动补签次数已用完，请核对运行记录")))
            elif not ran_today and not state:
                # 今天的主轮次还没到点。此时 pending 只是「还没轮到」，不是失败。
                checks.append(_check("ok", "定时签到", detail + " · 今日尚未执行"))
            elif pending:
                left = max(0, SCHEDULE_RETRY_LIMIT - int(schedule.get("retry_count") or 0))
                detail += " · 今日 {0} 个未签成（剩 {1} 次补签）".format(pending, left)
                checks.append(_check("warn" if left else "error", "定时签到", detail))
            else:
                checks.append(_check("ok", "定时签到", detail + " · 今日已全部签成"))

        # 10. 自动刷新
        if refresh.get("enabled"):
            detail = "每 {0} 分钟".format(refresh.get("interval_minutes"))
            if refresh.get("last_run_time"):
                detail += " · 上次 {0}".format(refresh["last_run_time"])
            checks.append(_check("ok", "站点数据自动刷新", detail))
        else:
            checks.append(_check("ok", "站点数据自动刷新", "未启用"))

    return {
        "ok": not any(c["status"] == "error" for c in checks),
        "checks": checks,
        "generated_at": _now_str(),
    }


@app.get("/api/diagnostics")
def api_diagnostics():
    """部署自检明细；需管理密码（内容虽不含凭据，但足以描摹部署形态）。"""
    guard = _guard_admin()
    if guard:
        return guard
    return jsonify(collect_diagnostics(request_is_https=_request_is_https()))


# =========================
# 路由：签到（需管理密码）
# =========================
#
# 签到会带着账号凭据请求第三方平台，并把结果写进历史，属于代表账号主人执行的动作。
# 未设管理密码时 _guard_admin 恒放行，本地/内网部署的行为不变。

def _stale_target(item, key_fn, noun):
    """按下标定位的接口可带 ?expect=<稳定键>：下标上已经换成别的条目就回 409。

    另一台设备删过 / 排过序之后，旧页面上的下标会指向别的条目；不核对的话，
    「令牌留空 = 沿用原值」会把 A 账户的令牌配到 B 账户的地址上。不带 expect 的旧客户端照旧放行。
    """
    expect = request.args.get("expect")
    if expect is None or key_fn(item) == expect:
        return None
    return jsonify({"ok": False, "stale": True,
                    "error": "{0}已在别处调整或删除，请刷新页面后再操作".format(noun)}), 409


@app.post("/api/checkin")
def api_checkin():
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

    configs = store["configs"]
    if not configs:
        return jsonify({"ok": False, "error": "未配置任何平台，请先在「配置管理」中添加"}), 400

    with _run_lock:
        try:
            results = run_checkin(configs, store["proxy_url"])
        except gyqd.CheckinError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "error": "签到执行异常：{0}".format(exc)}), 500
        record_history("manual", results)
        # 成功项刷新指标快照；失败项只记状态与原因，禁用项不动。
        record_outcomes(configs, results)

    return jsonify({
        "ok": True,
        "results": [serialize(r) for r in results],
        "summary": summarize(results),
        "time": _now_str(),
    })


def _job_view(job):
    """后台签到任务的对外视图（拷贝一份，免得序列化时撞上工作线程在改）。"""
    if job is None:
        return None
    with _job_lock:
        view = {k: v for k, v in job.items() if k != "items"}
        view["items"] = [dict(item) for item in job["items"]]
    return view


def _run_checkin_job(job, configs, proxy_url):
    """工作线程：等签到锁（定时签到可能正在跑）→ 分站点并发签 → 记历史与快照。"""
    def mark(i, **changes):
        with _job_lock:
            job["items"][i].update(changes)
            job["done"] = sum(1 for item in job["items"] if item["state"] == "done")

    try:
        with _run_lock:
            with _job_lock:
                job["phase"] = "running"
            results = run_checkin_parallel(
                configs, proxy_url,
                on_start=lambda i: mark(i, state="running"),
                on_done=lambda i, r: mark(i, state="done", result=serialize(r)),
            )
            record_history("manual", results)
            record_outcomes(configs, results)
            with _job_lock:
                job["summary"] = summarize(results)
    except gyqd.CheckinError as exc:
        with _job_lock:
            job["error"] = str(exc)
        record_history("manual", error=str(exc))
    except Exception as exc:  # noqa: BLE001
        with _job_lock:
            job["error"] = "签到执行异常：{0}".format(exc)
    finally:
        with _job_lock:
            job["running"] = False
            job["phase"] = "finished"
            job["finished_at"] = _now_str()


@app.post("/api/checkin/jobs")
def api_checkin_job_start():
    """在后台跑一轮全部签到，立刻返回；页面轮询 GET /api/checkin/jobs 看逐个账户的进度。

    同步的 POST /api/checkin 要等所有账户签完才返回，一个连不上的站点就要约 64 秒，
    前面有反向代理（nginx 默认 60 秒）时页面会先收到 504。已有任务在跑时直接返回那个任务。
    """
    global _checkin_job
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    configs = store["configs"]
    if not configs:
        return jsonify({"ok": False, "error": "未配置任何平台，请先在「服务配置」中添加"}), 400
    with _job_lock:
        current = _checkin_job
        if current is not None and current["running"]:
            busy = True
        else:
            busy = False
            _checkin_job = current = {
                "id": secrets.token_hex(6),
                "running": True,
                "phase": "waiting",  # 等签到锁：定时签到 / 补签正在跑时先排队
                "started_at": _now_str(),
                "finished_at": "",
                "total": len(configs),
                "done": 0,
                "workers": CHECKIN_WORKERS,
                "summary": None,
                "error": "",
                "items": [{"name": str(c.get("name") or c.get("base_url") or ""), "key": metrics_key(c),
                           "state": "queued", "result": None} for c in configs],
            }
    if not busy:
        worker = threading.Thread(target=_run_checkin_job, args=(current, configs, store["proxy_url"]),
                                  name="checkin-job", daemon=True)
        worker.start()
    return jsonify({"ok": True, "job": _job_view(current), "already_running": busy}), (200 if busy else 202)


@app.get("/api/checkin/jobs")
def api_checkin_job_status():
    guard = _guard_admin()
    if guard:
        return guard
    return jsonify({"ok": True, "job": _job_view(_checkin_job)})


# 单个账户签到：在后台线程里跑，请求最多等 SINGLE_CHECKIN_WAIT 秒。
# 一个卡住的站点要约 64 秒才放弃，全部签到在跑时还要先排队等 _run_lock；
# 而反向代理（nginx 默认 60 秒）会先回 504，页面只看到「网络错误」，签到其实可能已经成功。
# 等不到就回 202 + single_id，页面接着问 GET /api/checkin/single/<id>。
SINGLE_CHECKIN_WAIT = 40
_SINGLE_KEEP = 20
_single_lock = threading.Lock()
_single_jobs = {}  # id -> job（只留最近 _SINGLE_KEEP 个）


def _run_single_job(job, config, proxy_url):
    try:
        with _run_lock:
            result = run_single(config, proxy_url)
            record_history("manual-single", [result])
            record_outcomes([config], [result])
        job["result"], job["time"] = serialize(result), _now_str()
    except gyqd.CheckinError as exc:
        job["error"] = str(exc)
    except Exception as exc:  # noqa: BLE001
        job["error"] = "签到执行异常：{0}".format(exc)
    finally:
        job["running"] = False
        job["event"].set()


def _start_single_checkin(config, proxy_url):
    """同一个账户已经在签就接着等那一次，不重复发请求。"""
    key = metrics_key(config)
    with _single_lock:
        for job in _single_jobs.values():
            if job["running"] and job["key"] == key:
                return job
        job = {"id": secrets.token_hex(6), "key": key, "running": True, "result": None,
               "time": "", "error": "", "event": threading.Event()}
        _single_jobs[job["id"]] = job
        for old in [j for j in _single_jobs.values() if not j["running"]][:-_SINGLE_KEEP]:
            _single_jobs.pop(old["id"], None)
    threading.Thread(target=_run_single_job, args=(job, config, proxy_url),
                     name="checkin-single", daemon=True).start()
    return job


def _single_checkin_response(job):
    if job["running"]:
        return jsonify({"ok": True, "pending": True, "single_id": job["id"]}), 202
    if job["error"]:
        return jsonify({"ok": False, "error": job["error"]}), 500
    return jsonify({"ok": True, "result": job["result"], "time": job["time"]})


@app.post("/api/checkin/<int:idx>")
def api_checkin_one(idx):
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

    configs = store["configs"]
    if idx < 0 or idx >= len(configs):
        return jsonify({"ok": False, "error": "配置不存在"}), 404
    stale = _stale_target(configs[idx], metrics_key, "这个账户")
    if stale:
        return stale

    job = _start_single_checkin(configs[idx], store["proxy_url"])
    job["event"].wait(SINGLE_CHECKIN_WAIT)
    return _single_checkin_response(job)


@app.get("/api/checkin/single/<job_id>")
def api_checkin_single_status(job_id):
    """单个账户签到没在等待时限内签完时，页面拿 single_id 来问结果。"""
    guard = _guard_admin()
    if guard:
        return guard
    with _single_lock:
        job = _single_jobs.get(str(job_id))
    if job is None:
        return jsonify({"ok": False, "error": "这次签到的结果已过期，请刷新页面查看"}), 404
    return _single_checkin_response(job)


@app.post("/api/test/<int:idx>")
def api_test_one(idx):
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

    configs = store["configs"]
    if idx < 0 or idx >= len(configs):
        return jsonify({"ok": False, "error": "配置不存在"}), 404
    stale = _stale_target(configs[idx], metrics_key, "这个账户")
    if stale:
        return stale

    try:
        wallet = test_single(configs[idx], store["proxy_url"])
    except gyqd.CheckinError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 200
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": "测试异常：{0}".format(exc)}), 200

    balance = gyqd.format_quota(wallet.get("quota"))
    used = gyqd.format_quota(wallet.get("used_quota"))
    requests_made = gyqd.format_count(wallet.get("request_count"))
    # 测试连接也能拿到钱包三项，顺带刷新快照（不含签到奖励，保留旧值）。
    update_metric(configs[idx], {
        "wallet_balance": balance,
        "used_quota": used,
        "request_count": requests_made,
    })

    return jsonify({
        "ok": True,
        "wallet_balance": balance,
        "used_quota": used,
        "request_count": requests_made,
    })


@app.post("/api/test")
def api_test_draft():
    """弹窗里「测试连接」：用还没保存的表单内容查一次钱包，不签到、不落盘。

    编辑已有账户且令牌留空时，带 ?index=<下标>&expect=<稳定键> 沿用原令牌（与保存时的规则一致）。
    """
    guard = _guard_admin()
    if guard:
        return guard
    payload = request.get_json(silent=True) or {}
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    existing = None
    raw_idx = request.args.get("index")
    if raw_idx is not None:
        try:
            idx = int(raw_idx)
        except ValueError:
            return jsonify({"ok": False, "error": "index 无效"}), 400
        configs = store["configs"]
        if idx < 0 or idx >= len(configs):
            return jsonify({"ok": False, "error": "配置不存在"}), 404
        stale = _stale_target(configs[idx], metrics_key, "这个账户")
        if stale:
            return stale
        existing = configs[idx]
    try:
        draft = clean_config(payload, existing=existing)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        wallet = test_single(draft, store["proxy_url"])
    except gyqd.CheckinError as exc:
        return jsonify({"ok": False, "error": public_error(str(exc))}), 200
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": "测试异常：{0}".format(exc)}), 200
    return jsonify({
        "ok": True,
        "wallet_balance": gyqd.format_quota(wallet.get("quota")),
        "used_quota": gyqd.format_quota(wallet.get("used_quota")),
        "request_count": gyqd.format_count(wallet.get("request_count")),
    })


# =========================
# 路由：配置查询
# =========================

@app.get("/api/configs")
def api_configs():
    """页面初始数据：脱敏配置列表 + 收藏展示值 + 全局设置 + 鉴权状态。开放访问。

    这是首页唯一的开放读接口，因此凭据一律不出现在这里：
    - 签到配置只给 token 掩码；turnstile 仅在已解锁时回填。
    - 收藏站点走 public_bookmark：剥掉 fields 的 headers / curl / body / url 与 balance_config，
      编辑态需要的原文另走 admin-only 的 /api/bookmarks/<idx>/secret。
    - proxy_url 可能形如 http://user:pass@host，未解锁时只回是否已配置。
    """
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

    unlocked = admin_ok()
    # 私密模式未解锁：回一个不含任何数据的空壳，让页面能渲染出解锁面板，
    # 而不是把用户怼到一个 403 的白屏上。
    if private_mode_active() and not unlocked:
        return jsonify({
            "ok": True, "private": True, "locked": True,
            "configs": [], "bookmarks": [], "link_groups": [],
            "proxy_url": "", "proxy_configured": False,
            "schedule": {"enabled": False, "time": "08:30", "last_run_time": None, "last_run_date": None},
            "refresh": {"enabled": False, "interval_minutes": DEFAULT_REFRESH_INTERVAL,
                        "last_run_time": "", "intervals": list(REFRESH_INTERVALS)},
            "admin_required": True, "admin_unlocked": False, "scheduler_running": SCHEDULER_ENABLED,
            # 未解锁时 /api/wallpaper 同样被挡住，这里如实说「没有」，页面回落到内置壁纸。
            "wallpaper": {"custom": False, "v": "", "lum": None},
            "todos": [], "todos_locked": True,
            "deck": _coerce_deck({}), "deck_locked": True, "deck_error": "",
            "library": {"locked": True},
            "holidays": {"plans": {}},
            # 未解锁：连「有没有 AI 聊天 / 笔记服务、它们在哪」都不说。
            "chat": None, "vault": None, "vault_embed": None, "monitor_embed": None, "gateway_embed": None,
            "route_card": False, "quotas_ready": False, "quotas_reason": "",
        })
    schedule = store.get("schedule") or {}
    refresh = store.get("refresh") or {}
    try:
        metrics, metrics_readable = read_metrics(strict=True), True
    except (OSError, ValueError):
        metrics, metrics_readable = {}, False
    now = _schedule_now()
    today = now.date().isoformat()
    dispatch, dispatch_note = _today_dispatch(schedule, now) if unlocked else ("", "")
    configs_out = []
    for c in store["configs"]:
        pc = public_config(c, reveal=unlocked)
        raw_snap = metrics.get(metrics_key(c), {})
        pc["snapshot_unknown"] = not metrics_readable or not isinstance(raw_snap, dict)
        snap = raw_snap if isinstance(raw_snap, dict) and raw_snap else None
        pc["metrics"] = snap  # 上一次获取的指标快照，供刷新后填充。
        # 今日是否已签到（手动/定时签到成功或已签到跳过时写入），供前端「待签到」跨刷新统计。
        pc["checked_in_today"] = bool(snap and snap.get("last_checkin_date") == today)
        pc["manual_done_today"] = bool(not pc["enabled"] and snap and snap.get("manual_done_date") == today)
        configs_out.append(pc)
    proxy_url = str(store.get("proxy_url") or "")
    # 签到现在完全是管理功能（执行、历史、编辑都要解锁），账号清单对未解锁访客
    # 已经没有任何用处——留着只是白白暴露平台名、base_url、user_id 与额度。
    # 未设管理密码时不生效，本地 / 内网部署行为不变。
    configs_hidden = bool(ADMIN_PASSWORD) and not unlocked
    # 待办比收藏更私人：未解锁时不下发。todos.json 读坏了也不该拖垮整个页面，只把原因带给首页组件。
    todos, todos_error = [], ""
    deck, deck_error = _coerce_deck({}), ""
    if unlocked:
        try:
            todos = read_todos()
        except RuntimeError as exc:
            todos_error = str(exc)
        # 倒数日 / 便签与待办同一个待遇：未解锁不下发，读坏了只影响那两个组件。
        try:
            deck = read_deck()
        except RuntimeError as exc:
            deck_error = str(exc)
    # 同步来的放假安排：公开信息（日历访客也能看），读坏了只是回落到页面内置的年份。
    try:
        holidays = {"plans": read_holidays()}
    except RuntimeError as exc:
        holidays = {"plans": {}, "error": str(exc)}
    return _maybe_renew_session(jsonify({
        "ok": True,
        "configs": [] if configs_hidden else configs_out,
        "configs_hidden": configs_hidden,
        # 仅收藏不签到的站点：只下发展示所需字段，接口配置与凭据不出现在开放接口里。
        "bookmarks": [public_bookmark(b) for b in store.get("bookmarks") or []],
        "link_groups": public_link_groups(store.get("link_groups")),  # 收藏库子页面（网址分组）；上传图标换成独立地址。
        "proxy_url": proxy_url if unlocked else "",
        "proxy_configured": bool(proxy_url.strip()),
        "schedule": {
            "enabled": bool(schedule.get("enabled")),
            "time": schedule.get("time", "08:30"),
            "last_run_time": schedule.get("last_run_time"),
            "last_run_date": schedule.get("last_run_date"),
            "retry_count": schedule.get("retry_count") or 0,
            "retry_limit": SCHEDULE_RETRY_LIMIT,
            "retry_delay_minutes": SCHEDULE_RETRY_DELAY_MIN,
            "batch_state": _batch_state(schedule, today) if unlocked else "",
            "day": today if unlocked else "",
            "dispatch": dispatch, "dispatch_note": dispatch_note,
            # 未收到今日平台成功回执的启用账户数。是否等补签另看 dispatch。
            "pending_today": sum(1 for c in configs_out if c["enabled"] and not c["checked_in_today"]) if schedule.get("enabled") else 0,
            # 服务器时钟：页面只在它与浏览器所在时区不一致时才提示设置 TZ，并在执行时间旁显示服务器现在几点。
            # 属于部署信息，只给已解锁的人（和部署自检同一待遇）。
            "clock": server_clock(now) if unlocked else None,
        },
        "refresh": {
            "enabled": bool(refresh.get("enabled")),
            "interval_minutes": refresh.get("interval_minutes", DEFAULT_REFRESH_INTERVAL),
            "last_run_time": refresh.get("last_run_time") or "",
            "intervals": list(REFRESH_INTERVALS),
        },
        "admin_required": bool(ADMIN_PASSWORD),
        "admin_unlocked": unlocked,
        "scheduler_running": SCHEDULER_ENABLED,
        "private": private_mode_active(),
        "locked": False,
        "wallpaper": public_wallpaper(),
        # 数字城市：各项目的进度（整数）和自己玩出来的那份存档，都只给管理员。
        "city": read_city() if unlocked else None,
        "city_yard": read_city_yard() if unlocked else None,
        "todos": todos, "todos_locked": not unlocked, "todos_error": todos_error,
        "deck": deck, "deck_locked": not unlocked, "deck_error": deck_error,
        # 稍后看、备注、监测状态这些：和待办一样只给管理员，没解锁连条数都不说。
        "library": hub_library.state_for_page(unlocked),
        "holidays": holidays,
        # 「AI 聊天」标签页：HaloWebUI 的地址只给已解锁的人（没设管理密码时人人都算已解锁）。
        # 免登录票据另走 POST /api/chat/ticket，这里只有地址。
        "chat": {"url": CHAT_URL, "design": bool(DESIGN_MODEL)} if chat_enabled() and unlocked else None,
        # 笔记服务：地址和收件箱名只给已解锁的人；API key 永远不下发。
        "vault": {"url": VAULT_URL, "inbox": VAULT_INBOX} if vault_enabled() and unlocked else None,
        # 「笔记」标签页：同样只给已解锁的人。框里放的是本站的 /vault/open，票据不经过这里。
        "vault_embed": public_vault_embed() if vault_embed_enabled() and unlocked else None,
        # 「监控」标签页：同样只给已解锁的人，票据走 /monitor/open。
        "monitor_embed": public_monitor_embed() if monitor_embed_enabled() and unlocked else None,
        # 「网关」标签页：同样只给已解锁的人，票据走 /gateway/open。
        "gateway_embed": public_gateway_embed() if gateway_embed_enabled() and unlocked else None,
        # 监控页顶上的 home-vps 线路卡：有没有配上报密钥（快照本身另走 GET /api/route-status）。
        "route_card": route_report_enabled() and unlocked,
        # 首页「官方额度」组件：复用 HaloWebUI 免登录通道，仅在管理员已解锁且通道就绪时可用。
        "quotas_ready": (not chat_sso_blocker()) if unlocked else False,
        "quotas_reason": chat_sso_blocker() if unlocked else "",
    }))


@app.get("/api/configs/<int:idx>/secret")
def api_config_secret(idx):
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    configs = store["configs"]
    if idx < 0 or idx >= len(configs):
        return jsonify({"ok": False, "error": "配置不存在"}), 404
    stale = _stale_target(configs[idx], metrics_key, "这个账户")
    if stale:
        return stale
    return jsonify({"ok": True, "access_token": configs[idx].get("access_token", "")})


# =========================
# 路由：配置增删改（管理）
# =========================

def _admin_store_edit(edit):
    """短小的管理编辑：先鉴权并收完请求，再锁住从读取最新配置到提交的整个过程。

    仅用于本地配置编辑。需访问外部站点的操作先在锁外完成，只锁最后的结果合并。
    """
    @wraps(edit)
    def wrapped(*args, **kwargs):
        guard = _guard_admin()
        if guard:
            return guard
        payload = (request.get_json(silent=True) or {}) if request.method != "DELETE" else {}
        with _store_lock:
            return edit(payload, *args, **kwargs)
    return wrapped


@app.put("/api/configs/<int:idx>/manual-done")
@_admin_store_edit
def api_manual_done(payload, idx):
    """用户自己在站点签完后的个人标记。不是平台回执，不改签到日期、额度或历史。"""
    if not isinstance(payload, dict) or type(payload.get("done")) is not bool or not request.args.get("expect"):
        return jsonify({"ok": False, "error": "需要账户标识和明确的完成状态"}), 400
    store, err = _load_store_or_error()
    if err:
        return err
    configs = store["configs"]
    if idx >= len(configs):
        return jsonify({"ok": False, "stale": True, "error": "账户已被移除，请刷新"}), 409
    cfg = configs[idx]
    stale = _stale_target(cfg, metrics_key, "这个账户")
    if stale:
        return stale
    if cfg.get("enabled", True):
        return jsonify({"ok": False, "stale": True, "error": "此账户不是手动签到账户"}), 409
    with _metrics_lock:
        day = _schedule_now().date().isoformat()
        if payload.get("day") != day:
            return jsonify({"ok": False, "stale": True, "error": "服务器日期已改变，请刷新后重新确认"}), 409
        try:
            metrics = read_metrics(strict=True)
            key = metrics_key(cfg)
            snap = metrics.get(key, {})
            if not isinstance(snap, dict):
                raise ValueError("快照损坏")
            if payload["done"] != (snap.get("manual_done_date") == day):
                if payload["done"]:
                    snap["manual_done_date"] = day
                else:
                    snap.pop("manual_done_date", None)
                metrics[key] = snap
                path = Path(METRICS_FILE)
                path.parent.mkdir(parents=True, exist_ok=True)
                _write_text_atomic(path, json.dumps(metrics, ensure_ascii=False, indent=2))
        except (OSError, ValueError):
            return jsonify({"ok": False, "error": "人工标记未保存，请检查指标快照及数据目录权限"}), 500
    return jsonify({"ok": True, "day": day, "done": payload["done"]})


@app.post("/api/configs")
@_admin_store_edit
def api_config_create(payload):
    try:
        cleaned = clean_config(payload)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        store = read_store()
        store["configs"].append(cleaned)
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "index": len(store["configs"]) - 1})


@app.put("/api/configs/<int:idx>")
@_admin_store_edit
def api_config_update(payload, idx):
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    configs = store["configs"]
    if idx < 0 or idx >= len(configs):
        return jsonify({"ok": False, "error": "配置不存在"}), 404
    stale = _stale_target(configs[idx], metrics_key, "这个账户")
    if stale:
        return stale
    try:
        configs[idx] = clean_config(payload, existing=configs[idx])
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


@app.delete("/api/configs/<int:idx>")
@_admin_store_edit
def api_config_delete(_payload, idx):
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    configs = store["configs"]
    if idx < 0 or idx >= len(configs):
        return jsonify({"ok": False, "error": "配置不存在"}), 404
    stale = _stale_target(configs[idx], metrics_key, "这个账户")
    if stale:
        return stale
    configs.pop(idx)
    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


# =========================
# 路由：收藏站点增删改（管理）
# =========================

@app.post("/api/bookmarks")
@_admin_store_edit
def api_bookmark_create(payload):
    try:
        cleaned = clean_bookmark(payload)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        store = read_store()
        store["bookmarks"].append(cleaned)
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "index": len(store["bookmarks"]) - 1})


def bookmark_from_config(config):
    """由签到账户生成看板站点：一个「余额」字段，请求与签到时查钱包的那次一样（/api/user/self）。

    签到账户里已经有地址和令牌，不必再去浏览器里抓 cURL 手工粘贴一遍。
    """
    base = gyqd.normalize_base_url(config.get("base_url") or "")
    token = str(config.get("access_token") or "").strip()
    auth = token if token.lower().startswith("bearer ") else "Bearer {0}".format(token)
    return clean_bookmark({
        "name": config.get("name") or base,
        "url": base,
        "fields": [{
            "label": "余额", "type": "amount", "enabled": True,
            "method": "GET", "url": base + "/api/user/self",
            "headers": {"Accept": "application/json", "Authorization": auth,
                        "New-Api-User": str(config.get("user_id") or "").strip()},
            "body": None, "json_path": "data.quota",
            "divisor": gyqd.QUOTA_PER_UNIT, "unit": "USD",
        }],
    })


@app.post("/api/bookmarks/from_config/<int:idx>")
@_admin_store_edit
def api_bookmark_from_config(_payload, idx):
    store, err = _load_store_or_error()
    if err:
        return err
    configs = store["configs"]
    if idx < 0 or idx >= len(configs):
        return jsonify({"ok": False, "error": "配置不存在"}), 404
    stale = _stale_target(configs[idx], metrics_key, "这个账户")
    if stale:
        return stale
    try:
        bookmark = bookmark_from_config(configs[idx])
    except (ValueError, gyqd.CheckinError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if any(link_dedupe_key(b.get("url")) == link_dedupe_key(bookmark["url"]) for b in store["bookmarks"]):
        return jsonify({"ok": False, "error": "站点看板里已经有这个站点了"}), 409
    store["bookmarks"].append(bookmark)
    err = _save_store_or_error(store)
    if err:
        return err
    return jsonify({"ok": True, "index": len(store["bookmarks"]) - 1})


@app.put("/api/bookmarks/<int:idx>")
@_admin_store_edit
def api_bookmark_update(payload, idx):
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    bookmarks = store["bookmarks"]
    if idx < 0 or idx >= len(bookmarks):
        return jsonify({"ok": False, "error": "收藏不存在"}), 404
    stale = _stale_target(bookmarks[idx], bookmark_snapshot_key, "这个站点")
    if stale:
        return stale
    try:
        bookmarks[idx] = clean_bookmark(payload, existing=bookmarks[idx])
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


@app.delete("/api/bookmarks/<int:idx>")
@_admin_store_edit
def api_bookmark_delete(_payload, idx):
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    bookmarks = store["bookmarks"]
    if idx < 0 or idx >= len(bookmarks):
        return jsonify({"ok": False, "error": "收藏不存在"}), 404
    stale = _stale_target(bookmarks[idx], bookmark_snapshot_key, "这个站点")
    if stale:
        return stale
    bookmarks.pop(idx)
    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


@app.post("/api/bookmarks/reorder")
@_admin_store_edit
def api_bookmark_reorder(payload):
    """重排收藏顺序：接收旧下标的新排列 order，须为 0..n-1 的一个全排列。"""
    order = payload.get("order")
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    bookmarks = store["bookmarks"]
    n = len(bookmarks)
    # 先确认每一项都是 int（bool 是 int 的子类，要排除），再排序比对：
    # 混了字符串的数组会让 sorted() 直接抛 TypeError，冒成 500。
    valid = (isinstance(order, list)
             and all(isinstance(i, int) and not isinstance(i, bool) for i in order)
             and sorted(order) == list(range(n)))
    if not valid:
        return jsonify({"ok": False, "error": "排序参数无效"}), 400
    store["bookmarks"] = [bookmarks[i] for i in order]
    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


def _refresh_bookmark(idx, field_id=None):
    guard = _guard_admin()
    if guard:
        return guard
    with _store_lock:
        store, err = _load_store_or_error()
        if err:
            return err
        bookmarks = store["bookmarks"]
        if idx >= len(bookmarks):
            return jsonify({"ok": False, "error": "收藏不存在"}), 404
        bookmark = bookmarks[idx]
        stale = _stale_target(bookmark, bookmark_snapshot_key, "这个站点")
        if stale:
            return stale
        # 自动刷新遇到新鲜的缓存：没有采样，不写历史，也不打断另一个正在执行的刷新。
        max_age = request.args.get("max_age", type=int) or 0
        if field_id is None and 0 < max_age <= 86400 and _fields_fetched_within(bookmark, max_age):
            return jsonify({"ok": True, "fresh": True, "results": [], "bookmark": public_bookmark(bookmark),
                            "balance": bookmark.get("balance"), "balance_updated_at": bookmark.get("balance_updated_at")})
        samples = _begin_field_refresh(bookmark, store.get("proxy_url", ""), field_id)
        if not samples:
            if field_id is not None:
                return jsonify({"ok": False, "error": "字段不存在"}), 404
            return jsonify({"ok": False, "error": "该收藏没有启用的接口字段"}), 400

    for sample in samples:
        sample.fetch()
    with _store_lock:
        store = _persist_field_snapshots_locked(samples, None, False)
        if store is None:
            return jsonify({"ok": False, "error": "配置读写失败（请检查数据目录）"}), 500
        bookmarks = store["bookmarks"]
        if idx >= len(bookmarks) or (bookmarks[idx].get("url"), bookmarks[idx].get("name")) != samples[0].target[:2]:
            return jsonify({"ok": False, "stale": True, "error": "站点已调整或删除，请刷新页面"}), 409
        # 响应也取合并后的公开视图（包括这期间其它字段刷新 / 编辑的结果）。
        bookmark = bookmarks[idx]
        fields = {f["id"]: f for f in bookmark["fields"]}
        results = []
        for sample in samples:
            if sample.accepted:
                field = fields[sample.target[2]]
                key = "value" if sample.ok else "error"
                results.append({"id": field["id"], "label": field["label"], "ok": sample.ok,
                                key: field.get(key) if sample.ok else public_error(field.get(key))})
        resp = {"ok": all(r["ok"] for r in results), "results": results, "bookmark": public_bookmark(bookmark),
                "balance": bookmark.get("balance"), "balance_updated_at": bookmark.get("balance_updated_at")}
        if len(results) != len(samples):
            resp.update(ok=False, stale=True, error="已有更新的刷新请求，或字段配置已变；旧结果未采用")
            return jsonify(resp), 409
        if not resp["ok"]:
            resp["error"] = "；".join("{0}：{1}".format(r["label"], r["error"]) for r in results if not r["ok"])
        return jsonify(resp)


@app.get("/api/bookmarks/<int:idx>/secret")
def api_bookmark_secret(idx):
    """编辑弹窗专用：返回该收藏的完整字段配置（含 curl / 请求头）；需管理密码。

    /api/configs 已把这些剥干净，编辑态按需单条拉取，凭据不再随列表广播。
    """
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    bookmarks = store["bookmarks"]
    if idx < 0 or idx >= len(bookmarks):
        return jsonify({"ok": False, "error": "收藏不存在"}), 404
    stale = _stale_target(bookmarks[idx], bookmark_snapshot_key, "这个站点")
    if stale:
        return stale
    return jsonify({"ok": True, "bookmark": bookmarks[idx]})


@app.post("/api/bookmarks/<int:idx>/refresh_balance")
def api_bookmark_refresh_balance(idx):
    """刷新指定收藏的全部启用字段（旧路径名保留以兼容）；需管理密码。"""
    return _refresh_bookmark(idx)


def _fields_fetched_within(bookmark, seconds):
    """启用的字段是不是都在 seconds 秒内取过数（失败也算：_apply_field 失败时同样写 updated_at）。

    按服务器时钟算，页面所在时区和服务器不一致也不会误判；时间在未来（改过系统时钟）按没取过处理。
    """
    fields = [f for f in bookmark.get("fields") or [] if f.get("enabled", True)]
    if not fields:
        return False
    now = datetime.datetime.now()
    for field in fields:
        try:
            at = datetime.datetime.strptime(str(field.get("updated_at") or "")[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return False
        if not 0 <= (now - at).total_seconds() < seconds:
            return False
    return True


@app.post("/api/bookmarks/<int:idx>/fields/<field_id>/refresh")
def api_bookmark_refresh_field(idx, field_id):
    """刷新指定收藏的单个字段（即使已禁用也可手动刷新）；需管理密码。"""
    return _refresh_bookmark(idx, field_id)


@app.post("/api/bookmarks/<int:idx>/fields/<field_id>/snooze")
def api_bookmark_field_snooze(idx, field_id):
    """取数失败先不管：{"days": 1–30} 暂停这个字段的提醒，{"days": 0} 恢复。需管理密码。"""
    guard = _guard_admin()
    if guard:
        return guard
    payload = request.get_json(silent=True) or {}
    try:
        days = int(payload.get("days", 7))
    except (TypeError, ValueError):
        days = -1
    if not 0 <= days <= FIELD_SNOOZE_MAX_DAYS:
        return jsonify({"ok": False, "error": "暂停天数需为 0–%d 的整数（0 = 恢复提醒）" % FIELD_SNOOZE_MAX_DAYS}), 400
    # 和刷新结果的合并共用一把锁：读—改—写之间不会被别的刷新冲掉。
    with _store_lock:
        try:
            store = read_store()
        except RuntimeError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
        bookmarks = store["bookmarks"]
        if idx < 0 or idx >= len(bookmarks):
            return jsonify({"ok": False, "error": "收藏不存在"}), 404
        stale = _stale_target(bookmarks[idx], bookmark_snapshot_key, "这个站点")
        if stale:
            return stale
        field = next((f for f in bookmarks[idx].get("fields") or [] if f.get("id") == field_id), None)
        if field is None:
            return jsonify({"ok": False, "error": "字段不存在"}), 404
        if days:
            field["snooze_until"] = int(time.time()) + days * 86400
        else:
            field.pop("snooze_until", None)
        err = _save_store_or_error(store)
        if err:
            return err
    return jsonify({"ok": True, "bookmark": public_bookmark(bookmarks[idx]), "snooze_until": field.get("snooze_until", 0)})


@app.post("/api/bookmarks/field_preview")
def api_bookmark_field_preview():
    """保存前测试单个字段配置：校验 + 请求 + 换算，不落盘；需管理密码。"""
    guard = _guard_admin()
    if guard:
        return guard
    payload = request.get_json(silent=True) or {}
    try:
        field = clean_field(payload)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    for k in _SNAPSHOT_KEYS:
        field.pop(k, None)
    ok, msg = _apply_field(field, store.get("proxy_url", ""))
    resp = {"ok": ok, "type": field["type"], "label": field["label"], "updated_at": field.get("updated_at")}
    if ok:
        resp["value"] = msg
        if field.get("raw") is not None:
            resp["raw"] = field["raw"]
    else:
        resp["error"] = msg
    return jsonify(resp)


# =========================
# 路由：导入 / 导出（管理）
# =========================

# =========================
# 链接分组：收藏库下的网址收藏页面（自建服务 / 常用网站 / AI 服务 / 自定义分组）
# =========================
# 数据结构（config.json 顶层 link_groups）：
#   [{id, name, icon, color, desc, links: [{id, name, url, desc, icon, tags[], pinned, created_at, updated_at}]}]
# 与 bookmarks（带接口字段监控的站点看板）相互独立；键缺失时合成三个默认空分组，但不落盘，
# 直到发生任意一次写入。用户清空全部分组会持久化为 []，不再重新合成默认分组。

LINK_GROUP_COLORS = ("mint", "sky", "violet", "amber", "rose", "slate")
LINK_GROUP_ICONS = (
    "folder", "server", "globe", "sparkles", "code", "book", "play", "chat", "wrench", "star", "cloud", "shield",
)
MAX_LINK_GROUPS = 30
MAX_LINKS_PER_GROUP = 300
MAX_LINK_TAGS = 8
_LINK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

DEFAULT_LINK_GROUPS = (
    {"id": "self-hosted", "name": "自建服务", "icon": "server", "color": "sky",
     "desc": "自己部署的面板、工具与内网服务入口。"},
    {"id": "daily", "name": "常用网站", "icon": "globe", "color": "mint",
     "desc": "每天都会打开的站点。"},
    {"id": "ai", "name": "AI 服务", "icon": "sparkles", "color": "violet",
     "desc": "模型控制台、对话工具与 API 平台。"},
)


def default_link_groups():
    return [dict(g, links=[]) for g in DEFAULT_LINK_GROUPS]


def _gen_link_id(taken=()):
    while True:
        cand = secrets.token_hex(4)
        if cand not in taken:
            return cand


def _squash_text(value, limit):
    text = re.sub(r"\s+", " ", str(value if value is not None else "").strip())
    return text[:limit]


def _clean_text(value, limit, label, required=False):
    text = re.sub(r"\s+", " ", str(value if value is not None else "").strip())
    if required and not text:
        raise ValueError("{0}必填".format(label))
    if len(text) > limit:
        raise ValueError("{0}过长（最多 {1} 字）".format(label, limit))
    return text


def _name_from_url(url):
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        host = ""
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or url[:60]


def _clean_link_url(value):
    url = str(value if value is not None else "").strip()
    if not url:
        raise ValueError("网址必填")
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("网址需以 http:// 或 https:// 开头")
    if len(url) > 2048:
        raise ValueError("网址过长")
    if any(ch.isspace() for ch in url):
        raise ValueError("网址不能包含空白字符")
    return url


def _clean_tags(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = re.split(r"[,，;；\s]+", raw)
    if not isinstance(raw, list):
        raise ValueError("标签需为数组")
    tags, seen = [], set()
    for t in raw:
        t = str(t if t is not None else "").strip()
        if not t:
            continue
        if len(t) > 20:
            raise ValueError("标签过长（最多 20 字）")
        key = t.lower()
        if key in seen:
            continue
        seen.add(key)
        tags.append(t)
    if len(tags) > MAX_LINK_TAGS:
        raise ValueError("标签最多 {0} 个".format(MAX_LINK_TAGS))
    return tags


# 上传图标随配置一起备份/导出；浏览器先缩为 128px，服务端限制格式与体积。
CUSTOM_ICON_MAX_BYTES = 64 * 1024
_CUSTOM_ICON_RE = re.compile(r"^data:(image/(?:png|jpeg|gif|webp));base64,([A-Za-z0-9+/=]+)$")


def clean_custom_icon(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value) > CUSTOM_ICON_MAX_BYTES * 4 // 3 + 64:
        raise ValueError("上传图标过大（最多 64 KB）")
    match = _CUSTOM_ICON_RE.fullmatch(value)
    if not match:
        raise ValueError("上传图标需为 PNG、JPEG、GIF 或 WebP 图片")
    try:
        data = base64.b64decode(match[2], validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("上传图标编码无效")
    if len(data) > CUSTOM_ICON_MAX_BYTES:
        raise ValueError("上传图标过大（最多 64 KB）")
    if sniff_image_mime(data) != match[1]:
        raise ValueError("上传图标内容与图片格式不符")
    return "data:" + match[1] + ";base64," + base64.b64encode(data).decode("ascii")


def _coerce_custom_icon(value):
    try:
        return clean_custom_icon(value)
    except ValueError:
        return ""


def clean_link(payload, existing=None, taken=()):
    """校验并规整单条链接。existing 存在时沿用 id / created_at；否则分配新 id。"""
    if not isinstance(payload, dict):
        raise ValueError("链接需为对象")
    url = _clean_link_url(payload.get("url"))
    name = _clean_text(payload.get("name"), 60, "名称") or _name_from_url(url)
    desc = _clean_text(payload.get("desc"), 160, "描述")
    icon = _clean_text(payload.get("icon"), 8, "图标")
    tags = _clean_tags(payload.get("tags")) if "tags" in payload else list((existing or {}).get("tags") or [])
    if "pinned" in payload:
        pinned = bool(payload.get("pinned"))
    else:
        pinned = bool((existing or {}).get("pinned"))
    # 内网服务从容器里本来就连不通，检查结果会一直是「不可达」。
    # 给用户一个开关把这类链接排除在死链检查之外，免得告警栏永远消不掉。
    if "skip_check" in payload:
        skip_check = bool(payload.get("skip_check"))
    else:
        skip_check = bool((existing or {}).get("skip_check"))
    if existing:
        lid = existing["id"]
    else:
        lid = str(payload.get("id") or "").strip()
        if not _LINK_ID_RE.match(lid) or lid in taken:
            lid = _gen_link_id(taken)
    now = _now_str()
    created = (existing or {}).get("created_at") or ""
    if not created:
        raw_created = str(payload.get("created_at") or "").strip()
        created = raw_created if _STAMP_RE.match(raw_created) else now
    out = {
        "id": lid, "name": name, "url": url, "desc": desc, "icon": icon,
        "tags": tags, "pinned": pinned, "skip_check": skip_check,
        "show_on_home": bool(payload.get("show_on_home", (existing or {}).get("show_on_home", False))),
        "custom_icon": clean_custom_icon(payload.get("custom_icon", (existing or {}).get("custom_icon"))),
        "created_at": created, "updated_at": now,
    }
    # 探测快照：网址没变才沿用，否则旧结论对新地址毫无意义。
    previous = (existing or {}).get("check")
    if isinstance(previous, dict) and (existing or {}).get("url") == url:
        out["check"] = previous
    return out


def clean_link_group(payload, existing=None, taken=(), with_links=False):
    """校验并规整分组元信息；with_links=True 时（导入路径）连同 links 数组一起校验替换。"""
    if not isinstance(payload, dict):
        raise ValueError("分组需为对象")
    name = _clean_text(payload.get("name"), 40, "分组名称", required=True)
    desc = _clean_text(payload.get("desc"), 120, "分组描述") if "desc" in payload else str((existing or {}).get("desc") or "")
    icon = str(payload.get("icon") or (existing or {}).get("icon") or "folder").strip()
    if icon not in LINK_GROUP_ICONS:
        raise ValueError("图标不受支持")
    color = str(payload.get("color") or (existing or {}).get("color") or "mint").strip()
    if color not in LINK_GROUP_COLORS:
        raise ValueError("颜色不受支持")
    if existing:
        gid = existing["id"]
    else:
        gid = str(payload.get("id") or "").strip()
        if not _LINK_ID_RE.match(gid) or gid in taken:
            gid = _gen_link_id(taken)
    links = list((existing or {}).get("links") or [])
    if with_links and isinstance(payload.get("links"), list):
        links, used = [], set()
        for i, raw in enumerate(payload["links"]):
            try:
                link = clean_link(raw, None, used)
            except ValueError as exc:
                raise ValueError("第 {0} 条链接：{1}".format(i + 1, exc))
            used.add(link["id"])
            links.append(link)
        if len(links) > MAX_LINKS_PER_GROUP:
            raise ValueError("单个分组最多 {0} 条链接".format(MAX_LINKS_PER_GROUP))
    return {"id": gid, "name": name, "icon": icon, "color": color, "desc": desc, "links": links}


def _coerce_link_group(raw, taken):
    """读取路径的宽松规整：不抛错，缺失/非法字段补默认值，仅丢弃没有合法网址的链接。"""
    gid = str(raw.get("id") or "").strip()
    if not _LINK_ID_RE.match(gid) or gid in taken:
        gid = _gen_link_id(taken)
    icon = raw.get("icon") if raw.get("icon") in LINK_GROUP_ICONS else "folder"
    color = raw.get("color") if raw.get("color") in LINK_GROUP_COLORS else "mint"
    links, used = [], set()
    for item in (raw.get("links") if isinstance(raw.get("links"), list) else []):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            continue
        lid = str(item.get("id") or "").strip()
        if not _LINK_ID_RE.match(lid) or lid in used:
            lid = _gen_link_id(used)
        used.add(lid)
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        links.append({
            "id": lid,
            "name": _squash_text(item.get("name"), 60) or _name_from_url(url),
            "url": url[:2048],
            "desc": _squash_text(item.get("desc"), 160),
            "icon": _squash_text(item.get("icon"), 8),
            "tags": [str(t).strip() for t in tags if isinstance(t, str) and str(t).strip()][:MAX_LINK_TAGS],
            "pinned": bool(item.get("pinned")),
            "show_on_home": bool(item.get("show_on_home")),
            "custom_icon": _coerce_custom_icon(item.get("custom_icon")),
            "skip_check": bool(item.get("skip_check")),
            "created_at": str(item.get("created_at") or ""),
            "updated_at": str(item.get("updated_at") or ""),
        })
        # 探测结果是可选的：没有就别写出一个 null 键来。
        if isinstance(item.get("check"), dict):
            links[-1]["check"] = item["check"]
        if len(links) >= MAX_LINKS_PER_GROUP:
            break
    return {
        "id": gid,
        "name": _squash_text(raw.get("name"), 40) or "未命名分组",
        "icon": icon, "color": color,
        "desc": _squash_text(raw.get("desc"), 120),
        "links": links,
    }


def normalize_link_groups(raw):
    """读取时规整 link_groups：键缺失（None）→ 默认三组；空数组保持为空；非法项跳过。"""
    if raw is None:
        return default_link_groups()
    if not isinstance(raw, list):
        return default_link_groups()
    groups, taken = [], set()
    for g in raw:
        if not isinstance(g, dict):
            continue
        cleaned = _coerce_link_group(g, taken)
        taken.add(cleaned["id"])
        groups.append(cleaned)
        if len(groups) >= MAX_LINK_GROUPS:
            break
    return groups


# 只用来统计「从哪儿点过来的」的查询参数：去掉之后打开的是同一个页面。
# 只列确认无害的名字；拿不准的（小红书的 xsec_token、各站的 token / id）一律保留，去掉就打不开了。
# 与 templates/index.html 里的 TRACKING_QUERY 是同一份规则（tests/test_link_dedupe.py 对着跑）。
_TRACKING_QUERY_RE = re.compile(
    r"(?:utm_[a-z_]+|gclid|gbraid|wbraid|dclid|fbclid|msclkid|yclid|twclid|ttclid|igshid|igsh|mc_cid|mc_eid|_hsenc|_hsmi|"
    r"ref_src|spm|scm|spm_id_from|vd_source|share_source|share_medium|share_plat|share_tag|share_session_id|share_from|unique_k|"
    r"from_spmid|hmsr|hmpl|hmcu|hmkw|hmci)", re.I)


def _strip_tracking_query(query):
    return "&".join(part for part in str(query or "").split("&")
                    if not _TRACKING_QUERY_RE.fullmatch(part.split("=", 1)[0]))


def strip_tracking(url):
    """去掉网址里的来源追踪参数；没有可去的就原样返回（其余部分一个字节都不动）。"""
    text = str(url or "")
    head, hash_mark, fragment = text.partition("#")   # # 后面的 ? 属于片段（单页应用的路由），不是查询串
    base, mark, query = head.partition("?")
    if not mark:
        return text
    cleaned = _strip_tracking_query(query)
    if cleaned == query:
        return text
    return base + ("?" + cleaned if cleaned else "") + hash_mark + fragment


def link_dedupe_key(url):
    """网址查重用的归一化键。

    忽略协议、`www.` 前缀、默认端口、结尾斜杠与来源追踪参数（utm_*、spm、vd_source……）——同一个页面
    被记成两条多半是因为抄来的链接协议、尾斜杠或分享参数不同。其余查询串保留（`?tab=a` 与 `?tab=b` 是两个页面），
    片段（#...）丢弃。无法解析时回落到原串，宁可漏判也不误判成重复。
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return raw.lower()
    if not host:
        return raw.lower()
    if host.startswith("www."):
        host = host[4:]
    default_port = 80 if parsed.scheme == "http" else (443 if parsed.scheme == "https" else None)
    key = host if port in (None, default_port) else "{0}:{1}".format(host, port)
    key += (parsed.path or "").rstrip("/")
    query = _strip_tracking_query(parsed.query)
    if query:
        key += "?" + query
    return key


def find_duplicate_links(store, url, skip_id=None):
    """返回 store 里与 url 同指一处的既有链接：[{group_id, group_name, link_id, name, url}]。"""
    key = link_dedupe_key(url)
    if not key:
        return []
    hits = []
    for group in store.get("link_groups") or []:
        for link in group.get("links") or []:
            if skip_id and link.get("id") == skip_id:
                continue
            if link_dedupe_key(link.get("url")) == key:
                hits.append({
                    "group_id": group.get("id"), "group_name": group.get("name"),
                    "link_id": link.get("id"), "name": link.get("name"), "url": link.get("url"),
                })
    return hits


# =========================
# 死链检查
# =========================
#
# 收藏库放久了总会烂几条链接。这里只做「用户点一下才跑」的显式检查：
# 后台定期扫全部收藏等于拿自己的服务器去周期性敲打别人的站点，不合适，
# 也容易把内网服务的探测流量放大。

LINK_CHECK_TIMEOUT = 8          # 单次请求超时（秒）
LINK_CHECK_WORKERS = 6          # 并发数：够快，又不至于把小站打疼
LINK_CHECK_BUDGET = 45          # 单次请求的总时间预算（秒），留足余量给 gunicorn 的 120s
# 服务器有响应、只是不给匿名探测——这类不算死链。
_LINK_ALIVE_BUT_GUARDED = frozenset({401, 403, 405, 406, 429, 503})
# HEAD 只是轻量快速探测；非 2xx/3xx 必须再用 GET 确认，避免方法差异/WAF 误判。

LINK_CHECK_STATUSES = ("ok", "blocked", "missing", "error", "unreachable")


def _link_probe_once(url, proxy, method, timeout, hops=None):
    """发一次请求，只要状态码。返回 int，0 表示根本没连上。hops 给个列表就把跳转记进去。

    注意 urllib.request.Request() 本身就会对畸形网址抛 ValueError，所以构造也要
    放进 try 里——否则一条坏数据就能让整个分组的检查以 500 收场。
    """
    handlers = []
    # urllib 的 ProxyHandler 不支持 socks；配的是 socks 时直接放弃代理走直连，
    # 探测结果仍然有参考价值（比把它一律报成不可达要好）。
    if proxy and not proxy.lower().startswith("socks"):
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    if hops is not None:
        del hops[:]          # HEAD 不算数、换 GET 重问时，从头记
        handlers.append(_HopRecorder(hops))
    opener = urllib.request.build_opener(*handlers)
    try:
        req = urllib.request.Request(url, headers=dict(_FAVICON_HEADERS), method=method)
        with opener.open(req, timeout=timeout) as resp:
            if method == "GET":
                resp.read(2048)  # 读一点点就够确认连通，别把整页拉下来
            return int(getattr(resp, "status", None) or resp.getcode() or 0)
    except urllib.error.HTTPError as exc:
        try:
            exc.read()
        except Exception:  # noqa: BLE001 - 只是为了尽快释放连接
            pass
        return int(getattr(exc, "code", 0) or 0)
    except Exception:  # noqa: BLE001 - DNS / 超时 / TLS 失败都归为「没连上」
        return 0


def classify_link_code(code):
    """把状态码翻译成用户能据以行动的结论。"""
    if code == 0:
        # 可能真的没了，也可能只是容器访问不到内网——文案上要留这个余地。
        return "unreachable"
    if code in _LINK_ALIVE_BUT_GUARDED:
        return "blocked"
    if code in (404, 410):
        return "missing"
    if 200 <= code < 400:
        return "ok"
    return "error"


def probe_link(url, proxy="", timeout=LINK_CHECK_TIMEOUT, hops=None):
    """探测单个网址。返回 (status, code)。

    先 HEAD（省流量）；只有 2xx/3xx 才直接采信。其余状态统一用 GET 再确认，
    避免站点/WAF 对 HEAD 返回 4xx/5xx、但正常 GET 实际可访问时产生误判。
    """
    extra = {} if hops is None else {"hops": hops}
    code = _link_probe_once(url, proxy, "HEAD", timeout, **extra)
    if not (200 <= code < 400):
        code = _link_probe_once(url, proxy, "GET", timeout, **extra)
    return classify_link_code(code), code


def check_group_links(group, proxy="", budget=LINK_CHECK_BUDGET, now=None):
    """并发探测分组内的链接。返回 {link_id: {status, code, at}}。

    超出时间预算后剩下的链接不再探测（结果里不出现），由调用方报告为「本次未检查」——
    宁可分几次跑完，也不要把一个请求拖到超时。
    """
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415 - 只有这条路径用得到

    links = [l for l in group.get("links") or [] if not l.get("skip_check")]
    if not links:
        return {}
    stamp = now or _now_str()
    deadline = time.time() + budget
    results = {}

    def probe(link):
        if time.time() >= deadline:
            return None
        status, code = probe_link(link.get("url") or "", proxy)
        return link["id"], {"status": status, "code": code, "at": stamp}

    workers = max(1, min(LINK_CHECK_WORKERS, len(links)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for item in pool.map(probe, links):
            if item:
                results[item[0]] = item[1]
    return results


def persist_link_checks(gid, results):
    """把探测结果合并回**最新的** store。

    探测可能跑几十秒，其间用户完全可能改过这个分组。重新读一次，只按 link id 贴回
    结果；期间被删掉或换了网址的链接直接跳过。
    """
    with _store_lock:
        try:
            store = read_store()
        except RuntimeError:
            return None
        _, group = _find_group(store, gid)
        if group is None:
            return None
        for link in group.get("links") or []:
            found = results.get(link.get("id"))
            if found:
                link["check"] = found
        try:
            write_store(store)
        except RuntimeError:
            return None
        return store


def _find_group(store, gid):
    for i, g in enumerate(store.get("link_groups") or []):
        if g.get("id") == gid:
            return i, g
    return -1, None


def _find_link(group, lid):
    for i, link in enumerate(group.get("links") or []):
        if link.get("id") == lid:
            return i, link
    return -1, None


# 上传图标（base64 data URL，最大 64 KB/个）不随分组数据下发：19 个图标就占了 /api/configs 的 98%，
# 而起始页每开一次都要取一遍。下发时换成带内容哈希的独立地址，浏览器按地址长期缓存，
# 图标换了哈希就变、地址跟着变。导出 / 备份仍然是完整的 data URL。
def custom_icon_version(data_url):
    return hashlib.sha1(str(data_url).encode("ascii", "replace")).hexdigest()[:12]


def public_link(link, gid):
    out = {k: v for k, v in link.items() if k != "custom_icon"}
    icon = link.get("custom_icon") or ""
    if icon:
        out["custom_icon_url"] = "/api/link_icon/{0}/{1}?v={2}".format(
            quote(str(gid), safe=""), quote(str(link.get("id") or ""), safe=""), custom_icon_version(icon))
    return out


def public_link_group(group):
    out = dict(group)
    out["links"] = [public_link(l, group.get("id")) for l in group.get("links") or []]
    return out


def public_link_groups(groups):
    return [public_link_group(g) for g in groups or []]


def _link_groups_response(store, **extra):
    body = {"ok": True, "link_groups": public_link_groups(store["link_groups"])}
    gid = extra.get("group_id")
    if isinstance(extra.get("group"), dict):
        extra["group"] = public_link_group(extra["group"])
    if isinstance(extra.get("link"), dict):
        extra["link"] = public_link(extra["link"], gid)
    if isinstance(extra.get("links"), list):
        extra["links"] = [public_link(l, gid) if isinstance(l, dict) else l for l in extra["links"]]
    body.update(extra)
    return jsonify(body)


@app.get("/api/link_icon/<gid>/<lid>")
def api_link_icon(gid, lid):
    """网址的上传图标。私密模式下与其它接口一样要先解锁（见 enforce_private_mode）。"""
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    _, group = _find_group(store, gid)
    _, link = _find_link(group, lid) if group else (-1, None)
    match = _CUSTOM_ICON_RE.fullmatch((link or {}).get("custom_icon") or "")
    if not match:
        return jsonify({"ok": False, "error": "没有上传图标"}), 404
    version = custom_icon_version(match[0])
    resp = app.response_class(base64.b64decode(match[2]), mimetype=match[1])
    resp.set_etag(version)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    # 地址里带的版本号对得上才敢让浏览器一年内不再问；对不上（旧页面拿着旧地址）就每次校验。
    fresh = request.args.get("v") == version
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable" if fresh else "private, no-cache"
    return resp.make_conditional(request)


def _load_store_or_error():
    try:
        return read_store(), None
    except RuntimeError as exc:
        return None, (jsonify({"ok": False, "error": str(exc)}), 500)


def _save_store_or_error(store):
    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return None


def _home_response(store):
    """首页相关写操作的统一响应：分组与看板站点一起回，前端一次就地更新。"""
    return _link_groups_response(store, bookmarks=[public_bookmark(b) for b in store["bookmarks"]])


def _bookmark_home_target(store, item):
    """校验首页选择里的一条看板站点，返回下标；格式不对抛 ValueError，对不上号抛 LookupError。

    看板站点没有稳定 id，只能用下标定位。下标会因为别处的排序 / 删除而错位，
    所以同时带上网址做核对：对不上就让前端刷新重选，而不是悄悄选中另一个站点。
    """
    if not isinstance(item, dict):
        raise ValueError("首页站点格式无效")
    idx, url = item.get("index"), item.get("url")
    if not isinstance(idx, int) or isinstance(idx, bool) or not isinstance(url, str):
        raise ValueError("首页站点格式无效")
    bookmarks = store["bookmarks"]
    if idx < 0 or idx >= len(bookmarks) or bookmarks[idx].get("url") != url:
        raise LookupError("站点已调整顺序或被删除，请刷新后重新选择")
    return idx


@app.put("/api/library/home")
@_admin_store_edit
def api_library_home(payload):
    """一次保存首页选择；以分组 + 链接 id 定位，不复制链接数据。

    links 必填（网址分组里的选择）；bookmarks 可选（站点看板里的选择，
    形如 [{"index": 0, "url": "https://…"}]）。不带 bookmarks 键时看板的选择保持不变，
    旧客户端因此不会把看板站点从首页清掉。
    """
    selections = payload.get("links") if isinstance(payload, dict) else None
    if not isinstance(selections, list):
        return jsonify({"ok": False, "error": "请选择首页网址"}), 400
    site_selections = payload.get("bookmarks")
    if site_selections is not None and not isinstance(site_selections, list):
        return jsonify({"ok": False, "error": "首页站点格式无效"}), 400
    store, err = _load_store_or_error()
    if err:
        return err
    known = {(g["id"], l["id"]) for g in store["link_groups"] for l in g["links"]}
    selected = set()
    for item in selections:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("group", "id")):
            return jsonify({"ok": False, "error": "首页网址格式无效"}), 400
        key = (item["group"], item["id"])
        if key not in known:
            return jsonify({"ok": False, "error": "网址已移动或删除，请刷新后重新选择"}), 409
        selected.add(key)
    selected_sites = None
    if site_selections is not None:
        selected_sites = set()
        for item in site_selections:
            try:
                selected_sites.add(_bookmark_home_target(store, item))
            except ValueError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
            except LookupError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 409
    # 全部校验通过才动数据：任何一条不合法都不应留下半截修改。
    for group in store["link_groups"]:
        for link in group["links"]:
            link["show_on_home"] = (group["id"], link["id"]) in selected
    if selected_sites is not None:
        for idx, bookmark in enumerate(store["bookmarks"]):
            bookmark["show_on_home"] = idx in selected_sites
    err = _save_store_or_error(store)
    if err:
        return err
    return _home_response(store)


@app.put("/api/bookmarks/<int:idx>/home")
@_admin_store_edit
def api_bookmark_home(payload, idx):
    """单个看板站点「展示到首页 / 从首页移除」。只改这一个标记，不碰接口字段与快照。"""
    if not isinstance(payload, dict) or not isinstance(payload.get("show_on_home"), bool):
        return jsonify({"ok": False, "error": "缺少 show_on_home"}), 400
    store, err = _load_store_or_error()
    if err:
        return err
    try:
        target = _bookmark_home_target(store, {"index": idx, "url": payload.get("url")})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    store["bookmarks"][target]["show_on_home"] = payload["show_on_home"]
    err = _save_store_or_error(store)
    if err:
        return err
    return _home_response(store)


@app.get("/api/link_title")
def api_link_title():
    """添加网址时顺手取网页标题当名称、网页描述当建议（只读开头 128KB、5 秒超时，只回这两段文字）。管理功能。"""
    guard = _guard_admin()
    if guard:
        return guard
    try:
        url = _clean_link_url(request.args.get("url"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    try:
        proxy = str(read_store().get("proxy_url") or "")
    except RuntimeError:
        proxy = ""
    data, ctype, _final, status = _favicon_http_get(url, proxy, FAVICON_TIMEOUT, LINK_TITLE_MAX_BYTES, truncate=True)
    page = data if data and (not ctype or "html" in ctype.lower()) else b""
    title = page_title_from_html(page, ctype)
    if not title:
        return jsonify({"ok": False, "error": "没读到网页标题" if status else "网页打不开"})
    desc = page_desc_from_html(page, ctype)
    return jsonify({"ok": True, "title": title, "desc": "" if desc == title else desc})


@app.post("/api/link_groups")
@_admin_store_edit
def api_link_group_create(payload):
    store, err = _load_store_or_error()
    if err:
        return err
    if len(store["link_groups"]) >= MAX_LINK_GROUPS:
        return jsonify({"ok": False, "error": "分组数量已达上限（{0}）".format(MAX_LINK_GROUPS)}), 400
    try:
        group = clean_link_group(payload, None, {g["id"] for g in store["link_groups"]})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    store["link_groups"].append(group)
    err = _save_store_or_error(store)
    if err:
        return err
    return _link_groups_response(store, group=group)


@app.put("/api/link_groups/<gid>")
@_admin_store_edit
def api_link_group_update(payload, gid):
    store, err = _load_store_or_error()
    if err:
        return err
    pos, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404
    try:
        store["link_groups"][pos] = clean_link_group(payload, existing=group)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    err = _save_store_or_error(store)
    if err:
        return err
    return _link_groups_response(store, group=store["link_groups"][pos])


@app.delete("/api/link_groups/<gid>")
@_admin_store_edit
def api_link_group_delete(_payload, gid):
    store, err = _load_store_or_error()
    if err:
        return err
    pos, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404
    # 整个分组先进回收站（30 天内能原样找回）；放不进去就不删，把原因说出来。
    try:
        trashed = hub_library.put_in_trash("group", group, group["links"], [pos])
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": "没有删除：{0}".format(exc)}), 500
    store["link_groups"].pop(pos)
    err = _save_store_or_error(store)
    if err:
        hub_library.take_out_of_trash(trashed)
        return err
    return _link_groups_response(store, trashed=trashed, library=hub_library.state_for_page(True))


@app.post("/api/link_groups/reorder")
@_admin_store_edit
def api_link_group_reorder(payload):
    """按分组 id 列表重排；order 须恰好为现有全部分组 id 的一个排列。"""
    order = payload.get("order")
    store, err = _load_store_or_error()
    if err:
        return err
    by_id = {g["id"]: g for g in store["link_groups"]}
    if not isinstance(order, list) or sorted(map(str, order)) != sorted(by_id):
        return jsonify({"ok": False, "error": "排序参数无效"}), 400
    store["link_groups"] = [by_id[str(gid)] for gid in order]
    err = _save_store_or_error(store)
    if err:
        return err
    return _link_groups_response(store)


@app.post("/api/link_groups/<gid>/links")
@_admin_store_edit
def api_link_create(payload, gid):
    """新增链接：请求体为单条链接对象，或 {links: [...]} 批量新增（逐条校验，任一失败整体不写入）。"""
    store, err = _load_store_or_error()
    if err:
        return err
    pos, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404
    raw_links = payload.get("links") if isinstance(payload, dict) and "links" in payload else [payload]
    if not isinstance(raw_links, list) or not raw_links:
        return jsonify({"ok": False, "error": "links 需为非空数组"}), 400
    if len(group["links"]) + len(raw_links) > MAX_LINKS_PER_GROUP:
        return jsonify({"ok": False, "error": "单个分组最多 {0} 条链接".format(MAX_LINKS_PER_GROUP)}), 400
    taken = {l["id"] for l in group["links"]}
    created = []
    # 重复提示在写入前算，否则新加的这几条会跟自己撞上。不拦截——同一网址收进
    # 两个分组有时是刻意的，只把事实告诉前端，由用户决定。
    duplicates = []
    for i, raw in enumerate(raw_links):
        try:
            link = clean_link(raw, None, taken)
        except ValueError as exc:
            prefix = "第 {0} 条：".format(i + 1) if len(raw_links) > 1 else ""
            return jsonify({"ok": False, "error": prefix + str(exc)}), 400
        hits = find_duplicate_links(store, link["url"])
        if hits:
            duplicates.append({"url": link["url"], "name": link["name"], "existing": hits})
        taken.add(link["id"])
        created.append(link)
    group["links"].extend(created)
    err = _save_store_or_error(store)
    if err:
        return err
    return _link_groups_response(store, links=created, group_id=gid, duplicates=duplicates)


@app.put("/api/link_groups/<gid>/links/<lid>")
@_admin_store_edit
def api_link_update(payload, gid, lid):
    """更新链接；请求体可带 group 指定目标分组 id 以移动链接（追加到目标分组末尾）。"""
    store, err = _load_store_or_error()
    if err:
        return err
    _, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404
    lpos, link = _find_link(group, lid)
    if link is None:
        return jsonify({"ok": False, "error": "链接不存在"}), 404
    target_gid = str(payload.get("group") or gid)
    _, target = _find_group(store, target_gid)
    if target is None:
        return jsonify({"ok": False, "error": "目标分组不存在"}), 404
    merged = dict(link)
    merged.update({k: v for k, v in payload.items()
                   if k in ("name", "url", "desc", "icon", "tags", "pinned", "skip_check", "show_on_home", "custom_icon")})
    try:
        updated = clean_link(merged, existing=link)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    # 改网址后可能撞上别处已有的同一站点；同样只提示不拦截（排除自己）。
    duplicates = find_duplicate_links(store, updated["url"], skip_id=lid)
    if target is group:
        group["links"][lpos] = updated
    else:
        if len(target["links"]) >= MAX_LINKS_PER_GROUP:
            return jsonify({"ok": False, "error": "目标分组链接已达上限"}), 400
        if any(l["id"] == updated["id"] for l in target["links"]):
            updated["id"] = _gen_link_id({l["id"] for l in target["links"]})
        group["links"].pop(lpos)
        target["links"].append(updated)
    err = _save_store_or_error(store)
    if err:
        return err
    return _link_groups_response(store, link=updated, group_id=target_gid, duplicates=duplicates)


@app.delete("/api/link_groups/<gid>/links/<lid>")
@_admin_store_edit
def api_link_delete(_payload, gid, lid):
    store, err = _load_store_or_error()
    if err:
        return err
    _, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404
    lpos, link = _find_link(group, lid)
    if link is None:
        return jsonify({"ok": False, "error": "链接不存在"}), 404
    try:
        trashed = hub_library.put_in_trash("link", group, [link], [lpos])
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": "没有删除：{0}".format(exc)}), 500
    group["links"].pop(lpos)
    err = _save_store_or_error(store)
    if err:
        hub_library.take_out_of_trash(trashed)
        return err
    return _link_groups_response(store, trashed=trashed, library=hub_library.state_for_page(True))


@app.post("/api/link_groups/<gid>/check")
def api_link_group_check(gid):
    """检查一个分组内的链接是否还活着；需管理密码。

    只在用户点击时才跑：后台定期扫全部收藏等于拿自己的服务器周期性敲打别人的站点。
    单次有时间预算，没跑完的下次再点一次即可。
    """
    guard = _guard_admin()
    if guard:
        return guard
    store, err = _load_store_or_error()
    if err:
        return err
    _, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404

    links = group.get("links") or []
    skipped = sum(1 for l in links if l.get("skip_check"))
    results = check_group_links(group, store.get("proxy_url", ""))
    fresh = persist_link_checks(gid, results)
    if fresh is None:
        return jsonify({"ok": False, "error": "检查结果保存失败"}), 500

    summary = {name: 0 for name in LINK_CHECK_STATUSES}
    for item in results.values():
        summary[item["status"]] = summary.get(item["status"], 0) + 1
    summary["skipped"] = skipped
    # 预算用完时会剩下一些没探测的，说清楚才不会让人以为「检查过了、没问题」。
    summary["pending"] = max(0, len(links) - skipped - len(results))
    return _link_groups_response(fresh, group_id=gid, checked=len(results), summary=summary)


@app.post("/api/link_groups/<gid>/links/reorder")
@_admin_store_edit
def api_link_reorder(payload, gid):
    """按链接 id 列表重排分组内顺序；order 须恰好为该分组全部链接 id 的一个排列。"""
    order = payload.get("order")
    store, err = _load_store_or_error()
    if err:
        return err
    _, group = _find_group(store, gid)
    if group is None:
        return jsonify({"ok": False, "error": "分组不存在"}), 404
    by_id = {l["id"]: l for l in group["links"]}
    if not isinstance(order, list) or sorted(map(str, order)) != sorted(by_id):
        return jsonify({"ok": False, "error": "排序参数无效"}), 400
    group["links"] = [by_id[str(lid)] for lid in order]
    err = _save_store_or_error(store)
    if err:
        return err
    return _link_groups_response(store)


# =========================
# 站点图标（favicon）：抓取 → 本地缓存 → 失败由前端回退首字母
# =========================
# 只为「已经出现在配置里」的 origin 抓取图标：本接口必须开放访问（未解锁的只读访客也要看到
# 图标），若允许任意 URL 就等于对外开放一个转发器，因此用 store 里的 origin 白名单兜住。
# 白名单里的地址都是管理员自己添加的（含内网自建服务），故不额外拦私有网段。

FAVICON_DIR = DATA_DIR / "favicons"
FAVICON_OK_TTL = 7 * 24 * 3600        # 抓到图标后的缓存有效期
FAVICON_FAIL_TTL = 6 * 3600           # 失败的负缓存有效期，避免反复抓死站
# 单个图标体积上限：不少站点直接拿几百 KB 的 Logo.png 当 favicon，卡太死会白白丢图标。
FAVICON_MAX_BYTES = 512 * 1024
FAVICON_HTML_MAX_BYTES = 256 * 1024   # 首页 HTML 只读前若干字节用于找 <link rel=icon>（超出即截断）
FAVICON_TIMEOUT = 5                   # 单次请求超时（秒）
FAVICON_BUDGET = 12                   # 单个 origin 的总抓取时间预算（秒）
FAVICON_MAX_CANDIDATES = 4
# 选图策略变了（例如改为高清优先）就 +1：旧版本抓下来的缓存视为过期并重抓，
# 不必等 7 天 TTL；重抓失败时仍沿用旧图，不会因为升级反而丢图标。
FAVICON_CACHE_VERSION = 2
FAVICON_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
# Cloudflare 一类 WAF 会因为 urllib 的 TLS 指纹直接挡掉；这些状态码才值得换 curl_cffi 重试，
# 连不上 / 超时不重试，免得把死站的等待时间翻倍。
_FAVICON_WAF_STATUSES = frozenset({403, 405, 406, 409, 429, 503})
# 同时向外抓取的上限：gunicorn 线程数有限，抓图标不能把线程全占满。
_favicon_fetch_slots = threading.BoundedSemaphore(3)
_favicon_curl = {"mod": None, "tried": False}
_favicon_locks = {}
_favicon_locks_guard = threading.Lock()
# origin 白名单按 config.json 的 mtime 缓存，避免每个图标请求都解析一遍配置。
_favicon_ctx = {"stamp": object(), "origins": frozenset(), "proxy": ""}

_FAVICON_LINK_RE = re.compile(r"<link\b([^>]*)>", re.I)
_FAVICON_BASE_RE = re.compile(r"<base\b([^>]*)>", re.I)
_FAVICON_ATTR_RE = re.compile(r"""([a-zA-Z][\w:.-]*)\s*=\s*("[^"]*"|'[^']*'|[^\s"'`=<>]+)""")
_FAVICON_SIZE_RE = re.compile(r"(\d+)\s*[xX]\s*\d+")


class _FaviconRedirectHandler(urllib.request.HTTPRedirectHandler):
    """只跟随 http(s) 跳转，挡掉 ftp/file 等协议。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlparse(newurl).scheme not in ("http", "https"):
            return None
        return urllib.request.HTTPRedirectHandler.redirect_request(
            self, req, fp, code, msg, headers, newurl
        )


class _HopRecorder(_FaviconRedirectHandler):
    """记下一路的跳转（状态码, 新地址），用来判断是不是永久搬了家。"""

    def __init__(self, hops):
        self.hops = hops

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.hops.append((code, newurl))
        return _FaviconRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)


def favicon_origin(url):
    """把任意站点地址归一化为 scheme://host[:port]；非 http(s) 或无主机名返回空串。"""
    try:
        parts = urlparse(str(url if url is not None else "").strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    netloc = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return ""
    if port and port != (443 if parts.scheme == "https" else 80):
        netloc = "{0}:{1}".format(netloc, port)
    return "{0}://{1}".format(parts.scheme, netloc)


def _favicon_context():
    """返回 (允许抓取的 origin 集合, 代理地址)，按 config.json 的 mtime 缓存。"""
    try:
        stamp = Path(CONFIG_FILE).stat().st_mtime_ns
    except OSError:
        stamp = None
    if stamp is not None and _favicon_ctx["stamp"] == stamp:
        return _favicon_ctx["origins"], _favicon_ctx["proxy"]
    try:
        store = read_store()
    except RuntimeError:
        return frozenset(), ""
    origins = set()
    for bookmark in store.get("bookmarks") or []:
        origins.add(favicon_origin(bookmark.get("url")))
    for group in store.get("link_groups") or []:
        for link in group.get("links") or []:
            origins.add(favicon_origin(link.get("url")))
    for cfg in store.get("configs") or []:
        origins.add(favicon_origin(cfg.get("base_url")))
    origins.discard("")
    proxy = str(store.get("proxy_url") or "").strip()
    _favicon_ctx.update({"stamp": stamp, "origins": frozenset(origins), "proxy": proxy})
    return _favicon_ctx["origins"], proxy


def sniff_image_mime(data):
    """按魔数判断图片类型；不是已知图片（例如站点用 200 返回了一个 HTML 错误页）返回空串。"""
    if not data:
        return ""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00"):
        return "image/x-icon"
    if data[:2] == b"BM":
        return "image/bmp"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:512].lstrip().lower()
    if head.startswith(b"<?xml") or head.startswith(b"<!doctype svg") or b"<svg" in head:
        return "image/svg+xml"
    return ""


_FAVICON_HEADERS = {
    "User-Agent": FAVICON_UA,
    "Accept": "text/html,image/avif,image/webp,image/apng,image/svg+xml,image/*;q=0.8,*/*;q=0.5",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _favicon_curl_requests():
    """按需加载 curl_cffi.requests（本仓库已依赖它做浏览器 TLS 指纹）。

    不走 gyqd.load_curl_requests：那条路径在缺依赖时会触发 pip 自动安装，不能放在 Web 请求里。
    """
    if not _favicon_curl["tried"]:
        _favicon_curl["tried"] = True
        try:
            import curl_cffi.requests as curl_requests  # noqa: PLC0415 - 可选依赖，按需导入
            _favicon_curl["mod"] = curl_requests
        except Exception:  # noqa: BLE001 - 缺失或加载失败都只是退回 urllib
            _favicon_curl["mod"] = None
    return _favicon_curl["mod"]


def _favicon_urllib_get(url, proxy, timeout, max_bytes, truncate=False):
    """标准库抓取。返回 (data, content_type, final_url, status)，status=0 表示根本没连上。

    truncate=True 时超过 max_bytes 只截断前 max_bytes 字节（首页 HTML 用：<link rel=icon>
    都写在 <head> 里，截断不影响解析）；默认超限即整份丢弃（图标本体截一半就是坏图）。
    """
    req = urllib.request.Request(url, headers=dict(_FAVICON_HEADERS))
    handlers = [_FaviconRedirectHandler()]
    # urllib 的 ProxyHandler 不支持 socks；配的是 socks 时交给下面的 curl_cffi 分支。
    if proxy and not proxy.lower().startswith("socks"):
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode() or 0)
            if status != 200:
                return None, "", "", status
            data = resp.read(max_bytes + 1)
            if not data:
                return None, "", "", status
            if len(data) > max_bytes:
                if not truncate:
                    return None, "", "", status
                data = data[:max_bytes]
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return data, ctype, resp.geturl() or url, status
    except urllib.error.HTTPError as exc:
        try:
            exc.read()
        except Exception:  # noqa: BLE001 - 只是为了尽快释放连接
            pass
        return None, "", "", int(getattr(exc, "code", 0) or 0)
    except Exception:  # noqa: BLE001 - DNS / 超时 / TLS 失败都只意味着这个候选不可用
        return None, "", "", 0


def _favicon_curl_get(url, proxy, timeout, max_bytes, truncate=False):
    """用 curl_cffi 的 Chrome 指纹重试；同时是 socks 代理下唯一能走通的路径。

    truncate 的含义与 _favicon_urllib_get 一致。"""
    curl_requests = _favicon_curl_requests()
    if curl_requests is None:
        return None, "", "", 0
    kwargs = {
        "method": "GET", "url": url, "headers": gyqd.curl_headers(_FAVICON_HEADERS),
        "timeout": timeout, "impersonate": gyqd.CURL_IMPERSONATE_BROWSER,
    }
    proxies = gyqd.proxy_mapping(proxy)
    if proxies:
        kwargs["proxies"] = proxies
    try:
        resp = curl_requests.request(**kwargs)
        status = int(resp.status_code)
        if status != 200:
            return None, "", "", status
        data = resp.content or b""
        if not data:
            return None, "", "", status
        if len(data) > max_bytes:
            if not truncate:
                return None, "", "", status
            data = data[:max_bytes]
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return data, ctype, str(resp.url or url), status
    except Exception:  # noqa: BLE001 - 可选路径，失败即放弃该候选
        return None, "", "", 0


_TITLE_RE = re.compile(rb"<title[^>]*>(.*?)</title\s*>", re.I | re.S)
_META_RE = re.compile(rb"<meta\b([^>]{1,4000})>", re.I)
_CHARSET_RE = re.compile(rb"""charset\s*=\s*["']?([A-Za-z0-9_\-]+)""", re.I)
LINK_TITLE_MAX_BYTES = 128 * 1024
LINK_TITLE_LIMIT = 60   # 与「添加网址」弹窗里名称框的 maxlength 一致


def _decode_page_piece(raw, data, content_type=""):
    """按响应头或 <meta charset> 解码网页里截出来的一小段（不反转义实体，由调用方在拆完标签之后做）。"""
    charset = ""
    found = _CHARSET_RE.search((content_type or "").encode("latin-1", "ignore")) or _CHARSET_RE.search(data[:4096])
    if found:
        charset = found.group(1).decode("ascii", "ignore")
    text = None
    for enc in (charset, "utf-8", "gb18030"):
        if not enc:
            continue
        try:
            text = raw.decode(enc)
            break
        except (LookupError, UnicodeDecodeError):
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    return text


def _unescape_line(text):
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def page_title_from_html(data, content_type=""):
    """从网页开头取 <title>，截到 60 字。"""
    match = _TITLE_RE.search(data or b"")
    return _unescape_line(_decode_page_piece(match.group(1), data, content_type))[:LINK_TITLE_LIMIT] if match else ""


def page_desc_from_html(data, content_type=""):
    """从网页开头取 <meta name="description">（没有就看 og:description），截到 160 字——和描述框的上限一致。"""
    found = {}
    for match in _META_RE.finditer(data or b""):
        attrs = _favicon_attrs(_decode_page_piece(match.group(1), data, content_type))
        kind = (attrs.get("name") or attrs.get("property") or "").lower()
        if kind in ("description", "og:description", "twitter:description") and attrs.get("content"):
            found.setdefault(kind, _unescape_line(attrs["content"])[:160])
    return found.get("description") or found.get("og:description") or found.get("twitter:description") or ""


def _favicon_http_get(url, proxy, timeout, max_bytes, truncate=False):
    """抓取单个 URL，最多读 max_bytes 字节；truncate=True 时超限只截断而不丢弃。

    返回 (data, content_type, final_url, status)；status=0 表示连都没连上（DNS / 超时 / TLS）。
    """
    socks = bool(proxy) and proxy.lower().startswith("socks")
    if not socks:
        data, ctype, final_url, status = _favicon_urllib_get(url, proxy, timeout, max_bytes, truncate)
        if data is not None or status not in _FAVICON_WAF_STATUSES:
            return data, ctype, final_url, status
    return _favicon_curl_get(url, proxy, timeout, max_bytes, truncate)


def _favicon_attrs(chunk):
    attrs = {}
    for name, value in _FAVICON_ATTR_RE.findall(chunk or ""):
        attrs[name.lower()] = value.strip("\"'").strip()
    return attrs


# 首页图标视图把站点图标放大到 60px 左右（高分屏上是 120~180 物理像素），16/32px 的 favicon
# 拉到这个尺寸会糊成一团。打分因此以「够不够清晰」为先：矢量与 120~256px 的位图最优，
# apple-touch-icon 即使不写 sizes 也按约定的 180px 计；32px 以下的小图标垫底。
_FAVICON_TOUCH_DEFAULT_PX = 180
# 站点没声明高清图标时，值得按约定路径再探一次 /apple-touch-icon.png：它的分数压在
# 「声明了 ≥64px 的图标」之下、「只声明了小图标 / 没写尺寸」之上。
_FAVICON_CONVENTIONAL_TOUCH_SCORE = 56


def _favicon_size_score(best):
    if best >= 120:
        return 30 if best <= 256 else (22 if best <= 512 else 10)
    if best >= 64:
        return 24
    return 14 if best >= 32 else 4


def _favicon_link_score(attrs):
    """rel / sizes / type 综合打分：清晰度优先。高清（矢量、120~256px、apple-touch-icon）在前，小 favicon 垫底。"""
    rel = (attrs.get("rel") or "").lower()
    touch = "apple-touch-icon" in rel
    if touch:
        score = 38
    elif "mask-icon" in rel:
        return 5  # 单色剪影，只在别的都拿不到时才用
    else:
        score = 40
    sizes = (attrs.get("sizes") or "").lower()
    if sizes == "any" or (attrs.get("type") or "").lower() == "image/svg+xml":
        return score + 30
    nums = [int(n) for n in _FAVICON_SIZE_RE.findall(sizes)]
    if nums:
        return score + _favicon_size_score(max(nums))
    # 没写 sizes：apple-touch-icon 约定就是 180px；普通 icon 多半是 16/32px 的 .ico。
    return score + (_favicon_size_score(_FAVICON_TOUCH_DEFAULT_PX) if touch else 8)


def _favicon_scored_candidates(html, page_url):
    """首页 HTML 里声明的图标候选：[(score, url)]，已按清晰度排序并去重。"""
    head = html.split("</head>", 1)[0] if "</head>" in html else html
    base = page_url
    base_tag = _FAVICON_BASE_RE.search(head)
    if base_tag:
        href = _favicon_attrs(base_tag.group(1)).get("href")
        if href:
            try:
                base = urljoin(page_url, href)
            except ValueError:
                base = page_url
    found = []
    for match in _FAVICON_LINK_RE.finditer(head):
        attrs = _favicon_attrs(match.group(1))
        if "icon" not in (attrs.get("rel") or "").lower():
            continue
        href = attrs.get("href") or ""
        if not href or href.lower().startswith(("javascript:", "about:", "data:")):
            continue
        try:
            url = urljoin(base, href)
        except ValueError:
            continue
        if urlparse(url).scheme not in ("http", "https"):
            continue
        found.append((_favicon_link_score(attrs), len(found), url))
    found.sort(key=lambda item: (-item[0], item[1]))
    scored, seen = [], set()
    for score, _, url in found:
        if url in seen:
            continue
        seen.add(url)
        scored.append((score, url))
    return scored


def favicon_candidates(html, page_url):
    """从首页 HTML 抽出图标候选，按清晰度排序。相对路径 / 协议相对路径 / <base href> 都会解析为绝对地址。"""
    return [url for _, url in _favicon_scored_candidates(html, page_url)]


def _favicon_fetch_plan(origin, scored):
    """实际抓取顺序：声明的候选 + 约定路径的 /apple-touch-icon.png（按分数插队）+ 兜底 /favicon.ico。"""
    touch = origin + "/apple-touch-icon.png"
    merged = list(scored)
    if touch not in [url for _, url in merged]:
        merged.append((_FAVICON_CONVENTIONAL_TOUCH_SCORE, touch))
        # 稳定排序：同分时站点自己声明的仍排在约定路径之前。
        merged.sort(key=lambda item: -item[0])
    urls = [url for _, url in merged][:FAVICON_MAX_CANDIDATES]
    fallback = origin + "/favicon.ico"
    if fallback not in urls:
        urls.append(fallback)
    return urls


def _favicon_fetch(origin, proxy):
    """按候选顺序抓取图标，返回 (data, mime)；全部失败返回 (None, "")。"""
    deadline = time.monotonic() + FAVICON_BUDGET
    candidates = []
    # 首页超过 FAVICON_HTML_MAX_BYTES 时截断而不是整份丢弃：<link rel=icon> 都在 <head> 里，
    # 前 256KB 足够解析；整份丢弃会让首页大的站点白白退化成只试 /favicon.ico。
    page, ctype, final_url, status = _favicon_http_get(
        origin + "/", proxy, FAVICON_TIMEOUT, FAVICON_HTML_MAX_BYTES, truncate=True)
    # 首页连都连不上（内网地址、域名不存在、端口关闭）时，同 origin 的 /favicon.ico 也一定连不上，
    # 再试一次只是让整个请求多等一个超时；HTTP 错误码（403/404…）则说明服务活着，值得继续试。
    if page is None and status == 0:
        return None, ""
    if page and (not ctype or "html" in ctype or "xml" in ctype):
        candidates = _favicon_scored_candidates(page.decode("utf-8", errors="replace"), final_url or origin + "/")
    # 站点没有声明高清图标（或首页就抓不到）时，依次回落到约定俗成的
    # /apple-touch-icon.png 与 /favicon.ico；兜底的 /favicon.ico 不占候选名额。
    for url in _favicon_fetch_plan(origin, candidates):
        if time.monotonic() >= deadline:
            break
        data = _favicon_http_get(url, proxy, FAVICON_TIMEOUT, FAVICON_MAX_BYTES)[0]
        mime = sniff_image_mime(data)
        if mime:
            return data, mime
    return None, ""


# SVG 图标常带「深色模式换白色画法」的分支：@media (prefers-color-scheme: dark) { … fill: #fff }。
# 放进 <img> 以后，这个分支看的是页面此刻的深浅色（Chromium 取 <img> 自己的 color-scheme，Safari 取系统），
# 而本站按「一张图一种底板」量明暗（前端 markIconTone，按站点记住）——同一张图在壁纸首页、深色主题下是白的，
# 在浅色页面、系统切回白天后是黑的，于是黑图配的浅色底板上出现一张白图，整块发白、看不清。
# 下发时把这类条件写死成「浅色」：dark 分支永不命中、light 分支恒命中，图标在任何页面、任何时刻都是同一种画法，
# 底板按它量一次就一直对。只改媒体条件本身，其余内容原样；磁盘缓存里存的仍是原图。
_SVG_SCHEME_RE = re.compile(rb"\(\s*prefers-color-scheme\s*:\s*(dark|light)\s*\)", re.I)
_SVG_SCHEME_NEVER = b"((max-width: 0px) and (min-width: 1px))"   # 合法且恒假，套在 not 里也照常取反
_SVG_SCHEME_ALWAYS = b"(min-width: 0px)"


def favicon_fixed_scheme(data):
    """把 SVG 图标里的 prefers-color-scheme 条件固定成浅色（见上）。不含这类条件的原样返回。"""
    if not data or b"prefers-color-scheme" not in data.lower():
        return data
    return _SVG_SCHEME_RE.sub(
        lambda m: _SVG_SCHEME_NEVER if m.group(1).lower() == b"dark" else _SVG_SCHEME_ALWAYS, data)


def _favicon_key(origin):
    return hashlib.sha1(origin.encode("utf-8")).hexdigest()


def _favicon_cache_read(origin, allow_outdated=False):
    """命中且未过期返回 {'ok': bool, 'data':, 'mime':}；未命中/过期返回 None。

    旧选图策略留下的条目（v 不等于 FAVICON_CACHE_VERSION）默认当作未命中；
    allow_outdated=True 时版本和有效期都不看，只要磁盘上还有一张好图就返回，供重抓失败后兜底：
    站点恰好在 7 天到期那一刻打不开（重启、升级、网络抖一下），不能因此让图标退成首字母 6 小时。"""
    key = _favicon_key(origin)
    try:
        meta = json.loads((FAVICON_DIR / (key + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get("origin") != origin:
        return None
    if meta.get("v") != FAVICON_CACHE_VERSION and not allow_outdated:
        return None
    try:
        age = time.time() - float(meta.get("fetched_at") or 0)
    except (TypeError, ValueError):
        return None
    ok = bool(meta.get("ok"))
    if allow_outdated and not ok:
        return None
    if not allow_outdated and (age < 0 or age > (FAVICON_OK_TTL if ok else FAVICON_FAIL_TTL)):
        return None
    if not ok:
        return {"ok": False, "data": None, "mime": ""}
    try:
        data = (FAVICON_DIR / (key + ".bin")).read_bytes()
    except OSError:
        return None
    return {"ok": True, "data": data, "mime": str(meta.get("mime") or "image/png")}


def _favicon_cache_write(origin, data, mime, retry_after=None):
    """写入缓存；失败（例如数据目录只读）只影响命中率，不影响接口可用性。

    retry_after（秒）：这份缓存多久之后就该重抓，默认按成功 / 失败各自的有效期。
    重抓失败、沿用旧图时传 FAVICON_FAIL_TTL——旧图照常用，但不必再等满 7 天才试下一次。"""
    key = _favicon_key(origin)
    fetched_at = time.time()
    if data and retry_after is not None:
        fetched_at -= max(0, FAVICON_OK_TTL - retry_after)
    try:
        FAVICON_DIR.mkdir(parents=True, exist_ok=True)
        if data:
            (FAVICON_DIR / (key + ".bin")).write_bytes(data)
        (FAVICON_DIR / (key + ".json")).write_text(
            json.dumps({"origin": origin, "ok": bool(data), "mime": mime, "fetched_at": fetched_at,
                        "v": FAVICON_CACHE_VERSION}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _favicon_origin_lock(key):
    with _favicon_locks_guard:
        if len(_favicon_locks) > 512:
            _favicon_locks.clear()
        lock = _favicon_locks.get(key)
        if lock is None:
            lock = _favicon_locks[key] = threading.Lock()
        return lock


def _favicon_missing():
    """抓不到图标：返回 404（带缓存），前端据此稳定回退到首字母 / 上传图。

    浏览器缓存这个 404 三小时（服务端的负缓存是 6 小时）：内网地址、被 Cloudflare 拦下的站点抓不到是常态，
    以前 30 分钟就过期，起始页每隔半小时打开一次就要把这十来个注定失败的请求再发一遍。
    """
    resp = jsonify({"ok": False, "error": "未找到站点图标"})
    resp.headers["Cache-Control"] = "public, max-age=%d" % (FAVICON_FAIL_TTL // 2)
    return resp, 404


@app.get("/api/favicon")
def api_favicon():
    """返回站点图标（磁盘缓存优先）。开放访问，但只接受配置里已存在的 origin。"""
    origin = favicon_origin(request.args.get("u", ""))
    if not origin:
        return jsonify({"ok": False, "error": "网址无效"}), 400
    allowed, proxy = _favicon_context()
    if origin not in allowed and not (admin_ok() and hub_library.knows_origin(origin)):   # 稍后看 / 订阅里的站点：只有管理员能取
        return _favicon_missing()
    hit = _favicon_cache_read(origin)
    if hit is None:
        with _favicon_origin_lock(_favicon_key(origin)):
            hit = _favicon_cache_read(origin)  # 等锁期间可能已被同批请求抓好
            if hit is None:
                with _favicon_fetch_slots:
                    data, mime = _favicon_fetch(origin, proxy)
                retry_after = None
                if not data:
                    # 重抓没成功（升级选图策略后、或 7 天到期时站点恰好打不开）：磁盘上还有好图就继续用它，
                    # 过一个失败有效期再试，而不是把图标换成首字母。
                    stale = _favicon_cache_read(origin, allow_outdated=True)
                    if stale and stale.get("ok"):
                        data, mime = stale["data"], stale["mime"]
                        retry_after = FAVICON_FAIL_TTL
                _favicon_cache_write(origin, data, mime, retry_after)
                hit = {"ok": bool(data), "data": data, "mime": mime}
    if not hit.get("ok"):
        return _favicon_missing()
    body = favicon_fixed_scheme(hit["data"]) if hit["mime"] == "image/svg+xml" else hit["data"]
    resp = app.response_class(body, mimetype=hit["mime"])
    resp.headers["Cache-Control"] = "public, max-age=86400"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    # 内容来自第三方（SVG 可内嵌脚本）：直接访问该地址时用 CSP 关死脚本与外部加载。
    resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    resp.headers["Content-Disposition"] = "inline"
    # 一天的新鲜期过后浏览器会回来重新验证：图标没变就是一个 304，首页上百个图标不必每天整份重下一遍。
    resp.set_etag(hashlib.sha1(body).hexdigest())
    return resp.make_conditional(request)


# =========================
# 首页壁纸（自定义上传）
# =========================
#
# 页面 CSP 是 img-src 'self' data:，壁纸只能同源提供：内置的几张在 static/wallpapers/，
# 自己上传的那张存到 data/wallpaper/（随 bind mount 持久化，不进 config.json，也不进导出）。
# 起始页每开一个标签页都会请求壁纸，外链图床等于把使用习惯交给第三方，所以不为它放宽 CSP。
WALLPAPER_MAX_BYTES = 2 * 1024 * 1024
# 只收位图：SVG 能内嵌脚本，GIF / BMP / ICO 当壁纸没有意义。
WALLPAPER_MIMES = frozenset({"image/png", "image/jpeg", "image/webp"})
_wallpaper_lock = threading.Lock()


def _wallpaper_paths():
    # 每次现取 DATA_DIR：测试会把它重定向到逐用例的临时目录。
    root = DATA_DIR / "wallpaper"
    return root, root / "custom.bin", root / "custom.json"


def wallpaper_meta():
    """已上传壁纸的元数据 {'v':, 'mime':, 'lum':, 'bytes':}；没有或损坏返回 None。"""
    _, bin_path, meta_path = _wallpaper_paths()
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get("mime") not in WALLPAPER_MIMES or not bin_path.is_file():
        return None
    if not re.fullmatch(r"[0-9a-f]{16}", str(meta.get("v") or "")):
        return None
    return meta


def public_wallpaper():
    """随 /api/configs 下发给页面的壁纸信息：有没有自定义壁纸、版本号（缓存键）、亮度提示。"""
    meta = wallpaper_meta()
    if not meta:
        return {"custom": False, "v": "", "lum": None}
    return {"custom": True, "v": meta["v"], "lum": meta.get("lum")}


def _clean_wallpaper_lum(raw):
    """前端量出来的画面亮度（0~1，用来决定遮罩最少要压多暗）；不可信就丢掉，由前端按最亮处理。"""
    try:
        lum = float(raw)
    except (TypeError, ValueError):
        return None
    if lum != lum or lum < 0 or lum > 1:
        return None
    return round(lum, 3)


def _wallpaper_write(path, data):
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, str(path))
        tmp_path = None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@app.get("/api/wallpaper")
def api_wallpaper():
    """返回上传的首页壁纸。开放访问（私密模式未解锁时由全局拦截挡住）。"""
    # 元数据与图片字节在同一把锁里读：正好撞上替换上传时，不会拿到「新图配旧类型 / 旧 ETag」。
    with _wallpaper_lock:
        meta = wallpaper_meta()
        try:
            data = _wallpaper_paths()[1].read_bytes() if meta else None
        except OSError:
            data = None
    if not meta or data is None:
        return jsonify({"ok": False, "error": "还没有上传壁纸"}), 404
    resp = app.response_class(data, mimetype=meta["mime"])
    resp.set_etag(meta["v"])
    # 页面带着 ?v=<内容哈希> 来取：内容变了地址就变，可以放心长缓存；裸地址则每次校验。
    if request.args.get("v") == meta["v"]:
        resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    else:
        resp.headers["Cache-Control"] = "private, no-cache"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers["Content-Disposition"] = "inline"
    return resp.make_conditional(request)


@app.put("/api/wallpaper")
def api_wallpaper_upload():
    guard = _guard_admin()
    if guard:
        return guard
    data = request.get_data(cache=False)
    if not data:
        return jsonify({"ok": False, "error": "没有收到图片"}), 400
    if len(data) > WALLPAPER_MAX_BYTES:
        return jsonify({"ok": False, "error": "壁纸过大（上限 {0:.0f} MB）".format(WALLPAPER_MAX_BYTES / 1024.0 / 1024.0)}), 413
    # 类型以魔数为准，不信 Content-Type：改个请求头就能把 HTML / SVG 塞进来。
    mime = sniff_image_mime(data)
    if mime not in WALLPAPER_MIMES:
        return jsonify({"ok": False, "error": "只支持 PNG / JPEG / WebP 图片"}), 400
    meta = {
        "v": hashlib.sha256(data).hexdigest()[:16],
        "mime": mime,
        "bytes": len(data),
        "lum": _clean_wallpaper_lum(request.args.get("lum")),
        "updated_at": _now_str(),
    }
    root, bin_path, meta_path = _wallpaper_paths()
    try:
        with _wallpaper_lock:
            root.mkdir(parents=True, exist_ok=True)
            _wallpaper_write(bin_path, data)
            _wallpaper_write(meta_path, json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    except OSError:
        return jsonify({"ok": False, "error": "壁纸保存失败：数据目录不可写"}), 500
    return jsonify({"ok": True, "wallpaper": public_wallpaper()})


@app.delete("/api/wallpaper")
def api_wallpaper_delete():
    guard = _guard_admin()
    if guard:
        return guard
    with _wallpaper_lock:
        for path in _wallpaper_paths()[1:]:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                return jsonify({"ok": False, "error": "壁纸删除失败：数据目录不可写"}), 500
    return jsonify({"ok": True, "wallpaper": public_wallpaper()})


# =========================
# 首页待办
# =========================
#
# 待办单独存一个 data/todos.json，不进 config.json：
# - 勾一下就是一次写入。放进 config.json 的话，「写入前留 .bak」会被勾选动作刷掉，
#   误删分组之后再勾一条待办，能救命的那份 .bak 就没了；
# - config.json 装着全部凭据，后台的定时刷新也在写它，没必要让高频的小改动去凑这个热闹。
# 这里的读改写全程持锁（gunicorn 单进程多线程），自己留一份 .bak；
# 「导出 JSON」会带上 todos 键，导入时有这个键才覆盖，所以整份备份照样带得走。
#
# 待办比收藏更私人：设了管理密码时读写都要解锁，开放的 /api/configs 也不会下发。
MAX_TODOS = 200
TODO_TEXT_MAX = 200
_todos_lock = threading.Lock()


def _todos_path():
    # 每次现取 DATA_DIR：测试会把它重定向到逐用例的临时目录。
    return Path(DATA_DIR) / "todos.json"


def _clean_todo_text(value):
    if not isinstance(value, str):
        raise ValueError("待办内容需为文字")
    text = re.sub(r"\s+", " ", value).strip()
    if not text:
        raise ValueError("待办内容不能为空")
    if len(text) > TODO_TEXT_MAX:
        raise ValueError("待办内容过长（最多 {0} 字）".format(TODO_TEXT_MAX))
    return text


def _todo_stamp(value, fallback=""):
    value = str(value or "").strip()
    return value if _STAMP_RE.match(value) else fallback


def _coerce_todos(raw):
    """读取 / 导入路径的宽松规整：不抛错，丢掉没有内容的项，修好重复或非法的 id。"""
    items, taken = [], set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        text = _squash_text(item.get("text"), TODO_TEXT_MAX)
        if not text:
            continue
        tid = str(item.get("id") or "").strip()
        if not _LINK_ID_RE.match(tid) or tid in taken:
            tid = _gen_link_id(taken)
        taken.add(tid)
        done = bool(item.get("done"))
        created = _todo_stamp(item.get("created_at"))
        items.append({
            "id": tid, "text": text, "done": done,
            "created_at": created,
            "updated_at": _todo_stamp(item.get("updated_at"), created),
            "done_at": _todo_stamp(item.get("done_at")) if done else "",
        })
        if len(items) >= MAX_TODOS:
            break
    return items


def read_todos():
    path = _todos_path()
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise RuntimeError("读取待办失败：{0}".format(exc))
    return _coerce_todos(raw.get("todos") if isinstance(raw, dict) else raw)


def _write_todos_locked(items):
    """调用方须已持有 _todos_lock。"""
    path = _todos_path()
    text = json.dumps({"todos": items}, ensure_ascii=False, indent=2)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _backup_before_write(path)
        _write_text_atomic(path, text)
    except OSError as exc:
        raise RuntimeError("待办写入失败（请检查数据目录是否可写）：{0}".format(exc))


def mutate_todos(change, *, mirror=False):
    """锁内读改写，返回当前列表。change 显式返回 False 表示无需落盘 / 排队镜像。"""
    with _todos_lock:
        items = read_todos()
        if change(items) is not False:   # 同一条创建请求重送：只回当前列表，不重复落盘 / 镜像
            _write_todos_locked(items)
            if mirror:
                mirror_todos_later(items)   # 只排队；按落盘顺序交给后台镜像
        return items


def _todos_call(change):
    """待办写接口的公共骨架：鉴权 → 锁内修改 → 统一的错误映射。"""
    guard = _guard_admin()
    if guard:
        return guard
    try:
        items = mutate_todos(change, mirror=True)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "todos": items})


def _find_todo(items, tid):
    for pos, item in enumerate(items):
        if item["id"] == tid:
            return pos
    raise LookupError("这条待办已不存在，请刷新")


@app.get("/api/todos")
def api_todos():
    guard = _guard_admin()
    if guard:
        return guard
    try:
        return jsonify({"ok": True, "todos": read_todos()})
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/api/todos")
def api_todo_create():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(items):
        text = _clean_todo_text(payload.get("text"))
        tid = payload.get("create_id")
        if tid is not None:
            if not isinstance(tid, str) or not re.fullmatch(r"[0-9a-f]{32}", tid):
                raise ValueError("无效的待办提交标识")
            # 客户端只在重试同一草稿时复用此 id。迟到的重试也不能覆盖另一台设备后来的编辑。
            if any(t["id"] == tid for t in items):
                return False
        if len(items) >= MAX_TODOS:
            raise ValueError("待办最多 {0} 条，先清掉一些已完成的吧".format(MAX_TODOS))
        now = _now_str()
        # 新待办放最前面：刚记下的事通常就是接下来要做的事。
        items.insert(0, {"id": tid or _gen_link_id({t["id"] for t in items}), "text": text, "done": False,
                         "created_at": now, "updated_at": now, "done_at": ""})
    return _todos_call(change)


@app.put("/api/todos/<tid>")
def api_todo_update(tid):
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(items):
        if "text" not in payload and "done" not in payload:
            raise ValueError("缺少 text 或 done")
        if "done" in payload and not isinstance(payload["done"], bool):
            raise ValueError("done 需为布尔值")
        text = _clean_todo_text(payload["text"]) if "text" in payload else None
        item = items[_find_todo(items, tid)]
        now = _now_str()
        if text is not None:
            item["text"] = text
        if "done" in payload and payload["done"] != item["done"]:
            item["done"] = payload["done"]
            item["done_at"] = now if item["done"] else ""
        item["updated_at"] = now
    return _todos_call(change)


@app.delete("/api/todos/<tid>")
def api_todo_delete(tid):
    return _todos_call(lambda items: items.pop(_find_todo(items, tid)))


@app.post("/api/todos/clear_done")
def api_todos_clear_done():
    def change(items):
        items[:] = [t for t in items if not t["done"]]
    return _todos_call(change)


@app.post("/api/todos/reorder")
def api_todos_reorder():
    """按 id 列表重排；order 须恰好为现有全部待办 id 的一个排列。"""
    payload = request.get_json(silent=True)
    order = payload.get("order") if isinstance(payload, dict) else None

    def change(items):
        by_id = {t["id"]: t for t in items}
        if not isinstance(order, list) or sorted(map(str, order)) != sorted(by_id):
            raise ValueError("排序参数无效，请刷新后重试")
        items[:] = [by_id[str(tid)] for tid in order]
    return _todos_call(change)


@app.post("/api/todos/<tid>/move")
def api_todo_move(tid):
    """把一条待办挪到另一条的前面 / 后面：{"before": id} 或 {"after": id}，二选一。

    拖拽排序走这里而不是 reorder：reorder 要的是「全部 id 的一个排列」，手机上刚加了一条、
    电脑上那份列表还没刷新时再拖一下就会被整单拒绝；相对挪动只要求这两条都还在。"""
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(items):
        keys = [k for k in ("before", "after") if k in payload]
        if len(keys) != 1 or not isinstance(payload[keys[0]], str):
            raise ValueError("需要 before 或 after 其中之一（另一条待办的 id）")
        anchor = payload[keys[0]]
        if anchor == tid:
            raise ValueError("不能以自己为参照")
        item = items.pop(_find_todo(items, tid))
        try:
            pos = _find_todo(items, anchor)
        except LookupError:
            raise LookupError("参照的那条待办已不存在，请刷新")
        items.insert(pos if keys[0] == "before" else pos + 1, item)
    return _todos_call(change)


# =========================
# 首页组件数据（倒数日 / 便签）
# =========================
#
# 首页组件里，日历、到期提醒、签到状态、余额概览、时间进度都是拿现成数据现算的；「倒数日」「便签」有自己的内容，
# 「天气」的城市和「世界时钟」的城市列表是设置，都存在 data/deck.json。不进 config.json 的理由和待办一样（高频小改动不该去冲那份装着凭据的文件的 .bak），
# 读改写全程持锁、自己留一份 .bak，「导出 JSON」带 deck 键、导入时有这个键才覆盖。
# 同样比收藏更私人：设了管理密码时读写都要解锁，开放的 /api/configs 也不会下发。
#
# 界面偏好（主题、壁纸、首页摆哪些组件……）页面读的是浏览器 Cookie；登录后另存一份在这里的 prefs，
# 在哪个浏览器改，别的浏览器下次打开 / 回到页面时都会照着改（见页面里的「偏好同步」）。
MAX_DECK_DAYS = 50
DECK_DAY_NAME_MAX = 40
DECK_MEMO_MAX = 2000
# none：只这一次；year：每年公历同月同日；lunar：每年农历同月同日（换算在浏览器里做，这里只存一个公历基准日）。
DECK_DAY_REPEATS = ("none", "year", "lunar")
# 天气：城市名 / 所在地区（省、国家）；世界时钟：最多 6 座城市，时区只收 IANA 名（Asia/Tokyo 这种形状），
# 真认不认由浏览器的 Intl 判断——认不出的那一行页面上不显示，不会报错。
DECK_WEATHER_NAME_MAX = 40
DECK_WEATHER_REGION_MAX = 60
DECK_CLOCKS_MAX = 6
DECK_CLOCK_NAME_MAX = 16
# 戒烟星球的数据规则（没抽的日子、上一根、烟瘾、愿望、开始日）在 hub_smoke.py，这里只管鉴权、读写和路由。
_CLOCK_TZ_RE = re.compile(r"^(?:UTC|[A-Z][A-Za-z_]+(?:/[A-Za-z0-9_+\-]+){1,2})$")
_DECK_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
# 跟着登录同步的偏好：名字白名单与页面里的 SYNC_PREFS 一致；值只收 Cookie 本来就允许的字符（不会拼坏 Cookie）。
SYNC_PREF_NAMES = ("bh_theme", "bh_open", "bh_engine", "bh_wallpaper", "bh_wp_dim", "bh_home_nav", "bh_home_view",
                   "bh_scifi", "bh_home_freq", "bh_home_fold", "bh_home_deck", "bh_home_deck_fold", "bh_ck_view", "bh_link_view",
                   "bh_bm_view")
_PREF_VALUE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,1400}$")
_deck_lock = threading.Lock()


def _deck_path():
    # 每次现取 DATA_DIR：测试会把它重定向到逐用例的临时目录。
    return Path(DATA_DIR) / "deck.json"


def _valid_deck_date(value):
    """'YYYY-MM-DD' 且真有这一天（1900–2200 年）才算数；否则回空串。"""
    m = _DECK_DATE_RE.match(str(value or "").strip())
    if not m:
        return ""
    year, month, day = (int(x) for x in m.groups())
    if not 1900 <= year <= 2200:
        return ""
    try:
        datetime.date(year, month, day)
    except ValueError:
        return ""
    return m.group(0)


def _clean_deck_day(payload):
    """写接口的严格校验：抛 ValueError。"""
    name = payload.get("name")
    if not isinstance(name, str):
        raise ValueError("名称需为文字")
    name = _clean_text(name, DECK_DAY_NAME_MAX, "名称", required=True)
    date = _valid_deck_date(payload.get("date")) if isinstance(payload.get("date"), str) else ""
    if not date:
        raise ValueError("日期无效（格式 YYYY-MM-DD，1900–2200 年）")
    repeat = payload.get("repeat", "none")
    if repeat not in DECK_DAY_REPEATS:
        raise ValueError("重复方式无效")
    return {"name": name, "date": date, "repeat": repeat}


def _memo_text(value):
    """便签保留换行；其余控制字符去掉，行尾统一成 \\n。"""
    text = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)


def _coerce_deck(raw):
    """读取 / 导入路径的宽松规整：不抛错，丢掉不成形的项，修好重复或非法的 id。"""
    raw = raw if isinstance(raw, dict) else {}
    days, taken = [], set()
    for item in raw.get("days") if isinstance(raw.get("days"), list) else []:
        if not isinstance(item, dict):
            continue
        name = _squash_text(item.get("name"), DECK_DAY_NAME_MAX)
        date = _valid_deck_date(item.get("date"))
        if not name or not date:
            continue
        did = str(item.get("id") or "").strip()
        if not _LINK_ID_RE.match(did) or did in taken:
            did = _gen_link_id(taken)
        taken.add(did)
        repeat = item.get("repeat")
        days.append({"id": did, "name": name, "date": date,
                     "repeat": repeat if repeat in DECK_DAY_REPEATS else "none",
                     "created_at": _todo_stamp(item.get("created_at"))})
        if len(days) >= MAX_DECK_DAYS:
            break
    memo = raw.get("memo") if isinstance(raw.get("memo"), dict) else {}
    return {"days": days,
            "memo": {"text": _memo_text(memo.get("text"))[:DECK_MEMO_MAX],
                     "updated_at": _todo_stamp(memo.get("updated_at"))},
            "weather": _coerce_weather_place(raw.get("weather")),
            "clocks": _coerce_clocks(raw.get("clocks")),
            "smoke": hub_smoke.coerce(raw.get("smoke")),
            "prefs": _coerce_prefs(raw.get("prefs"))}


SMOKE_API_TOKEN = os.environ.get("HUB_SMOKE_TOKEN", "").strip()
if SMOKE_API_TOKEN and len(SMOKE_API_TOKEN) < CHAT_SECRET_MIN_LEN:
    sys.stderr.write("[gyqd-web] 警告：HUB_SMOKE_TOKEN 少于 {0} 个字符，已忽略，戒烟外部接口未启用\n"
                     .format(CHAT_SECRET_MIN_LEN))


def smoke_api_enabled():
    return len(SMOKE_API_TOKEN) >= CHAT_SECRET_MIN_LEN


def _smoke_bearer_ok():
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    return (
        smoke_api_enabled()
        and scheme.lower() == "bearer"
        and hmac.compare_digest(token.strip().encode("utf-8"), SMOKE_API_TOKEN.encode("utf-8"))
    )


def _coerce_prefs(raw):
    """同步偏好：{Cookie 名: 值}，不认识的名字、不成形的值直接丢掉。"""
    raw = raw if isinstance(raw, dict) else {}
    return {name: raw[name] for name in SYNC_PREF_NAMES
            if isinstance(raw.get(name), str) and _PREF_VALUE_RE.match(raw[name])}


def _coerce_weather_place(raw):
    """天气组件的城市：{name, region, lat, lon}；没设过 / 不成形回 None。"""
    try:
        return _clean_weather_place(raw)
    except ValueError:
        return None


def _clean_weather_place(raw):
    """写接口的严格校验：抛 ValueError。经纬度只留三位小数（约百米），不需要更准，也不多存用户的位置。"""
    if not isinstance(raw, dict):
        raise ValueError("城市信息无效")
    name = _squash_text(raw.get("name"), DECK_WEATHER_NAME_MAX)
    region = _squash_text(raw.get("region"), DECK_WEATHER_REGION_MAX)
    try:
        lat, lon = float(raw.get("lat")), float(raw.get("lon"))
    except (TypeError, ValueError):
        raise ValueError("经纬度无效")
    if not name:
        raise ValueError("城市名称不能为空")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or lat != lat or lon != lon:
        raise ValueError("经纬度超出范围")
    return {"name": name, "region": region, "lat": round(lat, 3), "lon": round(lon, 3)}


def _coerce_clocks(raw):
    """世界时钟：[{name, tz}]，最多 DECK_CLOCKS_MAX 个。None = 没设过（页面用默认的几座城市），[] = 一个都不要。"""
    if not isinstance(raw, list):
        return None
    out = []
    for item in raw:
        try:
            out.append(_clean_clock(item))
        except ValueError:
            continue
        if len(out) >= DECK_CLOCKS_MAX:
            break
    return out


def _clean_clock(item):
    if not isinstance(item, dict):
        raise ValueError("时钟格式无效")
    name = _squash_text(item.get("name"), DECK_CLOCK_NAME_MAX)
    tz = str(item.get("tz") or "").strip()
    if not name:
        raise ValueError("城市名称不能为空")
    if not _CLOCK_TZ_RE.match(tz):
        raise ValueError("时区无效：{0}".format(tz[:40]))
    return {"name": name, "tz": tz}


def read_deck():
    path = _deck_path()
    if not path.is_file():
        return _coerce_deck({})
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise RuntimeError("读取首页组件数据失败：{0}".format(exc))
    return _coerce_deck(raw)


def _write_deck_locked(deck):
    """调用方须已持有 _deck_lock。"""
    path = _deck_path()
    text = json.dumps(deck, ensure_ascii=False, indent=2)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _backup_before_write(path)
        _write_text_atomic(path, text)
    except OSError as exc:
        raise RuntimeError("首页组件数据写入失败（请检查数据目录是否可写）：{0}".format(exc))


def mutate_deck(change):
    """锁内「读 → 改 → 写」。change(deck) 就地修改，可抛 ValueError / LookupError；返回写入后的整份数据。"""
    with _deck_lock:
        deck = read_deck()
        change(deck)
        _write_deck_locked(deck)
        return deck


def _deck_call(change):
    """组件数据写接口的公共骨架：鉴权 → 锁内修改 → 统一的错误映射。每个写接口都回带整份数据。"""
    guard = _guard_admin()
    if guard:
        return guard
    try:
        deck = mutate_deck(change)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "deck": deck})


def _find_deck_day(days, did):
    for pos, item in enumerate(days):
        if item["id"] == did:
            return pos
    raise LookupError("这个倒数日已不存在，请刷新")


@app.get("/api/deck")
def api_deck():
    guard = _guard_admin()
    if guard:
        return guard
    try:
        return jsonify({"ok": True, "deck": read_deck()})
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/api/deck/days")
def api_deck_day_create():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(deck):
        fields = _clean_deck_day(payload)
        if len(deck["days"]) >= MAX_DECK_DAYS:
            raise ValueError("倒数日最多 {0} 个，先删掉一些过去的吧".format(MAX_DECK_DAYS))
        deck["days"].append(dict(fields, id=_gen_link_id({d["id"] for d in deck["days"]}), created_at=_now_str()))
    return _deck_call(change)


@app.put("/api/deck/days/<did>")
def api_deck_day_update(did):
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(deck):
        fields = _clean_deck_day(payload)
        deck["days"][_find_deck_day(deck["days"], did)].update(fields)
    return _deck_call(change)


@app.delete("/api/deck/days/<did>")
def api_deck_day_delete(did):
    return _deck_call(lambda deck: deck["days"].pop(_find_deck_day(deck["days"], did)))


@app.put("/api/deck/memo")
def api_deck_memo():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(deck):
        if not isinstance(payload.get("text"), str):
            raise ValueError("便签内容需为文字")
        text = _memo_text(payload["text"])
        if len(text) > DECK_MEMO_MAX:
            raise ValueError("便签过长（最多 {0} 字）".format(DECK_MEMO_MAX))
        deck["memo"] = {"text": text, "updated_at": _now_str()}
    return _deck_call(change)


def _smoke_date(value):
    """写接口收的日期：不成形、或还没到的都不收（给时区留 14 小时余量）。"""
    date = hub_smoke.valid_date(value) if isinstance(value, str) else ""
    if not date:
        raise ValueError("日期无效（格式 YYYY-MM-DD）")
    if date > hub_smoke.latest_date():
        raise ValueError("还没到这一天，不能提前打卡")
    return date


def _smoke_at(value):
    at = hub_smoke.valid_at(value) if isinstance(value, str) else ""
    if not at:
        raise ValueError("时间无效（格式 YYYY-MM-DDTHH:MM:SS）")
    _smoke_date(at[:10])
    return at


def _smoke_now(payload):
    """打卡的人现在几点：浏览器会带上本地时间，没带就按北京时间。"""
    return hub_smoke.now_bjt() if payload.get("at") in (None, "") else _smoke_at(payload.get("at"))


def _smoke_call(change):
    """戒烟写接口：change(smoke, payload) 返回改好的那一份。给的都是结果不是「切换」，重发一次不会翻回去或多记。"""
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    return _deck_call(lambda deck: deck.update(smoke=change(deck["smoke"], payload)))


@app.put("/api/deck/smoke")
def api_deck_smoke():
    """{"date": "YYYY-MM-DD", "done": true / false}：记下或撤回某一天没抽烟。"""
    def change(smoke, payload):
        date = _smoke_date(payload.get("date"))
        if not isinstance(payload.get("done"), bool):
            raise ValueError("done 需为 true 或 false")
        return hub_smoke.set_day(smoke, date, payload["done"])
    return _smoke_call(change)


@app.put("/api/deck/smoke/last")
def api_deck_smoke_last():
    """{"last": "YYYY-MM-DDTHH:MM:SS" | null, "at": 现在几点}：上一根烟是什么时候；null = 不计时了。"""
    def change(smoke, payload):
        last, now = payload.get("last"), _smoke_now(payload)
        if last is not None:
            last = _smoke_at(last)
            if last > now:
                raise ValueError("上一根不会在以后")
        return hub_smoke.set_last(smoke, last, now)
    return _smoke_call(change)


@app.put("/api/deck/smoke/task")
def api_deck_smoke_task():
    """{"date": "YYYY-MM-DD", "key": 哪件事, "done": true / false}：当天三件小事里的一件。"""
    return _smoke_call(lambda smoke, payload: hub_smoke.set_task(smoke, _smoke_date(payload.get("date")), payload.get("key"), payload.get("done")))


@app.put("/api/deck/smoke/open")
def api_deck_smoke_open():
    """{"n": 第几个盒子}：升一级有一个，按顺序拆；重发不会多拆。"""
    # 浏览器可能比服务器早进入新的一小时，这里按最早的时区算，宁可宽一点
    return _smoke_call(lambda smoke, payload: hub_smoke.open_box(smoke, payload.get("n"), hub_smoke.latest_now()))


@app.put("/api/deck/smoke/wear")
def api_deck_smoke_wear():
    """{"slot": 哪个位置, "key": 哪件装扮 | null}：给星球换样子，只能穿拆出来的。"""
    return _smoke_call(lambda smoke, payload: hub_smoke.set_wear(smoke, payload.get("slot"), payload.get("key")))


@app.put("/api/deck/smoke/craving")
def api_deck_smoke_craving():
    """{"at": "YYYY-MM-DDTHH:MM:SS", "ok": true / false / null, "hit": 敲下几块（可不给）}：一次想抽烟，扛过去了没有；null = 去掉这一次。"""
    return _smoke_call(lambda smoke, payload: hub_smoke.set_craving(smoke, _smoke_at(payload.get("at")), payload.get("ok"), payload.get("hit")))


@app.put("/api/deck/smoke/claim")
def api_deck_smoke_claim():
    """{"name": 目标名, "date": "YYYY-MM-DD"}：钱攒够了，把它从「正在攒」挪到「已经买到」。"""
    return _smoke_call(lambda smoke, payload: hub_smoke.claim_goal(smoke, payload.get("name"), _smoke_date(payload.get("date"))))


@app.put("/api/deck/smoke/config")
def api_deck_smoke_config():
    """平时每天几根、烟价、每包几根、想买的东西、哪天开始；只改带来的那几项。"""
    def change(smoke, payload):
        if not any(k in payload for k in hub_smoke.CONFIG_KEYS):
            raise ValueError("请提供 cigs_per_day、pack_price、cigs_per_pack、goal 或 start")
        return hub_smoke.apply_config(smoke, payload)
    return _smoke_call(change)


@app.get("/api/smoke/status")
def api_smoke_status():
    """外部联动只读查询戒烟进度（Bearer HUB_SMOKE_TOKEN）。"""
    if not smoke_api_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    if not _smoke_bearer_ok():
        return jsonify({"ok": False, "error": "密钥不对"}), 403
    try:
        smoke = read_deck()["smoke"]
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    today = request.args.get("today", "").strip()
    if today and not _valid_deck_date(today):
        return jsonify({"ok": False, "error": "today 日期无效"}), 400
    return jsonify({"ok": True, "smoke": smoke, "stats": hub_smoke.compute_stats(smoke, today or None)})


@app.put("/api/smoke/checkin")
def api_smoke_checkin():
    """外部联动（Bearer HUB_SMOKE_TOKEN，幂等，只改 smoke）：打卡 / 撤回、记一次烟瘾、报上一根、勾小事、改设置。

    date 不给就是北京时间今天。craving 带 at 时按 at 去重，不带就是此刻。"""
    if not smoke_api_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    if not _smoke_bearer_ok():
        return jsonify({"ok": False, "error": "密钥不对"}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求体需为 JSON 对象"}), 400

    def change(deck):
        smoke = deck["smoke"]
        touched = False
        if "done" in payload:
            raw = payload.get("date")
            date = hub_smoke.today_bjt() if raw in (None, "") else _smoke_date(raw)
            touched = True
            if not isinstance(payload["done"], bool):
                raise ValueError("done 需为 true 或 false")
            smoke = hub_smoke.set_day(smoke, date, payload["done"])
        if "craving" in payload:
            touched = True
            smoke = hub_smoke.set_craving(smoke, _smoke_now(payload), payload["craving"])
        if "last" in payload:
            touched = True
            last, now = payload["last"], hub_smoke.now_bjt()
            last = now if last == "now" else None if last is None else _smoke_at(last)
            if last and last > now:
                raise ValueError("上一根不会在以后")
            smoke = hub_smoke.set_last(smoke, last, now)
        if "task" in payload:
            touched = True
            smoke = hub_smoke.set_task(smoke, hub_smoke.today_bjt(), payload["task"], True)
        if any(k in payload for k in hub_smoke.CONFIG_KEYS):
            touched = True
            smoke = hub_smoke.apply_config(smoke, payload)
        if not touched:
            raise ValueError("请提供 done、craving、last、task 或配置字段")
        deck["smoke"] = smoke

    try:
        smoke = mutate_deck(change)["smoke"]
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "smoke": smoke, "stats": hub_smoke.compute_stats(smoke)})


@app.put("/api/deck/prefs")
def api_deck_prefs():
    """合并写入：只改带来的那几项，没带的保持不变（各浏览器各自上传自己刚改的那一项）。"""
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(deck):
        incoming = payload.get("prefs")
        if not isinstance(incoming, dict) or not incoming:
            raise ValueError("偏好格式无效")
        for name, value in incoming.items():
            if name not in SYNC_PREF_NAMES:
                raise ValueError("不认识的偏好：{0}".format(str(name)[:40]))
            if not isinstance(value, str) or not _PREF_VALUE_RE.match(value):
                raise ValueError("偏好取值无效：{0}".format(name))
        deck["prefs"].update(incoming)
    return _deck_call(change)


@app.put("/api/deck/clocks")
def api_deck_clocks():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(deck):
        items = payload.get("clocks")
        if not isinstance(items, list):
            raise ValueError("clocks 需为列表")
        if len(items) > DECK_CLOCKS_MAX:
            raise ValueError("世界时钟最多 {0} 个".format(DECK_CLOCKS_MAX))
        clocks = [_clean_clock(item) for item in items]
        if len({c["tz"] for c in clocks}) != len(clocks):
            raise ValueError("同一个时区只放一次")
        deck["clocks"] = clocks
    return _deck_call(change)


@app.put("/api/deck/weather")
def api_deck_weather_place():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}

    def change(deck):
        deck["weather"] = _clean_weather_place(payload)
    return _deck_call(change)


@app.delete("/api/deck/weather")
def api_deck_weather_clear():
    return _deck_call(lambda deck: deck.update(weather=None))


# ----- 天气：由服务端去 Open-Meteo 取 -----
# 页面 CSP 的 connect-src 只有本站，浏览器不直接连外部服务；也不想让每个打开首页的标签页各问一遍。
# 只连两个固定地址（预报、城市搜索），参数是这里拼的经纬度 / 关键字，不接受任意网址——不是通用代理。
# Open-Meteo 免费、不要密钥（非商业用途），数据按 CC BY 4.0 署名：组件底部写着「Open-Meteo」并链到官网。
# 同一个地点 20 分钟内只问一次；取不到时 6 小时内的旧数据照给（标上 stale），总比一片空白强。
WEATHER_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_HOSTS = ("api.open-meteo.com", "geocoding-api.open-meteo.com")
WEATHER_TIMEOUT = 8
WEATHER_MAX_BYTES = 256 * 1024
WEATHER_TTL = 20 * 60
WEATHER_STALE_MAX = 6 * 3600
WEATHER_FORCE_MIN = 60
WEATHER_PLACE_QUERY_MAX = 40
_weather_lock = threading.Lock()
_weather_cache = {}          # (lat, lon) -> (取到的时间, 规整后的预报)
_weather_place_cache = {}    # 关键字 -> (时间, [城市])


class WeatherError(Exception):
    pass


class _WeatherRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (urlparse(newurl).hostname or "") not in WEATHER_HOSTS:
            raise urllib.error.HTTPError(newurl, code, "redirect outside whitelist", headers, fp)
        return urllib.request.HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)


def _weather_get(base, params):
    """GET 白名单里的一个接口，返回解析好的 JSON；失败抛 WeatherError。直连不通且系统设置里配了 http 代理时再走代理试一次。"""
    url = base + "?" + urlencode(params)
    if urlparse(url).scheme != "https" or (urlparse(url).hostname or "") not in WEATHER_HOSTS:
        raise WeatherError("只连 Open-Meteo")
    try:
        proxy = str(read_store().get("proxy_url") or "").strip()
    except RuntimeError:
        proxy = ""
    routes = [None] + ([proxy] if proxy and not proxy.lower().startswith("socks") else [])
    headers = {"User-Agent": FAVICON_UA, "Accept": "application/json"}
    reason = ""
    for route in routes:
        handlers = [_WeatherRedirectHandler()]
        if route:
            handlers.append(urllib.request.ProxyHandler({"http": route, "https": route}))
        try:
            with urllib.request.build_opener(*handlers).open(urllib.request.Request(url, headers=headers),
                                                              timeout=WEATHER_TIMEOUT) as resp:
                data = resp.read(WEATHER_MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise WeatherError("Open-Meteo 返回 HTTP {0}".format(exc.code))
        except Exception as exc:  # noqa: BLE001 - DNS / 超时 / TLS：换条路再试
            reason = exc.__class__.__name__
            continue
        if len(data) > WEATHER_MAX_BYTES:
            raise WeatherError("Open-Meteo 返回的内容大得不正常")
        try:
            return json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise WeatherError("Open-Meteo 返回了看不懂的内容")
    raise WeatherError("连不上 Open-Meteo（{0}）".format(reason or "网络错误"))


def _num_or_none(value, digits=1):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return round(float(value), digits)


def _hhmm(value):
    m = re.search(r"T(\d{2}:\d{2})", str(value or ""))
    return m.group(1) if m else ""


def _normalize_forecast(raw):
    """只留组件要画的几样，形状固定、类型干净；上游多给少给都不影响页面。"""
    if not isinstance(raw, dict):
        raise WeatherError("Open-Meteo 返回了看不懂的内容")
    cur = raw.get("current") if isinstance(raw.get("current"), dict) else {}
    temp = _num_or_none(cur.get("temperature_2m"))
    code = cur.get("weather_code")
    if temp is None or not isinstance(code, int) or isinstance(code, bool):
        raise WeatherError("Open-Meteo 没给出当前天气")
    now = {"temp": temp, "feels": _num_or_none(cur.get("apparent_temperature")),
           "humidity": _num_or_none(cur.get("relative_humidity_2m"), 0), "wind": _num_or_none(cur.get("wind_speed_10m")),
           "code": code, "is_day": cur.get("is_day") == 1, "time": str(cur.get("time") or "")[:16]}
    daily = raw.get("daily") if isinstance(raw.get("daily"), dict) else {}

    def col(src, key):
        v = src.get(key)
        return v if isinstance(v, list) else []

    days = []
    dates = col(daily, "time")
    for i, date in enumerate(dates[:7]):
        if not isinstance(date, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            continue
        pick = lambda key, digits=1: _num_or_none(col(daily, key)[i], digits) if i < len(col(daily, key)) else None  # noqa: E731
        dcode = col(daily, "weather_code")[i] if i < len(col(daily, "weather_code")) else None
        days.append({"date": date, "code": dcode if isinstance(dcode, int) and not isinstance(dcode, bool) else None,
                     "max": pick("temperature_2m_max"), "min": pick("temperature_2m_min"),
                     "pop": pick("precipitation_probability_max", 0)})
    # 接下来 12 小时里最可能下雨的那个钟点（概率 ≥ 30% 才算），给一句「几点前后可能下雨」。
    hourly = raw.get("hourly") if isinstance(raw.get("hourly"), dict) else {}
    rain, times, pops = None, col(hourly, "time"), col(hourly, "precipitation_probability")
    for t, pop in list(zip(times, pops))[:12]:
        pop = _num_or_none(pop, 0)
        if pop is not None and pop >= 30 and (rain is None or pop > rain["pop"]):
            rain = {"pop": pop, "at": _hhmm(t)}
    sunrise, sunset = col(daily, "sunrise"), col(daily, "sunset")
    return {"now": now, "days": days, "rain": rain,
            "sun": {"rise": _hhmm(sunrise[0]) if sunrise else "", "set": _hhmm(sunset[0]) if sunset else ""},
            "tz": str(raw.get("timezone") or "")[:64]}


def fetch_weather(place, force=False):
    """返回 (预报, 取到的时间戳, 是否旧数据)。"""
    key = (place["lat"], place["lon"])
    now = time.time()
    with _weather_lock:
        hit = _weather_cache.get(key)
        # 「重试」会带 force：一分钟内刚取过的照样复用，连点也不会去敲 Open-Meteo。
        if hit and now - hit[0] < (WEATHER_FORCE_MIN if force else WEATHER_TTL):
            return hit[1], hit[0], False
        try:
            raw = _weather_get(WEATHER_FORECAST_URL, (
                ("latitude", place["lat"]), ("longitude", place["lon"]),
                ("current", "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"),
                ("hourly", "precipitation_probability"), ("forecast_hours", "12"),
                ("daily", "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"),
                ("forecast_days", "5"), ("timezone", "auto")))
            data = _normalize_forecast(raw)
        except WeatherError:
            if hit and now - hit[0] < WEATHER_STALE_MAX:
                return hit[1], hit[0], True
            raise
        if len(_weather_cache) > 32:
            _weather_cache.clear()
        _weather_cache[key] = (now, data)
        return data, now, False


@app.get("/api/deck/weather")
def api_deck_weather():
    guard = _guard_admin()
    if guard:
        return guard
    try:
        place = read_deck().get("weather")
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    if not place:
        return jsonify({"ok": True, "place": None, "weather": None})
    try:
        data, fetched, stale = fetch_weather(place, force=request.args.get("force") == "1")
    except WeatherError as exc:
        return jsonify({"ok": False, "place": place, "error": str(exc)}), 502
    # age = 这份数据取回来多少秒了：页面按自己的钟换算「几分钟前」，不受服务器和浏览器时区不同的影响。
    return jsonify({"ok": True, "place": place, "weather": data, "stale": stale, "age": int(max(0, time.time() - fetched))})


@app.get("/api/deck/weather/places")
def api_deck_weather_places():
    guard = _guard_admin()
    if guard:
        return guard
    q = _squash_text(request.args.get("q"), WEATHER_PLACE_QUERY_MAX)
    if not q:
        return jsonify({"ok": False, "error": "先输入城市名"}), 400
    now = time.time()
    hit = _weather_place_cache.get(q)
    if hit and now - hit[0] < 3600:
        return jsonify({"ok": True, "places": hit[1]})
    try:
        raw = _weather_get(WEATHER_GEOCODE_URL, (("name", q), ("count", "8"), ("language", "zh"), ("format", "json")))
    except WeatherError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502
    places = []
    for item in raw.get("results") if isinstance(raw, dict) and isinstance(raw.get("results"), list) else []:
        if not isinstance(item, dict):
            continue
        region = "，".join(x for x in (_squash_text(item.get("admin1"), 30), _squash_text(item.get("country"), 30)) if x)
        place = _coerce_weather_place({"name": item.get("name"), "region": region,
                                       "lat": item.get("latitude"), "lon": item.get("longitude")})
        if place and place not in places:
            places.append(place)
    if len(_weather_place_cache) > 64:
        _weather_place_cache.clear()
    _weather_place_cache[q] = (now, places)
    return jsonify({"ok": True, "places": places})


# =========================
# 首页组件：官方订阅额度（复用 HaloWebUI 免登录通道，按需手动刷新）
# =========================
#
# 与 HaloWebUI 左侧「官方额度」弹窗和 Hermes /ed 同源：不新增密钥、不直连 Hermes 网关，
# 也不在加载首页时自动轮询——只在管理员手动点击刷新时，由 Hub 后端向已配好的 HaloWebUI
# 换取短期管理员会话令牌（仅存进程内存，不落盘、不下发前端），再调用 GET /api/v1/hermes/quotas。
QUOTAS_SESSION_TIMEOUT = 8
QUOTAS_FETCH_TIMEOUT = 35
QUOTAS_TOKEN_MARGIN = 60
QUOTAS_RESPONSE_MAX = 256 * 1024
_QUOTAS_RUNNER_RE = re.compile(r"^[a-z0-9._-]{1,40}$")
_quotas_token_lock = threading.Lock()
_quotas_token_cache = {"token": "", "expires_at": 0.0, "url": ""}

_QUOTAS_BLOCKER_HINTS = {
    "chat_off": "尚未配置 HUB_CHAT_URL，无法连接 HaloWebUI 获取官方额度。",
    "secret_unset": "未配置 HUB_TRUSTED_EMBED_ADMIN_SECRET，无法通过 HaloWebUI 获取官方额度。",
    "no_password": "本站未设置管理密码，为保证安全不会代为访问 HaloWebUI 官方额度。",
    "password_public": "当前管理密码曾出现在公开仓库历史中，请先更换 GYQD_ADMIN_PASSWORD 后再使用。",
    "password_short": "本站管理密码少于 {0} 位，为保证安全不会代为访问 HaloWebUI 官方额度。".format(MIN_ADMIN_PASSWORD_LEN),
}


class QuotasError(RuntimeError):
    def __init__(self, message, status=502, reason=""):
        super().__init__(message)
        self.status = status
        self.reason = reason


def _clear_quotas_token_cache(expected_token=None):
    with _quotas_token_lock:
        if expected_token is None or _quotas_token_cache["token"] == expected_token:
            _quotas_token_cache.update(token="", expires_at=0.0, url="")


def _quotas_http_request(url, method="GET", headers=None, body=None, timeout=10):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.build_opener().open(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read(QUOTAS_RESPONSE_MAX)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(QUOTAS_RESPONSE_MAX)
    except (TimeoutError, urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            raise QuotasError("请求 HaloWebUI 超时，请稍后重试", status=504, reason="timeout") from None
        raise QuotasError("连不上 HaloWebUI，请稍后重试", status=502, reason="unreachable") from None
    try:
        payload = json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        payload = None
    return status, payload


def _extract_peer_detail(payload):
    if not isinstance(payload, dict):
        return ""
    detail = payload.get("detail")
    if isinstance(detail, str):
        return _squash_text(detail, 160)
    if isinstance(detail, dict):
        for key in ("message", "error", "reason"):
            val = detail.get(key)
            if isinstance(val, str) and val.strip():
                return _squash_text(val, 160)
    err = payload.get("error")
    if isinstance(err, str):
        return _squash_text(err, 160)
    return ""


def _acquire_quotas_token(issuer, force_new=False):
    now = time.time()
    if not force_new:
        with _quotas_token_lock:
            if (
                _quotas_token_cache["token"]
                and _quotas_token_cache["url"] == CHAT_URL
                and _quotas_token_cache["expires_at"] - now > QUOTAS_TOKEN_MARGIN
            ):
                return _quotas_token_cache["token"]

    ticket = issue_chat_ticket(CHAT_PURPOSE_ENTER, issuer, CHAT_URL)
    body = json.dumps({"ticket": ticket}).encode("utf-8")
    status, payload = _quotas_http_request(
        CHAT_URL + "/api/v1/hub/session",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": CHAT_URL,
        },
        body=body,
        timeout=QUOTAS_SESSION_TIMEOUT,
    )
    if status == 200 and isinstance(payload, dict):
        token = payload.get("token")
        if isinstance(token, str) and token.strip():
            raw_exp = payload.get("expires_at")
            if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and math.isfinite(raw_exp) and raw_exp > now:
                expires_at = float(raw_exp)
            else:
                expires_at = now + 600.0
            token = token.strip()
            with _quotas_token_lock:
                _quotas_token_cache.update(token=token, expires_at=expires_at, url=CHAT_URL)
            return token
        raise QuotasError("HaloWebUI 会话响应缺少令牌", status=502, reason="bad_session")
    if status == 404:
        raise QuotasError("HaloWebUI 未启用 Hub 免登录通道（检查 HUB_URL 与密钥）", status=502, reason="peer_not_configured")
    if status == 401:
        detail = payload.get("detail") if isinstance(payload, dict) and isinstance(payload.get("detail"), dict) else {}
        reason = re.sub(r"[^a-z_]", "", str(detail.get("reason") or "").lower())[:32] or "rejected"
        if reason == "signature":
            reason = "secret_mismatch"
        msg = _CHAT_SSO_HINTS.get(reason) or "HaloWebUI 拒绝了 Hub 免登录票据（{0}）".format(reason)
        raise QuotasError(msg, status=502, reason=reason)
    if status == 403:
        raise QuotasError("HaloWebUI 未找到可用于额度查询的管理员账号", status=502, reason="no_session_user")
    if status == 429:
        raise QuotasError("请求过于频繁，请稍后再试", status=429, reason="throttled")
    raise QuotasError("向 HaloWebUI 建立会话失败（HTTP {0}）".format(status), status=502, reason="session_http")


def _clean_official_quotas(payload):
    if not isinstance(payload, dict):
        raise QuotasError("HaloWebUI 额度响应格式异常", status=502, reason="bad_payload")
    raw_quotas = payload.get("quotas")
    if not isinstance(raw_quotas, list):
        raise QuotasError("HaloWebUI 额度响应缺少列表", status=502, reason="bad_payload")

    now = time.time()
    raw_fetched = payload.get("fetched_at")
    if isinstance(raw_fetched, (int, float)) and not isinstance(raw_fetched, bool) and math.isfinite(raw_fetched) and raw_fetched > 0:
        fetched_at = float(raw_fetched)
    else:
        fetched_at = now

    raw_ttl = payload.get("cache_ttl_seconds")
    if isinstance(raw_ttl, int) and not isinstance(raw_ttl, bool) and 0 <= raw_ttl <= 3600:
        cache_ttl = raw_ttl
    else:
        cache_ttl = 60

    cleaned = []
    for item in raw_quotas[:8]:
        if not isinstance(item, dict):
            continue
        runner = str(item.get("runner") or "").strip().lower()
        if not _QUOTAS_RUNNER_RE.match(runner):
            continue
        label = _squash_text(item.get("label"), 60) or runner
        raw_checked = item.get("checked_at")
        if isinstance(raw_checked, (int, float)) and not isinstance(raw_checked, bool) and math.isfinite(raw_checked) and raw_checked > 0:
            checked_at = float(raw_checked)
        else:
            checked_at = fetched_at

        windows = []
        raw_windows = item.get("windows")
        if isinstance(raw_windows, list):
            for win in raw_windows[:12]:
                if not isinstance(win, dict):
                    continue
                wkey = _squash_text(win.get("key"), 64)
                wlabel = _squash_text(win.get("label"), 64) or wkey
                util = win.get("utilization")
                if not wkey or isinstance(util, bool) or not isinstance(util, (int, float)) or not math.isfinite(util):
                    continue
                clamped = max(0.0, min(100.0, float(util)))
                resets_raw = win.get("resets_at")
                resets_at = _squash_text(resets_raw, 64) if isinstance(resets_raw, str) and resets_raw.strip() else None
                windows.append({
                    "key": wkey,
                    "label": wlabel,
                    "utilization": clamped,  # Keep sub-percent headroom until display.
                    "resets_at": resets_at,
                })

        entry = {
            "runner": runner,
            "label": label,
            "available": item.get("available") is True and bool(windows),
            "checked_at": checked_at,
            "windows": windows,
        }
        plan = _squash_text(item.get("plan"), 40)
        if plan:
            entry["plan"] = plan
        notice = _squash_text(item.get("notice"), 200)
        if notice:
            entry["notice"] = notice
        banked = item.get("banked_resets")
        if isinstance(banked, int) and not isinstance(banked, bool) and banked > 0:
            entry["banked_resets"] = min(banked, 999)
        cleaned.append(entry)

    return {
        "quotas": cleaned,
        "fetched_at": fetched_at,
        "cache_ttl_seconds": cache_ttl,
    }


def _halo_issuer():
    """替管理员访问 HaloWebUI 之前：通道没配好就说为什么。返回本站对外地址（票据的签发方）。"""
    blocker = chat_sso_blocker()
    if blocker:
        raise QuotasError(_QUOTAS_BLOCKER_HINTS.get(blocker, "未配置 HaloWebUI 官方额度通道"), status=503, reason=blocker)
    issuer = request_public_origin()
    if not issuer:
        raise QuotasError("无法识别本站对外地址，请配置 HUB_PUBLIC_ORIGIN", status=400, reason="origin")
    return issuer


def _halo_api(issuer, path, method="GET", timeout=QUOTAS_FETCH_TIMEOUT):
    """以管理员会话调 HaloWebUI 的一个接口，会话失效时换一张票再试一次。返回 (HTTP 状态, JSON)。"""
    for attempt in range(2):
        token = _acquire_quotas_token(issuer, force_new=(attempt > 0))
        status, payload = _quotas_http_request(
            CHAT_URL + path,
            method=method,
            headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/json",
            },
            timeout=timeout,
        )
        if status in (401, 403):
            _clear_quotas_token_cache(expected_token=token)
        if status != 401:
            break
    return status, payload


def _halo_error(exc):
    resp = jsonify({"ok": False, "reason": exc.reason, "error": str(exc)})
    resp.headers["Cache-Control"] = "no-store"
    return resp, exc.status


def _fetch_official_quotas(issuer, fresh=True):
    status, payload = _halo_api(issuer, "/api/v1/hermes/quotas" + ("?fresh=true" if fresh else ""))
    if status == 200:
        return _clean_official_quotas(payload)
    if status in (401, 403):
        raise QuotasError("HaloWebUI 拒绝了官方额度查询（需要管理员权限）", status=502, reason="unauthorized")
    detail = _extract_peer_detail(payload)
    if status in (404, 501):
        raise QuotasError(detail or "HaloWebUI 或 Hermes 尚未启用官方额度接口", status=502, reason="unsupported")
    raise QuotasError(detail or "读取官方额度失败（HTTP {0}）".format(status), status=502, reason="upstream_error")


# 数字城市：城市、玩法和存档都在 HaloWebUI 的「星港建设」里。首页卡片画的是一份快照：tools/sync_city.py 每 5 分钟送来，
# 在首页收了星币、关上星港窗口之后再当场取一次（/api/city/…）。收多少由 HaloWebUI 算，这里不写玩法。
_CITY_SPOT_RE = re.compile(r"^(?:\d|1\d|20)-(?:\d|1\d|20)$")
_CITY_BLOCK_RE = re.compile(r"^[0-4]-[0-4]$")
_CITY_KIND_RE = re.compile(r"^[a-z]{1,16}(?:\.f)?$")   # 装饰的编号，镜像摆的带 .f；和图片文件名对应
_CITY_WORD_RE = re.compile(r"^[a-z]{1,16}$")
CITY_LOTS = ("tower", "lab", "plaza", "power", "library", "studio", "radar", "port")
CITY_LOOKS = ("deck", "hour", "things", "people")


def _city_snapshot():
    """Fail closed on a missing or damaged snapshot."""
    try:
        data = json.loads((Path(DATA_DIR) / "city.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_city():
    """Never forward arbitrary fields: eight houses, integers only."""
    data = _city_snapshot()
    if data is None:
        return None
    return {key: row for key, row in data.items()
            if key in CITY_LOTS
            and isinstance(row, list) and len(row) in (3, 4, 5)   # 完成、其中修复、最近一次、近 7 天、待处理
            and all(type(v) is int and 0 <= v < 10**10 for v in row)
            and row[1] <= row[0]
            and (len(row) == 3 or row[3] <= row[0])}


def _city_count(value):
    return type(value) is int and 0 <= value < 10**10


def _city_map(spots):
    """{格子: 摆着什么}；认不出的格子和编号丢掉。"""
    return {k: v for k, v in list(spots.items())[:441]
            if _CITY_SPOT_RE.match(k) and isinstance(v, str) and _CITY_KIND_RE.match(v)} if isinstance(spots, dict) else {}


def read_city_yard():
    """玩家摆出来的样子：填出来的地、城里和甲板上的东西、礼包拆到第几项、外观设置、星币、每小时赚多少和上次几点收的；没有就是 None（卡片只画楼）。"""
    yard = (_city_snapshot() or {}).get("yard")
    if not isinstance(yard, dict):
        return None
    land, gift, deck, look = yard.get("land"), yard.get("gift"), yard.get("deck"), yard.get("look")
    out = {
        "land": [b for b in land if isinstance(b, str) and _CITY_BLOCK_RE.match(b)][:25] if isinstance(land, list) else [],
        "map": _city_map(yard.get("map")),
        "gift": {k: v for k, v in gift.items() if k in CITY_LOTS and _city_count(v)} if isinstance(gift, dict) else {},
        "look": {k: look[k] for k in CITY_LOOKS if isinstance(look.get(k), str) and _CITY_WORD_RE.match(look[k])} if isinstance(look, dict) else {},
    }
    if _city_count(yard.get("coin")):
        out["coin"] = yard["coin"]
    till = yard.get("till")
    if isinstance(till, list) and len(till) == 2 and all(map(_city_count, till)):
        out["till"] = till
    # 旧快照没有甲板：卡片照旧只画城区
    if isinstance(deck, dict) and type(deck.get("size")) is int and 8 <= deck["size"] <= 18:
        level = deck.get("level")
        out["deck"] = {
            "size": deck["size"],
            "map": _city_map(deck.get("map")),
            "level": {k: v for k, v in level.items() if _CITY_WORD_RE.match(k) and _city_count(v)} if isinstance(level, dict) else {},
        }
    return out


_city_lock = threading.Lock()
CITY_TIMEOUT = 12


def _keep_city_yard(state):
    """HaloWebUI 刚给的存档换算成预览，写进快照：刷新页面、换一台设备看到的都是新的。"""
    if not (isinstance(state, dict) and all(isinstance(state.get(k), dict) for k in ("n", "doc", "pref")) and isinstance(state.get("own"), list)):
        raise QuotasError("HaloWebUI 回来的存档认不出", status=502, reason="bad_payload")
    yard = hub_city.yard({"games": {"mine": state}})
    with _city_lock:
        data = _city_snapshot()
        if data is not None:   # 一次都没同步过：没有楼，卡片本来就不画
            _write_text_atomic(Path(DATA_DIR) / "city.json", json.dumps({**data, "yard": yard}, sort_keys=True))


def _city_answer(path, method):
    """向 HaloWebUI 要存档（或先收下星币再要），回最新的预览。"""
    guard = _guard_admin()
    if guard:
        return guard
    try:
        status, payload = _halo_api(_halo_issuer(), path, method=method, timeout=CITY_TIMEOUT)
        if status in (404, 405):
            raise QuotasError("HaloWebUI 还没有这个接口，更新后再用", status=502, reason="unsupported")
        if status != 200 or not isinstance(payload, dict):
            raise QuotasError("HaloWebUI 没有答应（HTTP {0}）".format(status), status=502, reason="upstream_error")
        _keep_city_yard(payload.get("state"))
    except QuotasError as exc:
        return _halo_error(exc)
    got = {k: payload[k] for k in ("coins", "gifts") if _city_count(payload.get(k))}
    resp = jsonify({"ok": True, **got, "city": read_city(), "city_yard": read_city_yard()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/city/collect")
def api_city_collect():
    """收下星港攒的星币和竣工礼包。offset：浏览器的时区比 UTC 快几分钟，星港按它记「今天收过几次」。"""
    try:
        offset = max(-840, min(840, int(request.args.get("offset", "0"))))
    except ValueError:
        offset = 0
    return _city_answer("/api/v1/hermes/orbit-collect?offset=%d" % offset, "POST")


@app.post("/api/city/refresh")
def api_city_refresh():
    """在首页的窗口里布置过之后：把星港现在的样子取回来，不等下一次同步。"""
    return _city_answer("/api/v1/hermes/orbit-state", "GET")


@app.get("/api/deck/quotas")
def api_deck_quotas():
    """手动刷新官方订阅额度（officlaude / offiagy / Hermes Codex）。只给已解锁管理员。"""
    guard = _guard_admin()
    if guard:
        return guard
    fresh = request.args.get("fresh", "1").strip().lower() not in ("0", "false", "no")
    try:
        result = _fetch_official_quotas(_halo_issuer(), fresh=fresh)
    except QuotasError as exc:
        return _halo_error(exc)
    resp = jsonify({
        "ok": True,
        "quotas": result["quotas"],
        "fetched_at": result["fetched_at"],
        "cache_ttl_seconds": result["cache_ttl_seconds"],
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


# =========================
# 法定节假日安排：从中国政府网同步
# =========================
#
# 「哪几天放假、哪几个周末调休上班」每年由国务院办公厅发通知公布，算不出来。页面里内置了已知年份
# （templates/index.html 的 HOLIDAY_PLANS），新一年的通知出来后，管理员在日历里点「同步放假安排」由这里去取：
#   1. 用中国政府网「国务院政策文件库」的检索接口（sousuo.www.gov.cn）按标题找
#      「国务院办公厅关于 YYYY 年部分节假日安排的通知」；检索接口不可用时，也可以直接给一篇通知的链接。
#   2. 只抓 https://www.gov.cn/zhengce/… 下的通知正文：固定主机 + 路径白名单，跳转出白名单即失败，限时限量。
#      不接受任意网址——这不是一个通用代理。
#   3. 正文只当纯文本用：按通知固定的「一、元旦：1月1日（周四）至3日（周六）放假调休，共3天。1月4日（周日）上班。」
#      句式抽出日期，再逐条自检——括号里的星期几要对得上、「共 N 天」要对得上、七个节日一个不少也不重复、
#      调休上班只落在周末且不在假期里、元旦 / 劳动节 / 国庆节的假期要包含 1/1、5/1、10/1……
#      任何一条不符就整份拒收：宁可不更新，也不把错的日子写进日历。抓回来的 HTML 从不下发给浏览器。
#   4. 检查（/api/holidays/check）只预览、不落盘；管理员在日历里看过、点「保存」（/api/holidays/apply）
#      才写进 data/holidays.json。两步之间靠预览的指纹对上号，保存的就是看到的那一份。
# 日历是公开组件，已保存的安排随开放的 /api/configs 下发（本来就是公开信息）；检查和保存要管理权限。
HOLIDAY_NAMES = ("元旦", "春节", "清明节", "劳动节", "端午节", "中秋节", "国庆节")
HOLIDAY_SEARCH_URL = "https://sousuo.www.gov.cn/search-gov/data"
HOLIDAY_SEARCH_PARAMS = (
    ("t", "zhengcelibrary_gw"), ("q", "部分节假日安排"), ("searchfield", "title"), ("sort", "pubtime"),
    ("sortType", "1"), ("timetype", "timeqb"), ("type", "gwyzcwjk"), ("p", "1"), ("n", "10"),
)
HOLIDAY_TIMEOUT = 12                   # 单次请求超时（秒）
HOLIDAY_MAX_BYTES = 1024 * 1024        # 通知页约 30KB、检索结果约 20KB，超过 1MB 一定不对
HOLIDAY_CHECK_REUSE = 60               # 一分钟内重复点「同步」直接复用上一次的结果，不去反复敲政府网
HOLIDAY_PREVIEW_TTL = 15 * 60          # 预览到保存之间最多隔多久
_HOLIDAY_TITLE_RE = re.compile(r"^国务院办公厅关于(\d{4})年部分节假日安排的通知$")
_HOLIDAY_NOTICE_PATH_RE = re.compile(r"^/zhengce/(?:zhengceku|content)/[0-9A-Za-z_/-]+\.htm$")
_HOLIDAY_NAME_ALT = "|".join(HOLIDAY_NAMES)
_HOLIDAY_ITEM_RE = re.compile(r"[一二三四五六七八九十]+、((?:{0})(?:、(?:{0}))*)：".format(_HOLIDAY_NAME_ALT))
_HOLIDAY_DATE_RE = re.compile(r"(?:(\d{4})年)?(?:(\d{1,2})月)?(\d{1,2})日(?:[（(]([^（）()]*)[）)])?")
_HOLIDAY_WEEKDAY_RE = re.compile(r"(?:周|星期)([一二三四五六日天])")
_HOLIDAY_DOC_NO_RE = re.compile(r"国办发(?:明电)?〔\d{4}〕\d+号")
_HOLIDAY_SIGNED_RE = re.compile(r"国务院办公厅(\d{4})年(\d{1,2})月(\d{1,2})日")
_HOLIDAY_WEEKDAYS = "一二三四五六日"
_holiday_file_lock = threading.Lock()
_holiday_check_lock = threading.Lock()
_holiday_cache = {"checks": {}, "previews": {}}


class HolidaySyncError(Exception):
    """同步失败的原因，原样给管理员看（不含任何抓回来的原文）。"""


def _holidays_path():
    return Path(DATA_DIR) / "holidays.json"


def _holiday_this_year():
    return datetime.datetime.now(_resolve_tz(DEFAULT_TZ)).year


def holiday_notice_url(url):
    """中国政府网通知正文的规范地址（https://www.gov.cn/zhengce/…htm）；不是就回空串。粘贴时漏了 https:// 也认。"""
    url = str(url or "").strip()
    if url.lower().startswith("www.gov.cn/"):
        url = "https://" + url
    try:
        parts = urlparse(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() != "www.gov.cn":
        return ""
    if parts.port not in (None, 80, 443) or parts.username or parts.password:
        return ""
    if not _HOLIDAY_NOTICE_PATH_RE.match(parts.path or ""):
        return ""
    return "https://www.gov.cn" + parts.path


def _holiday_fetch_allowed(url):
    if holiday_notice_url(url):
        return True
    parts = urlparse(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() == "sousuo.www.gov.cn" and parts.path == "/search-gov/data"


class _HolidayRedirectHandler(urllib.request.HTTPRedirectHandler):
    """只跟随仍在白名单里的跳转（例如 http → https）；跳去别处一律当失败。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _holiday_fetch_allowed(newurl):
            raise urllib.error.HTTPError(newurl, code, "redirect outside whitelist", headers, fp)
        return urllib.request.HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)


def _holiday_get(url):
    """抓白名单里的一个地址，返回 bytes；失败抛 HolidaySyncError。

    先直连（容器环境变量里的 HTTP(S)_PROXY 照常生效）；连不上且「系统设置」里配了 http 代理时再走代理试一次。"""
    if not _holiday_fetch_allowed(url):
        raise HolidaySyncError("只从中国政府网（www.gov.cn）取放假安排")
    headers = {"User-Agent": FAVICON_UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.5",
               "Accept-Language": "zh-CN,zh;q=0.9"}
    try:
        proxy = str(read_store().get("proxy_url") or "").strip()
    except RuntimeError:
        proxy = ""
    routes = [None] + ([proxy] if proxy and not proxy.lower().startswith("socks") else [])
    reason = ""
    for route in routes:
        handlers = [_HolidayRedirectHandler()]
        if route:
            handlers.append(urllib.request.ProxyHandler({"http": route, "https": route}))
        try:
            with urllib.request.build_opener(*handlers).open(urllib.request.Request(url, headers=headers),
                                                              timeout=HOLIDAY_TIMEOUT) as resp:
                data = resp.read(HOLIDAY_MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise HolidaySyncError("中国政府网返回 HTTP {0}".format(exc.code))
        except Exception as exc:  # noqa: BLE001 - DNS / 超时 / TLS：换条路再试
            reason = exc.__class__.__name__
            continue
        if len(data) > HOLIDAY_MAX_BYTES:
            raise HolidaySyncError("中国政府网返回的内容大得不正常，已放弃")
        return data
    raise HolidaySyncError("连不上中国政府网（{0}），稍后再试".format(reason or "网络错误"))


def search_holiday_notices():
    """在国务院政策文件库里按标题找历年「部分节假日安排的通知」：{年份: {url, title, doc_no, published}}。"""
    raw = _holiday_get(HOLIDAY_SEARCH_URL + "?" + urlencode(HOLIDAY_SEARCH_PARAMS))
    try:
        payload = json.loads(raw.decode("utf-8"))
        items = payload["searchVO"]["listVO"]
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise HolidaySyncError("中国政府网的检索接口返回了看不懂的内容，可以改为粘贴通知链接")
    found = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        title = re.sub(r"<[^>]*>", "", str(item.get("title") or "")).strip()
        m = _HOLIDAY_TITLE_RE.match(title)
        url = holiday_notice_url(item.get("url"))
        if not m or not url or str(item.get("puborg") or "国务院办公厅") != "国务院办公厅":
            continue
        year = int(m.group(1))
        found.setdefault(year, {"url": url, "title": title, "doc_no": str(item.get("pcode") or "")[:40]})
    return found


def _holiday_text(html_bytes):
    """通知页 → 去掉标签、实体和一切空白的纯文本（正文的句式里本来就没有空格）。"""
    text = html_bytes.decode("utf-8", "replace")
    text = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", "", text)
    text = html.unescape(re.sub(r"<[^>]*>", "", text))
    return re.sub(r"\s+", "", text)


def _holiday_date(m, year, month, label):
    """把一处「[YYYY年][M月]D日（周X）」落成 date；月份省略时沿用前一个日期的。括号里写了星期几就必须对得上。"""
    y = int(m.group(1)) if m.group(1) else year
    mo = int(m.group(2)) if m.group(2) else month
    if not mo:
        raise HolidaySyncError("{0}：日期「{1}」缺少月份".format(label, m.group(0)))
    try:
        day = datetime.date(y, mo, int(m.group(3)))
    except ValueError:
        raise HolidaySyncError("{0}：日期「{1}」不存在".format(label, m.group(0)))
    wk = _HOLIDAY_WEEKDAY_RE.search(m.group(4) or "")
    if wk and day.weekday() != _HOLIDAY_WEEKDAYS.index(wk.group(1).replace("天", "日")):
        raise HolidaySyncError("{0}：{1} 不是{2}，通知格式可能变了".format(label, day.isoformat(), wk.group(0)))
    return day


def _parse_holiday_item(names, body, year):
    """一条「一、元旦：……」→ ((名字…), 起, 止, [调休上班日…])。"""
    label = "、".join(names)
    sentences = [s for s in body.split("。") if s]
    offs = [s for s in sentences if "放假" in s]
    if len(offs) != 1:
        raise HolidaySyncError("{0}：没找到唯一的放假日期".format(label))
    off = offs[0]
    head = off[:off.index("放假")]
    dates = list(_HOLIDAY_DATE_RE.finditer(head))
    if len(dates) not in (1, 2) or (len(dates) == 2) != ("至" in head):
        raise HolidaySyncError("{0}：放假日期的写法和预期不一致".format(label))
    start = _holiday_date(dates[0], year, 0, label)
    end = start
    if len(dates) == 2:
        end = _holiday_date(dates[1], start.year, start.month, label)
        if end < start and not dates[1].group(1):          # 「12月31日至1月2日」：跨年
            end = _holiday_date(dates[1], start.year + 1, start.month, label)
    if end < start:
        raise HolidaySyncError("{0}：假期的结束早于开始".format(label))
    if "与周末连休" in off:                                  # 「1月1日放假，与周末连休」：连上挨着的周六周日
        while (start - datetime.timedelta(days=1)).weekday() >= 5:
            start -= datetime.timedelta(days=1)
        while (end + datetime.timedelta(days=1)).weekday() >= 5:
            end += datetime.timedelta(days=1)
    count = re.search(r"(?:共|放假)(\d+)天", off)
    if count and int(count.group(1)) != (end - start).days + 1:
        raise HolidaySyncError("{0}：写的是共 {1} 天，日期算出来是 {2} 天".format(label, count.group(1), (end - start).days + 1))
    work = []
    for sentence in sentences:
        if "上班" not in sentence or sentence is off:
            continue
        month = 0
        for m in _HOLIDAY_DATE_RE.finditer(sentence[:sentence.rindex("上班")]):
            day = _holiday_date(m, year, month, label)
            month = day.month
            work.append(day)
    return tuple(names), start, end, work


def _check_holiday_plan(year, spans, work):
    """整份安排的自检：抛 HolidaySyncError。spans = [((名字…), 起, 止)]，work = [date]。"""
    seen = [name for names, _, _ in spans for name in names]
    if sorted(seen) != sorted(HOLIDAY_NAMES):
        raise HolidaySyncError("七个法定节日不全或有重复：{0}".format("、".join(seen) or "无"))
    lo, hi = datetime.date(year - 1, 12, 1), datetime.date(year, 12, 31)
    days_off = set()
    for names, start, end in spans:
        if not (lo <= start <= end <= hi) or (end - start).days >= 12:
            raise HolidaySyncError("{0}：假期 {1}–{2} 超出了合理范围".format("、".join(names), start, end))
        span_days = {start + datetime.timedelta(days=k) for k in range((end - start).days + 1)}
        if span_days & days_off:
            raise HolidaySyncError("{0}：假期和别的假期重叠".format("、".join(names)))
        days_off |= span_days
        for name, fixed in (("元旦", (1, 1)), ("劳动节", (5, 1)), ("国庆节", (10, 1))):
            if name in names and datetime.date(year, *fixed) not in span_days:
                raise HolidaySyncError("{0}的假期没有包含 {1} 月 {2} 日".format(name, *fixed))
    if len(set(work)) != len(work):
        raise HolidaySyncError("调休上班日有重复")
    for day in work:
        if day.weekday() < 5 or day in days_off or not lo <= day <= hi:
            raise HolidaySyncError("调休上班日 {0} 不合理（应当是假期之外的周末）".format(day))


def parse_holiday_notice(html_bytes, year=None):
    """通知页 → 一年的放假安排 {year, off, work, source}；year 给了就必须是那一年的通知。抛 HolidaySyncError。"""
    text = _holiday_text(html_bytes)
    title = re.search(r"国务院办公厅关于(\d{4})年部分节假日安排的通知", text)
    if not title or (year is not None and int(title.group(1)) != year):
        raise HolidaySyncError("这不是{0}年的「部分节假日安排的通知」".format(year or "某"))
    year = int(title.group(1))
    start = text.find("通知如下", title.end())
    if start < 0:
        raise HolidaySyncError("通知正文的格式和预期不一致")
    stop = min(len(text), start + 4000)                      # 正文到「节假日期间……」或落款为止
    tail = text.find("节假日期间", start)
    signed = _HOLIDAY_SIGNED_RE.search(text, start)
    for pos in (tail, signed.start() if signed else -1):
        if pos > start:
            stop = min(stop, pos)
    body = text[start:stop]
    heads = list(_HOLIDAY_ITEM_RE.finditer(body))
    if not heads:
        raise HolidaySyncError("通知里没找到「一、元旦：……」这样的条目")
    spans, work = [], []
    for pos, m in enumerate(heads):
        chunk = body[m.end():heads[pos + 1].start() if pos + 1 < len(heads) else len(body)]
        names, s, e, w = _parse_holiday_item(m.group(1).split("、"), chunk, year)
        spans.append((names, s, e))
        work.extend(w)
    _check_holiday_plan(year, spans, work)
    doc_no = _HOLIDAY_DOC_NO_RE.search(text)
    published = ""
    if signed:
        try:
            published = datetime.date(*(int(x) for x in signed.groups())).isoformat()
        except ValueError:
            published = ""
    return {
        "year": year,
        "off": [["、".join(names), s.isoformat(), e.isoformat()] for names, s, e in sorted(spans, key=lambda x: x[1])],
        "work": sorted(d.isoformat() for d in work),
        "source": {"title": "国务院办公厅关于{0}年部分节假日安排的通知".format(year),
                   "doc_no": doc_no.group(0) if doc_no else "", "published": published},
    }


def _coerce_holiday_plan(year, raw):
    """读盘路径：按同一套规则重验一遍，文件被手改坏了的年份直接丢掉（回落到页面内置的数据）。"""
    try:
        spans = []
        for name, start, end in raw["off"]:
            names = tuple(str(name).split("、"))
            spans.append((names, datetime.date.fromisoformat(start), datetime.date.fromisoformat(end)))
        work = [datetime.date.fromisoformat(d) for d in raw["work"]]
        _check_holiday_plan(year, spans, work)
    except (HolidaySyncError, KeyError, TypeError, ValueError):
        return None
    source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    return {
        "year": year,
        "off": [["、".join(names), s.isoformat(), e.isoformat()] for names, s, e in spans],
        "work": sorted(d.isoformat() for d in work),
        "source": {"title": _squash_text(source.get("title"), 60), "url": holiday_notice_url(source.get("url")),
                   "doc_no": _squash_text(source.get("doc_no"), 40), "published": _valid_deck_date(source.get("published"))},
        "synced_at": _todo_stamp(raw.get("synced_at")),
    }


def read_holidays():
    """{年份字符串: 安排}；文件不存在回 {}，读坏了抛 RuntimeError。"""
    path = _holidays_path()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise RuntimeError("读取放假安排失败：{0}".format(exc))
    return _holiday_plans_from(raw)


def _holiday_plans_from(raw):
    plans = {}
    for key, value in ((raw.get("plans") if isinstance(raw, dict) else None) or {}).items():
        if re.match(r"^\d{4}$", str(key)) and 2000 <= int(key) <= 2100 and isinstance(value, dict):
            plan = _coerce_holiday_plan(int(key), value)
            if plan:
                plans[str(key)] = plan
    return plans


def _holiday_core(plan):
    return {"off": plan["off"], "work": plan["work"]}


def check_holiday_plans(url=""):
    """去中国政府网查今年和明年（或 url 指向的那一篇）的安排，只预览不落盘。

    返回 {years: [{year, status: found / unpublished / error, …}], token}；整体连不上时抛 HolidaySyncError。"""
    this_year = _holiday_this_year()
    if url:
        notice = holiday_notice_url(url)
        if not notice:
            raise HolidaySyncError(HOLIDAY_BAD_LINK)
        plan = parse_holiday_notice(_holiday_get(notice))
        if not 2000 <= plan["year"] <= this_year + 1:
            raise HolidaySyncError("{0} 年的安排不在可同步的范围里".format(plan["year"]))
        found = {plan["year"]: {"url": notice, "plan": plan}}
        wanted = [plan["year"]]
    else:
        notices = search_holiday_notices()
        found, wanted = {}, [this_year, this_year + 1]
        for year in wanted:
            if year in notices:
                found[year] = notices[year]
    try:
        stored = read_holidays()
    except RuntimeError:
        stored = {}
    rows = []
    for year in wanted:
        hit = found.get(year)
        if not hit:
            rows.append({"year": year, "status": "unpublished"})
            continue
        try:
            plan = hit.get("plan") or parse_holiday_notice(_holiday_get(hit["url"]), year)
        except HolidaySyncError as exc:
            rows.append({"year": year, "status": "error", "error": str(exc), "url": hit["url"]})
            continue
        plan["source"]["url"] = hit["url"]
        plan["source"]["doc_no"] = plan["source"]["doc_no"] or hit.get("doc_no", "")
        old = stored.get(str(year))
        rows.append(dict(plan, status="found", stored=bool(old) and _holiday_core(old) == _holiday_core(plan)))
    plans = [r for r in rows if r["status"] == "found"]
    token = hashlib.sha256(json.dumps([[r["year"], _holiday_core(r)] for r in plans]).encode()).hexdigest()[:32] if plans else ""
    return {"years": rows, "token": token, "checked_at": _now_str()}


def save_holiday_plans(plans):
    """把核对过的几年安排写进 holidays.json（锁内读改写、留 .bak）。返回 (整份, 实际有变化的年份)。"""
    with _holiday_file_lock:
        current = read_holidays()
        changed = []
        for plan in plans:
            key = str(plan["year"])
            old = current.get(key)
            if old and _holiday_core(old) == _holiday_core(plan) and old["source"].get("url") == plan["source"].get("url"):
                continue
            current[key] = dict({k: plan[k] for k in ("year", "off", "work", "source")}, synced_at=_now_str())
            changed.append(plan["year"])
        if changed:
            path = _holidays_path()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                _backup_before_write(path)
                _write_text_atomic(path, json.dumps({"plans": current}, ensure_ascii=False, indent=2))
            except OSError as exc:
                raise RuntimeError("放假安排写入失败（请检查数据目录是否可写）：{0}".format(exc))
        return read_holidays(), changed


HOLIDAY_BAD_LINK = "只接受中国政府网（https://www.gov.cn/zhengce/…）上的通知链接"


def _holiday_request_url():
    """(请求体, 管理员粘贴的通知链接)；链接不在白名单里时第二项是 None——调用方直接回 400，不发任何请求。"""
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    url = str(payload.get("url") or "").strip()[:300]
    return payload, (url if not url or holiday_notice_url(url) else None)


@app.post("/api/holidays/check")
def api_holidays_check():
    guard = _guard_admin()
    if guard:
        return guard
    _, url = _holiday_request_url()
    if url is None:
        return jsonify({"ok": False, "error": HOLIDAY_BAD_LINK}), 400
    now = time.time()
    cached = _holiday_cache["checks"].get(url)
    if cached and now - cached[0] < HOLIDAY_CHECK_REUSE:
        return jsonify(dict(cached[1], ok=True, reused=True))
    if not _holiday_check_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "正在查询中国政府网，请稍候"}), 429
    try:
        result = check_holiday_plans(url)
    except HolidaySyncError as exc:
        return jsonify({"ok": False, "error": str(exc), "can_paste": not url}), 502
    finally:
        _holiday_check_lock.release()
    _holiday_cache["checks"] = {url: (now, result)}
    previews = {k: v for k, v in _holiday_cache["previews"].items() if now - v[0] < HOLIDAY_PREVIEW_TTL}
    if result["token"]:
        previews[result["token"]] = (now, result)
    _holiday_cache["previews"] = dict(sorted(previews.items(), key=lambda kv: kv[1][0])[-8:])
    return jsonify(dict(result, ok=True))


@app.post("/api/holidays/apply")
def api_holidays_apply():
    """保存刚才预览过的那一份。预览已过期（或进程重启过）就按同样的条件重查一遍，指纹对上才保存。"""
    guard = _guard_admin()
    if guard:
        return guard
    payload, url = _holiday_request_url()
    if url is None:
        return jsonify({"ok": False, "error": HOLIDAY_BAD_LINK}), 400
    token = str(payload.get("token") or "")
    hit = _holiday_cache["previews"].get(token) if token else None
    if hit and time.time() - hit[0] < HOLIDAY_PREVIEW_TTL:
        result = hit[1]
    else:
        if not token:
            return jsonify({"ok": False, "error": "先检查一遍再保存"}), 400
        if not _holiday_check_lock.acquire(blocking=False):
            return jsonify({"ok": False, "error": "正在查询中国政府网，请稍候"}), 429
        try:
            result = check_holiday_plans(url)
        except HolidaySyncError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 502
        finally:
            _holiday_check_lock.release()
        if result["token"] != token:
            return jsonify({"ok": False, "error": "中国政府网上的内容和刚才看到的不一致，请重新检查"}), 409
    try:
        plans, changed = save_holiday_plans([r for r in result["years"] if r["status"] == "found"])
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    _holiday_cache["checks"] = {}          # 缓存里的「和已保存的是否一致」已经过时
    return jsonify({"ok": True, "holidays": {"plans": plans}, "changed": changed})


@app.get("/api/configs/export")
def api_export():
    guard = _guard_admin()
    if guard:
        return guard
    try:
        store = read_store()
        # 待办存在单独的 todos.json 里，导出时并进来，一份文件带走全部数据；首页组件的倒数日 / 便签（deck.json）同理。
        store["todos"] = read_todos()
        store["deck"] = read_deck()
        store["library"] = hub_library.export_state()   # 稍后看、备注、归类规则这些（library.json）；回收站和存下的正文不带
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify(store)


@app.post("/api/configs/import")
def api_import():
    guard = _guard_admin()
    if guard:
        return guard
    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"ok": False, "error": "请求体不是合法 JSON"}), 400

    if isinstance(payload, list):
        raw_configs, proxy_url, schedule, bookmarks_raw, groups_raw = payload, None, None, None, None
    elif isinstance(payload, dict):
        raw_configs = payload.get("configs")
        proxy_url = payload.get("proxy_url")
        schedule = payload.get("schedule")
        bookmarks_raw = payload.get("bookmarks")
        groups_raw = payload.get("link_groups")
    else:
        return jsonify({"ok": False, "error": "格式应为数组或对象"}), 400

    if not isinstance(raw_configs, list):
        return jsonify({"ok": False, "error": "缺少 configs 数组"}), 400

    cleaned = []
    for i, c in enumerate(raw_configs):
        try:
            cleaned.append(clean_config(c))
        except ValueError as exc:
            return jsonify({"ok": False, "error": "第 {0} 组配置无效：{1}".format(i + 1, exc)}), 400

    # 收藏站点为可选项：仅当导入数据提供 bookmarks 数组时才覆盖，否则保留现有。
    cleaned_bookmarks = None
    if isinstance(bookmarks_raw, list):
        cleaned_bookmarks = []
        for i, b in enumerate(bookmarks_raw):
            try:
                cleaned_bookmarks.append(clean_bookmark(b))
            except ValueError as exc:
                return jsonify({"ok": False, "error": "第 {0} 条收藏无效：{1}".format(i + 1, exc)}), 400

    # 链接分组同样为可选项：仅当导入数据提供 link_groups 数组时才覆盖。
    cleaned_groups = None
    if isinstance(groups_raw, list):
        cleaned_groups, taken = [], set()
        if len(groups_raw) > MAX_LINK_GROUPS:
            return jsonify({"ok": False, "error": "分组数量过多（最多 {0} 个）".format(MAX_LINK_GROUPS)}), 400
        for i, g in enumerate(groups_raw):
            try:
                cg = clean_link_group(g, None, taken, with_links=True)
            except ValueError as exc:
                return jsonify({"ok": False, "error": "第 {0} 个分组无效：{1}".format(i + 1, exc)}), 400
            taken.add(cg["id"])
            cleaned_groups.append(cg)

    try:
        with _store_lock:
            store = read_store()
            store["configs"] = cleaned
            if proxy_url is not None:
                store["proxy_url"] = str(proxy_url or "").strip()
            # 这两个的校验会抛 ValueError（时间格式、刷新间隔档位）。不单独接住的话
            # 会一路冒到 500 处理器，用户只看到「服务器内部错误」，不知道哪个字段不对。
            if isinstance(schedule, dict):
                store["schedule"] = _clean_schedule(schedule, store.get("schedule") or {})
            if isinstance(payload, dict) and isinstance(payload.get("refresh"), dict):
                store["refresh"] = _clean_refresh(payload["refresh"], store.get("refresh") or {})
            if cleaned_bookmarks is not None:
                store["bookmarks"] = cleaned_bookmarks
            if cleaned_groups is not None:
                store["link_groups"] = cleaned_groups
            write_store(store)
        # 待办同样是可选项：导入数据带了 todos 数组才覆盖（旧版导出的文件没有这个键）。
        if isinstance(payload, dict) and isinstance(payload.get("todos"), list):
            imported_todos = _coerce_todos(payload["todos"])
            mutate_todos(lambda items: items.__setitem__(slice(None), imported_todos))
        # 首页组件数据也一样：带了 deck 对象才覆盖。
        if isinstance(payload, dict) and isinstance(payload.get("deck"), dict):
            imported_deck = _coerce_deck(payload["deck"])
            mutate_deck(lambda deck: deck.update(imported_deck))
        if isinstance(payload, dict) and isinstance(payload.get("library"), dict):
            hub_library.import_state(payload["library"])
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True, "count": len(cleaned)})


# 待办、首页组件、放假安排各自单独存文件，也各自留 .bak 和按天快照（_backup_before_write）。
# 「配置恢复」把它们和 config.json 列在一起，误删了待办或打卡记录不用登服务器拷文件。
# 恢复走各自的锁与规整函数；写入前照常 _backup_before_write，所以恢复前的样子落在 .bak，
# 恢复错了再点一次「上一次写入前」就回来了。
def _todos_from(raw):
    items = _coerce_todos(raw.get("todos") if isinstance(raw, dict) else raw)
    done = sum(1 for t in items if t.get("done"))
    return {"todos": items}, "待办 {0} 条（已完成 {1}）".format(len(items), done)


def _deck_from(raw):
    if not isinstance(raw, dict):
        raise ValueError("格式不是对象")
    deck = _coerce_deck(raw)
    return deck, "倒数日 {0} 个 · 戒烟打卡 {1} 天{2}".format(
        len(deck["days"]), len(deck["smoke"]["days"]), " · 有便签" if deck["memo"]["text"] else "")


def _holidays_from(raw):
    if not isinstance(raw, dict):
        raise ValueError("格式不是对象")
    plans = _holiday_plans_from(raw)
    years = "、".join(sorted(plans)) or "无"
    return {"plans": plans}, "放假安排：{0} 年".format(years) if plans else "放假安排：无"


_DATA_BACKUP_KINDS = {
    # kind: (文件路径, 锁, 读出并规整, 名称)
    "todos": (lambda: _todos_path(), _todos_lock, _todos_from, "待办"),
    "deck": (lambda: _deck_path(), _deck_lock, _deck_from, "首页组件"),
    "holidays": (lambda: _holidays_path(), _holiday_file_lock, _holidays_from, "放假安排"),
}


def _data_backup_path(kind, backup_id):
    """同 _backup_path：id 只认 "bak" 或 YYYY-MM-DD，绝不把请求里的字符串拼进路径。"""
    path = _DATA_BACKUP_KINDS[kind][0]()
    if backup_id == _BACKUP_LATEST_ID:
        return path.with_name(path.name + ".bak")
    if _STAMP_DAY_RE.match(str(backup_id or "")):
        return _daily_backup_name(path, backup_id)
    return None


def _describe_data_backup(kind, source):
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
        data, summary = _DATA_BACKUP_KINDS[kind][2](raw)
    except (ValueError, OSError) as exc:
        return False, "无法解析：{0}".format(exc), None
    return True, summary, data


def list_data_backups():
    found = []
    for kind, (path_fn, _lock, _parse, name) in _DATA_BACKUP_KINDS.items():
        path = path_fn()
        candidates = [(_BACKUP_LATEST_ID, path.with_name(path.name + ".bak"), "上一次写入前")]
        try:
            prefix, suffix = path.name + ".", ".bak"
            for snap in sorted(path.parent.glob(path.name + ".*.bak"), reverse=True):
                day = snap.name[len(prefix):-len(suffix)]
                if _STAMP_DAY_RE.match(day or ""):
                    candidates.append((day, snap, "{0} 当天首次改动前".format(day)))
        except OSError:
            pass
        for backup_id, snap, label in candidates:
            try:
                stat_result = snap.stat()
            except OSError:
                continue
            valid, summary, _ = _describe_data_backup(kind, snap)
            found.append({
                "kind": kind, "kind_label": name, "id": backup_id, "label": label,
                "valid": valid, "summary": summary, "size": stat_result.st_size,
                "at": datetime.datetime.fromtimestamp(stat_result.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
    return found


def restore_data_backup(kind, backup_id):
    """返回 (状态码, 响应体)。"""
    source = _data_backup_path(kind, backup_id)
    if source is None:
        return 400, {"ok": False, "error": "备份标识无效"}
    path_fn, lock, _parse, name = _DATA_BACKUP_KINDS[kind]
    with lock:
        if not source.is_file():
            return 404, {"ok": False, "error": "该备份不存在"}
        valid, summary, data = _describe_data_backup(kind, source)
        if not valid:
            return 400, {"ok": False, "error": "这份备份本身也读不出来：{0}".format(summary)}
        path = path_fn()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _backup_before_write(path)   # 恢复前的样子留在 .bak
            _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))
        except OSError as exc:
            return 500, {"ok": False, "error": "恢复失败：{0}".format(exc)}
    if kind == "holidays":
        _holiday_cache["checks"] = {}      # 「和已保存的是否一致」的缓存已经过时
    return 200, {"ok": True, "kind": kind, "restored": backup_id, "summary": "{0}：{1}".format(name, summary)}


@app.get("/api/backups")
def api_backups():
    """列出可恢复的备份（配置 + 待办 / 首页组件 / 放假安排）；需管理密码。

    刻意不读 store —— config.json 正是坏掉的那个文件时，这个接口必须还能用。
    """
    guard = _guard_admin()
    if guard:
        return guard
    configs = [dict(b, kind="config", kind_label="配置") for b in list_config_backups()]
    return jsonify({"ok": True, "backups": configs + list_data_backups()})


@app.post("/api/configs/restore")
def api_restore():
    """用指定备份覆盖 config.json；需管理密码。

    覆盖前把当前文件另存为 .corrupt-<时间戳>，这样即使恢复错了备份也还有回头路。
    """
    guard = _guard_admin()
    if guard:
        return guard
    payload = request.get_json(silent=True) or {}
    backup_id = str(payload.get("source") or "").strip()
    kind = str(payload.get("kind") or "config").strip()
    if kind in _DATA_BACKUP_KINDS:
        code, body = restore_data_backup(kind, backup_id)
        return jsonify(body), code
    if kind != "config":
        return jsonify({"ok": False, "error": "备份类型无效"}), 400
    source = _backup_path(backup_id)
    if source is None:
        return jsonify({"ok": False, "error": "备份标识无效"}), 400
    try:
        with _store_lock:
            if not source.is_file():
                return jsonify({"ok": False, "error": "该备份不存在"}), 404

            valid, summary = _describe_backup(source)
            if not valid:
                # 拿一份坏备份去覆盖，只会把一个问题变成两个。
                return jsonify({"ok": False, "error": "这份备份本身也读不出来：{0}".format(summary)}), 400

            path = Path(CONFIG_FILE)
            text = source.read_text(encoding="utf-8")
            if path.is_file():
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                keep = path.with_name("{0}.corrupt-{1}".format(path.name, stamp))
                _write_text_atomic(keep, path.read_text(encoding="utf-8", errors="replace"))
            _write_text_atomic(path, text)
    except OSError as exc:
        return jsonify({"ok": False, "error": "恢复失败：{0}".format(exc)}), 500

    # 图标缓存按 config.json 的 mtime 判定失效，恢复后强制重算一次。
    _favicon_ctx["stamp"] = None
    return jsonify({"ok": True, "restored": backup_id, "summary": summary})


# =========================
# 路由：全局设置（管理）
# =========================

def _clean_refresh(payload, existing):
    cfg = normalize_refresh(existing)
    if "enabled" in payload:
        cfg["enabled"] = bool(payload.get("enabled"))
    if "interval_minutes" in payload:
        try:
            minutes = int(payload.get("interval_minutes"))
        except (TypeError, ValueError):
            raise ValueError("刷新间隔需为数字")
        if minutes not in REFRESH_INTERVALS:
            raise ValueError("刷新间隔需为 {0} 分钟之一".format(
                " / ".join(str(x) for x in REFRESH_INTERVALS)))
        # 换了间隔就重新计时，避免「从 24 小时改成 15 分钟」还要等到下一个 24 小时。
        if minutes != cfg["interval_minutes"]:
            cfg["interval_minutes"] = minutes
            cfg["last_run_ts"] = 0.0
    return cfg


def _clean_schedule(payload, existing):
    schedule = dict(existing or {})
    if "enabled" in payload:
        schedule["enabled"] = bool(payload.get("enabled"))
    if "time" in payload:
        t = str(payload.get("time") or "").strip()
        if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", t):
            raise ValueError("time 需为 HH:MM 格式")
        # 规整为两位小时。
        hh, mm = t.split(":")
        schedule["time"] = "{0:02d}:{1}".format(int(hh), mm)
    return schedule


@app.put("/api/settings")
@_admin_store_edit
def api_settings(payload):
    try:
        store = read_store()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

    if "proxy_url" in payload:
        store["proxy_url"] = str(payload.get("proxy_url") or "").strip()
    if "schedule" in payload and isinstance(payload["schedule"], dict):
        try:
            store["schedule"] = _clean_schedule(payload["schedule"], store.get("schedule") or {})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
    if "refresh" in payload and isinstance(payload["refresh"], dict):
        try:
            store["refresh"] = _clean_refresh(payload["refresh"], store.get("refresh") or {})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    try:
        write_store(store)
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({"ok": True})


@app.get("/api/history")
def api_history():
    """运行历史含各账号的签到结果与额度，属于账号主人的私有数据；需管理密码。"""
    guard = _guard_admin()
    if guard:
        return guard
    return jsonify({"ok": True, "history": read_history()})


# 验证管理密码是否正确（前端解锁用）；通过后下发会话 Cookie 以持久保持解锁状态。
# 失败计数在这里落地：窗口内错够次数直接 429，堵住在线爆破。
@app.post("/api/auth")
def api_auth():
    if not ADMIN_PASSWORD:
        return jsonify({"ok": True})
    wait = _lockout_wait()
    if wait:
        return _locked_response(wait)
    if not admin_ok():
        if not request.headers.get("X-Admin-Password"):
            record_login_failure()   # 没带密码头（只带了失效 Cookie）；带头猜错已在 admin_ok 里记过
        remaining = max(0, LOGIN_MAX_FAILS - len(_login_fails.get(client_ip()) or []))
        return jsonify({"ok": False, "error": "管理密码不正确", "attempts_left": remaining}), 401
    clear_login_failures()
    return _set_session_cookie(jsonify({"ok": True}))


# 主动锁定：清除会话 Cookie。
@app.post("/api/logout")
def api_logout():
    return _clear_session_cookie(jsonify({"ok": True}))


# ---- AI 聊天：给 HaloWebUI 的 iframe 签一张一次性票据 ----

# 明确知道对面不认我们的票（密钥不一致、对面没配）时就不签了：签了也是白送对面一次「验签失败」的计数。
# 「不知道」（多半是这台机器连不上对面）照签——管理员的浏览器是自己直连 HaloWebUI 的。
_CHAT_SSO_HINTS = {
    "secret_unset": "没有配置 HUB_TRUSTED_EMBED_ADMIN_SECRET，需要在下面的页面里自己登录 HaloWebUI。",
    "no_password": "本站没有设管理密码，不会替任何人登录 HaloWebUI。",
    "password_public": "本站的管理密码曾以明文出现在公开的代码仓库历史里，换掉之前不会用它替你登录 HaloWebUI。"
                       "请在下面的页面里自己登录；更换 GYQD_ADMIN_PASSWORD 后自动恢复免登录。",
    "password_short": "本站的管理密码少于 {0} 位，不会用它替你登录 HaloWebUI。".format(MIN_ADMIN_PASSWORD_LEN),
    "secret_mismatch": "两边的 HUB_TRUSTED_EMBED_ADMIN_SECRET 不一致，HaloWebUI 不认本站签的票据。",
    "peer_not_configured": "HaloWebUI 那边还没有配置 HUB_TRUSTED_EMBED_ADMIN_SECRET（或还没更新到支持的版本）。",
    "issuer": "HaloWebUI 的 HUB_URL 写的不是本站的地址，它不认本站签的票据。",
    "no_session_user": "HaloWebUI 找不到可以登录的账号（HUB_EMBED_USER_EMAIL 写错了，或主管理员不存在）。",
}


@app.post("/api/chat/ticket")
def api_chat_ticket():
    """「AI 聊天」标签页的 iframe 地址。只给已解锁的管理员；每次调用都是一张新的一次性凭据，
    所以是 POST、不可缓存。签不了票时照样回 HaloWebUI 的普通地址和原因——标签页不能因此打不开。

    可选的 {"prompt": "..."} 会被编进地址，对面落地就自动发出去（见 chat_target_url）。
    可选的 {"back": "/c/<id>"}：框里的会话过期、对面请本站重新登录时，登录后回到那个对话。
    带问题的地址里还会挂上 HUB_CHAT_MODEL 指定的模型（默认 gpt-chat）；不带问题时不挂，
    HaloWebUI 的默认模型不受影响。{"design": true}：这是「点选改界面」的需求，改挂 HUB_DESIGN_MODEL，
    放不下时不截断（少半句的需求会改错东西），回 400 让人删短。问题过长时后端自己截断并在回包里说明，前端据此提示。
    """
    guard = _guard_admin()
    if guard:
        return guard
    if not chat_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    payload = request.get_json(silent=True)
    prompt = clean_chat_prompt(payload.get("prompt")) if isinstance(payload, dict) else ""
    back = clean_chat_back(payload.get("back")) if isinstance(payload, dict) else ""
    design = isinstance(payload, dict) and payload.get("design") is True
    if design and not (DESIGN_MODEL and prompt):
        return jsonify({"ok": False, "error": "没有开启「改界面」，或需求是空的"}), 400
    model = DESIGN_MODEL if design else CHAT_MODEL
    issuer = request_public_origin()
    blocker = chat_sso_blocker() or ("" if issuer else "issuer_unknown")
    handshake = ensure_chat_handshake(issuer)
    if not blocker and handshake["ok"] is False:
        blocker = handshake["reason"]
    framed_ok = None   # 对面的 frame-ancestors 里有没有本站；不知道就是 None
    if isinstance(handshake["frame_ancestors"], list) and issuer:
        framed_ok = issuer in handshake["frame_ancestors"]
    ticket = "" if blocker else issue_chat_ticket(CHAT_PURPOSE_ENTER, issuer, CHAT_URL)
    url, sent, truncated = chat_target_url(CHAT_URL, prompt, ticket, model, back)
    if design and truncated:
        return jsonify({"ok": False, "error": "需求太长，地址里放不下，请删短一些"}), 400
    resp = jsonify({
        "ok": True, "url": url, "sso": not blocker,
        "reason": blocker, "hint": _CHAT_SSO_HINTS.get(blocker, ""),
        "framed_ok": framed_ok,
        "prompt": sent, "prompt_truncated": truncated,
        "model": model if sent else "",
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp



# ---- 「笔记」标签页：框里的第一页，替已解锁的管理员把票据交给 WebObsidian ----

_VAULT_SSO_HINTS = {
    "secret_unset": "HUB_VAULT_EMBED_SECRET 少于 32 个字符，已被忽略：不能替你登录笔记。"
                    "请用 python3 -c \"import secrets; print(secrets.token_hex(32))\" 重新生成，两边填同一个值。",
    "no_password": "本站没有设管理密码，不会替任何人登录笔记。",
    "password_public": "本站的管理密码曾以明文出现在公开的代码仓库历史里，换掉之前不会用它替你登录笔记。"
                       "更换 GYQD_ADMIN_PASSWORD 后自动恢复。",
    "password_short": "本站的管理密码少于 {0} 位，不会用它替你登录笔记。".format(MIN_ADMIN_PASSWORD_LEN),
    "issuer_unknown": "认不出本站对外的地址，票据没法写签发方。请在 .env 里设置 HUB_PUBLIC_ORIGIN。",
}


# 表单提交进哪张框（Hub 的笔记框各有一个 hub-vault-<序号> 的名字，见 index.html 的 openVault）。
_VAULT_FRAME_NAME = re.compile(r"hub-vault-[0-9]{1,9}")


# Hub 此刻的深浅色（见 index.html 的 frameTheme）：只认这几个值，别的当没给。
# neural = 星核壁纸场景，WebObsidian 用黑金主题；它是深色的，跳板页按 dark 画。
_VAULT_THEMES = ("dark", "light", "neural")


def _vault_open_page(state, status, message="", ticket="", to="/", target="", theme=""):
    """/vault/open 的响应（说明见 _embed_open_page）。

    theme（dark / light，星核场景下是 neural）挂在表单地址的 # 上：对面登录后 303 到笔记页时浏览器把 # 带过去（重定向的
    Location 没有 # 时沿用原地址的），WebObsidian 据此在「跟随系统」时跟着 Hub 的深浅色。# 不会发给服务器。"""
    theme = theme if theme in _VAULT_THEMES else ""
    action = VAULT_URL + "/auth/hub/sso" + ("#hub_theme=" + theme if theme else "")
    return _embed_open_page(VAULT_URL, "笔记", action, state, status, message, ticket, to, target, theme)


_SCENE_SHADES = {"neural": "dark", "starcore": "dark", "starcore-light": "light"}


def _embed_open_page(origin, label, action, state, status, message, ticket, to, target, theme):
    """框里第一页（/vault/open、/monitor/open、/gateway/open）的响应：自己一套收得很紧的响应头。

    - frame-ancestors 'self' + SAMEORIGIN：只能待在本站自己的框里（全站其余响应仍是 'none' / DENY）；
    - form-action 只许对面（origin）的源，script-src 只许这一页带 nonce 的那一行；
    - no-store：票据一次性、60 秒，不许任何一层缓存留着它；
    - Referrer-Policy: strict-origin（全站是 no-referrer）：no-referrer 会让浏览器在跨源表单 POST 上
      把 Origin 写成 null，对面就认不出这是本站的页面。strict-origin 只多带出本站的源，不带路径。

    theme 是给对面的值；这一页自己只分深浅：场景主题按自己的深浅画（笔记的 neural、网关的 starcore 是深色，
    网关的 starcore-light 是浅色）。"""
    nonce = secrets.token_urlsafe(16)
    body = render_template("vault_open.html", state=state, message=message, ticket=ticket, to=to, target=target,
                           action=action, vault_host=origin.split("://", 1)[-1], label=label,
                           nonce=nonce, theme=_SCENE_SHADES.get(theme, theme))
    resp = app.response_class(body, status=status, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Referrer-Policy"] = "strict-origin"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{0}'; "
        "form-action {1}; base-uri 'none'; frame-ancestors 'self'".format(nonce, origin))
    return resp


_MONITOR_SSO_HINTS = {
    "secret_unset": "HUB_MONITOR_EMBED_SECRET 少于 32 个字符，已被忽略：不能替你登录监控。",
    "no_password": "本站没有设管理密码，不会替任何人登录监控。",
    "password_public": "本站的管理密码曾以明文出现在公开的代码仓库历史里，换掉之前不会用它替你登录监控。",
    "password_short": "本站的管理密码少于 {0} 位，不会用它替你登录监控。".format(MIN_ADMIN_PASSWORD_LEN),
    "issuer_unknown": "认不出本站对外的地址，票据没法写签发方。请在 .env 里设置 HUB_PUBLIC_ORIGIN。",
}
_MONITOR_FRAME_NAME = re.compile(r"hub-fleet-[0-9]{1,9}")
_MONITOR_THEMES = ("dark", "light")


@app.get("/monitor/open")
def monitor_open():
    """「监控」标签页的第一页，流程与 /vault/open 相同。已解锁且管理密码、密钥都合格才签票；
    ?target= 是 Hub 监控框的名字，?theme= 是 Hub 此刻的深浅色（对面校验后带到落地页地址上）。"""
    if not monitor_embed_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    theme = request.args.get("theme") or ""
    theme = theme if theme in _MONITOR_THEMES else ""
    action = MONITOR_URL + "/auth/hub/sso" + ("?theme=" + theme if theme else "")

    def page(state, status, message="", ticket="", target=""):
        return _embed_open_page(MONITOR_URL, "监控", action, state, status, message, ticket, "/", target, theme)

    if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
        return page("refused", 403, "只能从本站打开监控。")
    if ADMIN_PASSWORD and not admin_ok():
        return page("locked", 401, "请先在 Bookmark Hub 里解锁，监控会跟着登录。")
    blocker = monitor_sso_blocker()
    issuer = request_public_origin()
    if not blocker and not issuer:
        blocker = "issuer_unknown"
    if blocker:
        return page("blocked", 403, _MONITOR_SSO_HINTS.get(blocker, blocker))
    target = request.args.get("target") or ""
    target = target if _MONITOR_FRAME_NAME.fullmatch(target) else ""
    return page("ok", 200, ticket=issue_monitor_ticket(issuer, MONITOR_URL), target=target)


_GATEWAY_SSO_HINTS = {
    "secret_unset": "HUB_GATEWAY_EMBED_SECRET 少于 32 个字符，已被忽略：不能替你登录网关。",
    "no_password": "本站没有设管理密码，不会替任何人登录网关。",
    "password_public": "本站的管理密码曾以明文出现在公开的代码仓库历史里，换掉之前不会用它替你登录网关。",
    "password_short": "本站的管理密码少于 {0} 位，不会用它替你登录网关。".format(MIN_ADMIN_PASSWORD_LEN),
    "issuer_unknown": "认不出本站对外的地址，票据没法写签发方。请在 .env 里设置 HUB_PUBLIC_ORIGIN。",
}
_GATEWAY_FRAME_NAME = re.compile(r"hub-gateway-[0-9]{1,9}")
# starcore / starcore-light = 星核壁纸的深空 / 白昼场景：网关页据此打开完整的星核特效。
_GATEWAY_THEMES = ("dark", "light", "starcore", "starcore-light")


@app.get("/gateway/open")
def gateway_open():
    """「网关」标签页的第一页，流程与 /monitor/open 相同。已解锁且管理密码、密钥都合格才签票；
    ?target= 是 Hub 网关框的名字（只认 hub-gateway-<序号>）；?theme= 是 Hub 此刻的深浅色或场景，
    挂在表单地址的 # 上（同 /vault/open：对面登录后 303 到管理页时浏览器把 # 带过去，# 不发给服务器）。"""
    if not gateway_embed_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    theme = request.args.get("theme") or ""
    theme = theme if theme in _GATEWAY_THEMES else ""
    action = GATEWAY_URL + "/auth/hub/sso" + ("#hub_theme=" + theme if theme else "")

    def page(state, status, message="", ticket="", target=""):
        return _embed_open_page(GATEWAY_URL, "网关", action, state, status, message, ticket, GATEWAY_LANDING,
                                target, theme)

    if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
        return page("refused", 403, "只能从本站打开网关。")
    if ADMIN_PASSWORD and not admin_ok():
        return page("locked", 401, "请先在 Bookmark Hub 里解锁，网关会跟着登录。")
    blocker = gateway_sso_blocker()
    issuer = request_public_origin()
    if not blocker and not issuer:
        blocker = "issuer_unknown"
    if blocker:
        return page("blocked", 403, _GATEWAY_SSO_HINTS.get(blocker, blocker))
    target = request.args.get("target") or ""
    target = target if _GATEWAY_FRAME_NAME.fullmatch(target) else ""
    return page("ok", 200, ticket=issue_gateway_ticket(issuer, GATEWAY_URL), target=target)


# ---- 「监控」页顶上的 home-vps 线路卡：只显示，不切换 ----
#
# 家里路由器（openclash-ops 的 ops.py report）每轮看门狗后把一份精简快照 POST 到 /api/route-status，
# 带 Authorization: Bearer <HUB_ROUTE_REPORT_SECRET>（路由器那边同一把，≥ 32 字符；没配 = 没有这张卡）。
# 本站只按白名单收字段、原样存进 data/route_status.json，解锁的人在监控页 GET 回去；措辞全在页面里。
# 反方向不存在：本站没有任何能改路由的接口，也不保存路由器的地址或凭据。
ROUTE_REPORT_SECRET = os.environ.get("HUB_ROUTE_REPORT_SECRET", "").strip()
ROUTE_REPORT_MAX_BYTES = 32 * 1024
ROUTE_PATHS = ("self", "chain", "airport")
ROUTE_BASES = ("workday", "makeup", "rest", "holiday", "evening", "manual", "unknown")
ROUTE_PINS = ("plan", "takeover", "auto", "manual")
ROUTE_REASONS = ("delay", "slow", "down", "flap", "other")
ROUTE_CAUSES = ("fallback", "switch", "airport", "before")
_ROUTE_KEY = re.compile(r"[a-z]{2,8}")
_ROUTE_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_ROUTE_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_route_lock = threading.Lock()


def _clean_route_dashboard_url(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    if len(text) > 500 or _ROUTE_CTRL.search(text):
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return ""
    return text


ROUTE_DASHBOARD_URL = _clean_route_dashboard_url(os.environ.get("HUB_ROUTE_DASHBOARD_URL", ""))
if os.environ.get("HUB_ROUTE_DASHBOARD_URL", "").strip() and not ROUTE_DASHBOARD_URL:
    sys.stderr.write("[gyqd-web] 警告：HUB_ROUTE_DASHBOARD_URL 须为不含凭据的 http(s) 地址，已忽略\n")

if ROUTE_REPORT_SECRET and len(ROUTE_REPORT_SECRET) < CHAT_SECRET_MIN_LEN:
    sys.stderr.write("[gyqd-web] 警告：HUB_ROUTE_REPORT_SECRET 少于 {0} 个字符，已忽略，监控页不显示线路卡\n"
                     .format(CHAT_SECRET_MIN_LEN))


def route_report_enabled():
    return len(ROUTE_REPORT_SECRET) >= CHAT_SECRET_MIN_LEN


def _route_status_path():
    return Path(DATA_DIR) / "route_status.json"


def _route_text(value, limit):
    if not isinstance(value, str):
        raise ValueError("字段应为文本")
    text = _ROUTE_CTRL.sub("", value).strip()
    if len(text) > limit:
        raise ValueError("文本过长")
    return text


def _route_count(value, low=0):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= 100000:
        raise ValueError("计数不合法")
    return value


def _route_choice(value, allowed):
    if value not in allowed:
        raise ValueError("取值不合法")
    return value


def _route_time(value):
    """ISO 时间（带时区）；None 表示路由器那边也不知道。"""
    if value is None:
        return None
    text = _route_text(value, 40)
    if datetime.datetime.fromisoformat(text).tzinfo is None:
        raise ValueError("时间缺少时区")
    return text


def _route_hhmm(value):
    text = _route_text(value or "", 5)
    if text and not _ROUTE_HHMM.fullmatch(text):
        raise ValueError("时刻应为 HH:MM")
    return text


def _clean_route_region(raw):
    if not isinstance(raw, dict):
        raise ValueError("地区应为对象")
    key = _route_text(raw.get("key"), 8)
    if not _ROUTE_KEY.fullmatch(key):
        raise ValueError("地区代号不合法")
    takeover = raw.get("takeover")
    if takeover is not None:
        if not isinstance(takeover, dict):
            raise ValueError("接管记录应为对象")
        takeover = {"reason": _route_choice(takeover.get("reason"), ROUTE_REASONS),
                    "since": _route_hhmm(takeover.get("since"))}
    conns_raw = raw.get("conns")
    if not isinstance(conns_raw, dict):
        raise ValueError("连接计数应为对象")
    old_raw = raw.get("old")
    if not isinstance(old_raw, list) or len(old_raw) > 6:
        raise ValueError("旧连接列表不合法")
    old = []
    for item in old_raw:
        if not isinstance(item, dict):
            raise ValueError("旧连接应为对象")
        old.append({"path": _route_choice(item.get("path"), ROUTE_PATHS),
                    "count": _route_count(item.get("count"), 1),
                    "cause": _route_choice(item.get("cause"), ROUTE_CAUSES),
                    "since": _route_hhmm(item.get("since"))})
    delay = raw.get("delay")
    return {
        "key": key,
        "name": _route_text(raw.get("name"), 12) or key,
        "plan": _route_choice(raw.get("plan"), ROUTE_PATHS),
        "now": _route_choice(raw.get("now"), ROUTE_PATHS + ("unknown",)),
        "pin": _route_choice(raw.get("pin"), ROUTE_PINS),
        "takeover": takeover,
        "leaf": _route_text(raw.get("leaf") or "", 64),
        "delay": None if delay is None else _route_count(delay),
        "conns": {path: _route_count(conns_raw.get(path, 0)) for path in ROUTE_PATHS},
        "old": old,
    }


def clean_route_report(payload):
    """路由器报上来的快照 → 只含白名单字段的副本。任何一处不合格就整份不收（ValueError）。"""
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise ValueError("不认识的快照版本")
    regions = payload.get("regions")
    if not isinstance(regions, list) or not 1 <= len(regions) <= 8:
        raise ValueError("地区列表不合法")
    return {
        "v": 1,
        "at": _route_time(payload.get("at")),
        "mode": _route_choice(payload.get("mode"), ("day", "night")),
        "basis": _route_choice(payload.get("basis"), ROUTE_BASES),
        "changed_at": _route_time(payload.get("changed_at")),
        "next_switch": _route_text(payload.get("next_switch") or "", 16),
        "regions": [_clean_route_region(region) for region in regions],
    }


def read_route_status():
    try:
        data = json.loads(_route_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("report"), dict) else None


def _route_bearer_ok():
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(token.strip().encode("utf-8"),
                                                              ROUTE_REPORT_SECRET.encode("utf-8"))


@app.post("/api/route-status")
def api_route_status_report():
    """路由器上报快照。只认 Bearer 密钥，不看会话；私密模式放行这一个端点（见 _PRIVATE_OPEN_ENDPOINTS）。"""
    if not route_report_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    if not _route_bearer_ok():
        return jsonify({"ok": False, "error": "密钥不对"}), 403
    if (request.content_length or 0) > ROUTE_REPORT_MAX_BYTES:
        return jsonify({"ok": False, "error": "快照过大"}), 413
    try:
        report = clean_route_report(request.get_json(silent=True))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    text = json.dumps({"report": report, "received_at": int(time.time())}, ensure_ascii=False)
    with _route_lock:
        _write_text_atomic(_route_status_path(), text)
    return jsonify({"ok": True})


@app.get("/api/route-status")
def api_route_status():
    """监控页的线路卡：最近一份快照 + 本站收到它的时间（页面据此判断是不是断了）。"""
    guard = _guard_admin()
    if guard:
        return guard
    if not route_report_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    stored = read_route_status() or {}
    return jsonify({"ok": True, "report": stored.get("report"), "received_at": stored.get("received_at"),
                    "now": int(time.time()), "dashboard_url": ROUTE_DASHBOARD_URL})


@app.get("/vault/open")
def vault_open():
    """「笔记」标签页的框先打开这一页（本站自己的源），「新标签页打开」也是它。

    已解锁、且管理密码与密钥都合格：签一张 60 秒的一次性票据，渲染一个自动提交的表单，
    把票据 POST 给 <HUB_VAULT_URL>/auth/hub/sso——票据只在这一页的响应体里，不进任何地址，
    页面脚本也不经手。?to= 是登录后落在笔记的哪一页（只许对面站内的路径）。

    ?target= 是 Hub 笔记框的名字：本页这时在旁边一张看不见的小框里，表单提交进那张还空着的笔记框，
    登录这一跳就不在整页历史里留条目（只认 hub-vault-<序号>，别的一概当没有）。

    ?theme= 是 Hub 此刻的深浅色（dark / light），转给 WebObsidian（见 _vault_open_page）。

    GET 也不怕别的站拿它作文章：浏览器标明是别的站发起的（Sec-Fetch-Site: cross-site）直接拒绝；
    别的站就算把人引到这里，票据也只会被 POST 到配置好的 WebObsidian，登录的还是这个人自己，
    跨源的页面既读不到这一页，也嵌不了它。"""
    if not vault_embed_enabled():
        return jsonify({"ok": False, "error": "接口不存在"}), 404
    to = clean_vault_return(request.args.get("to"))
    theme = request.args.get("theme") or ""
    if request.headers.get("Sec-Fetch-Site", "").strip().lower() == "cross-site":
        return _vault_open_page("refused", 403, "只能从本站打开笔记。", theme=theme)
    if ADMIN_PASSWORD and not admin_ok():
        return _vault_open_page("locked", 401, "请先在 Bookmark Hub 里解锁，笔记会跟着登录。", theme=theme)
    blocker = vault_sso_blocker()
    issuer = request_public_origin()
    if not blocker and not issuer:
        blocker = "issuer_unknown"
    if blocker:
        return _vault_open_page("blocked", 403, _VAULT_SSO_HINTS.get(blocker, blocker), theme=theme)
    target = request.args.get("target") or ""
    target = target if _VAULT_FRAME_NAME.fullmatch(target) else ""
    return _vault_open_page("ok", 200, ticket=issue_vault_ticket(issuer, VAULT_URL), to=to, target=target,
                            theme=theme)


# =========================
# 路由：笔记（WebObsidian）
# =========================
#
# 三个接口都要管理权限，且只在部署配置了笔记服务时存在（否则 404）。
# 写入路径一律由后端自己拼，请求体里没有、也不会有「路径」这个参数。

def _guard_vault():
    guard = _guard_admin()
    if guard:
        return guard
    if not vault_enabled():
        return jsonify({"ok": False, "error": "没有配置笔记服务"}), 404
    return None


@app.post("/api/vault/capture")
def api_vault_capture():
    """速记进收件箱：追加到「收件箱/<今天>.md」。路径后端定，前端只给正文和来源。

    请求头 Idempotency-Key（可选）：这次提交的幂等键，原样转给 WebObsidian；同一把键的重试不会写成两条
    （见 clean_capture_key / capture_key_claim）。重复的那次回 deduped:true。
    """
    guard = _guard_vault()
    if guard:
        return guard
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    text = clean_chat_prompt(payload.get("text"))[:VAULT_CAPTURE_MAX]
    if not text:
        return jsonify({"ok": False, "error": "内容不能为空"}), 400
    source = str(payload.get("source") or "").strip().lower()
    path = vault_capture_note()
    if not path:
        return jsonify({"ok": False, "error": "收件箱配置不合法"}), 500
    block = vault_capture_block(text, source if source in _VAULT_SOURCES else "")
    key = clean_capture_key(request.headers.get("Idempotency-Key"))
    if not key:
        ok, err = vault_append(path, block)
        if not ok:
            return jsonify({"ok": False, "error": err}), 502
        return jsonify({"ok": True, "path": path, "url": vault_note_url(path)})
    path, done = capture_key_claim(key, path)
    if done:
        return jsonify({"ok": True, "path": path, "url": vault_note_url(path), "deduped": True})
    ok, err, deduped = vault_append_once(path, block, key)
    if not ok:
        return jsonify({"ok": False, "error": err}), 502
    capture_key_done(key)
    return jsonify({"ok": True, "path": path, "url": vault_note_url(path), "deduped": deduped})


@app.get("/api/vault/search")
def api_vault_search():
    """在 Vault 里搜笔记。只读，跨机一次约半秒——所以前端是「回车才搜」，不是边打边搜。"""
    guard = _guard_vault()
    if guard:
        return guard
    query = str(request.args.get("q") or "").strip()[:200]
    if not query:
        return jsonify({"ok": True, "hits": []})
    try:
        limit = int(request.args.get("limit") or VAULT_SEARCH_LIMIT)
    except (TypeError, ValueError):
        limit = VAULT_SEARCH_LIMIT
    limit = max(1, min(limit, VAULT_SEARCH_LIMIT))
    status, body = vault_call("GET", "/search", None, urlencode({"q": query, "limit": limit}))
    if not 200 <= status < 300:
        return jsonify({"ok": False, "error": _vault_error(status)}), 502
    hits = []
    raw_hits = body.get("hits") if isinstance(body.get("hits"), list) else []
    for hit in raw_hits[:limit]:
        if not isinstance(hit, dict):
            continue
        path = clean_vault_path(hit.get("path"))
        if not path:
            continue
        hits.append({
            "path": path,
            "title": str(hit.get("title") or path)[:200],
            "snippet": _vault_one_line(hit.get("snippet"))[:200],
            "url": vault_note_url(path),
        })
    return jsonify({"ok": True, "hits": hits})


# =========================
# 后台定时调度
# =========================

# 仅用来区分「本进程正在执行」与「上次中断」；轮次是否用掉的依据始终是磁盘上的 claim。
_active_schedule_claim = None


def _schedule_now():
    return datetime.datetime.now()


def _batch_state(schedule, today):
    claim = schedule.get("batch_claim")
    if not isinstance(claim, dict) or claim.get("day") != today:
        return ""
    return "running" if _active_schedule_claim and claim.get("id") == _active_schedule_claim else "unconfirmed"


def _today_dispatch(schedule, now):
    """只读说明，不登记轮次、不派发。没有明确资格就不告诉用户等自动补签。"""
    day = now.date().isoformat()
    state = _batch_state(schedule, day)
    if state == "running":
        return "running", "定时轮次正在执行，等待回执"
    if not schedule.get("enabled"):
        return "action", "未开启每日定时签到"
    if not (SCHEDULER_ENABLED and _sched_thread and _sched_thread.is_alive()):
        return "action", "后台调度未运行"
    at = str(schedule.get("time") or "").strip()
    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", at):
        return "unknown", "定时时刻不明确，请检查系统设置"
    if not state and schedule.get("last_run_date") != day:
        return "scheduled", "今日定时轮次尚未完成（服务器时间 " + at + "）"
    if SCHEDULE_RETRY_LIMIT <= 0:
        return "action", "自动补签已关闭"
    # 旧配置缺少轮次或出错时不推测；实际调度仍按 _due_batch 自己的规则判断。
    try:
        count = int(str(schedule["retry_count"]))
        last = float(schedule["last_attempt_ts"])
        if count < 0 or not math.isfinite(last) or last < 0:
            raise ValueError()
    except (KeyError, ValueError, TypeError, OverflowError):
        return "unknown", "补签轮次或时间无法确认，请核对运行记录"
    if count >= SCHEDULE_RETRY_LIMIT:
        return "action", "今日自动补签次数已用完"
    # 跨日后旧轮次不再派发；时钟回拨时调度器不等待未来的时间戳。
    midnight = datetime.datetime.combine(now.date() + datetime.timedelta(days=1), datetime.time()).timestamp()
    if 0 < last <= now.timestamp() and last + SCHEDULE_RETRY_DELAY_MIN * 60 >= midnight:
        return "action", "补签间隔跨过服务器零点，今天不再补签"
    if state == "unconfirmed":
        return "unconfirmed", "上一轮中断，稍后会先查是否已签、再补签（今日剩余 {0} 次）".format(SCHEDULE_RETRY_LIMIT - count)
    return "retry", "等待自动补签（今日剩余 {0} 次）".format(SCHEDULE_RETRY_LIMIT - count)


def _due_batch(store, kind, now):
    """执行资格：每次用同一时间点核对日期、时刻、轮次、补签间隔与最新账户。"""
    schedule = store.get("schedule") or {}
    if not schedule.get("enabled"):
        return None
    day = now.date().isoformat()
    # 上一轮中断、没有收尾回执：不重跑整个主轮次，交给补签接手（同样受间隔和次数限制）。
    # 逐账户签到前都会先查「今天是否已签」（gyqd.run_one），已经送达的只会得到「跳过」，不会重复签。
    state = _batch_state(schedule, day)
    if state == "running" or (state and kind == "scheduled"):
        return None
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(schedule.get("time") or "").strip())
    if not match or (now.hour, now.minute) < tuple(map(int, match.groups())):
        return None
    if kind == "scheduled":
        if schedule.get("last_run_date") == day:
            return None
        configs = [cfg for cfg in store["configs"] if cfg.get("enabled", True)]
        # 没有启用账户时不调用签到服务；原本依赖每日联动取数的看板仍可刷新。
        if not configs and not any(b.get("fields") for b in store.get("bookmarks") or []):
            return None
        return day, 0, configs

    if (schedule.get("last_run_date") != day and not state) or SCHEDULE_RETRY_LIMIT <= 0:
        return None
    try:
        attempts = int(schedule.get("retry_count") or 0)
        last_ts = float(schedule.get("last_attempt_ts") or 0)
    except (TypeError, ValueError):
        return None  # 计数 / 时间损坏时不猜测可用的次数
    if attempts < 0 or attempts >= SCHEDULE_RETRY_LIMIT:
        return None
    if last_ts and 0 <= now.timestamp() - last_ts < SCHEDULE_RETRY_DELAY_MIN * 60:
        return None
    pending = pending_configs(store, today=day)
    return (day, attempts + 1, pending) if pending else None


def _claim_batch(kind, candidate):
    # _run_lock 已持有。配置锁只覆盖重新判定与占位这一小段；绝不持它打网络。
    with _store_lock:
        store = read_store()
        now = _schedule_now()
        batch = _due_batch(store, kind, now)
        if not batch or batch[:2] != candidate[:2]:
            return None
        day, attempt, configs = batch
        claim = {"id": secrets.token_hex(12), "day": day, "kind": kind, "attempt": attempt}
        store["schedule"].update(batch_claim=claim, retry_count=attempt, last_attempt_ts=now.timestamp())
        write_store(store)
        # 常规配置写入对不支持目录 fsync 的文件系统尽力而为；自动派发宁可不跑。
        fd = os.open(str(Path(CONFIG_FILE).parent), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return store, configs, claim


def _finish_batch(claim):
    with _store_lock:
        store = read_store()
        schedule = store["schedule"]
        if schedule.get("batch_claim") != claim:
            raise RuntimeError("调度占位已改变，不能覆盖最新配置")
        now = _schedule_now()
        # 补签接手了中断的主轮次时，也要把今天记成已跑，否则主轮次会再来一遍。
        if claim["kind"] == "scheduled" or schedule.get("last_run_date") != claim["day"]:
            schedule.update(last_run_date=claim["day"], last_run_time=now.strftime("%Y-%m-%d %H:%M:%S"))
        schedule["last_attempt_ts"] = now.timestamp()
        del schedule["batch_claim"]
        write_store(store)


def _scheduled_batch_tick(kind):
    global _active_schedule_claim
    try:
        candidate = _due_batch(read_store(), kind, _schedule_now())
    except RuntimeError:
        return
    if not candidate:
        return
    with _run_lock:
        try:
            claimed = _claim_batch(kind, candidate)
        except (OSError, RuntimeError):
            app.logger.error("调度占位未能确认落盘，未派发本轮签到")
            record_history(kind, error="调度占位未能确认落盘，本轮未派发。请检查数据目录。")
            return
        if not claimed:
            return
        store, configs, claim = claimed
        _active_schedule_claim = claim["id"]
        try:
            if configs:
                results = run_checkin(configs, store["proxy_url"])
                if len(results) != len(configs) or any(
                        r.get("status") not in ("signed", "skipped", "failed", "disabled") for r in results):
                    raise RuntimeError("没有收到完整的逐账户结果")
                record_history(kind, results)
                record_outcomes(configs, results)
                # 指标写入原是尽力而为；补签靠它排除已成功的账户。没写进去就不算收尾，留给补签核实。
                metrics = read_metrics()
                valid_days = {claim["day"], _schedule_now().date().isoformat()}  # 执行可能跨午夜
                if any((metrics.get(metrics_key(cfg)) or {}).get("last_checkin_date") not in valid_days
                       for cfg, result in zip(configs, results) if result["status"] in ("signed", "skipped")):
                    raise RuntimeError("成功账户的签到日期没有落盘")
            _finish_batch(claim)
        except Exception as exc:  # noqa: BLE001 - 部分结果或收尾失败：保留占位，由补签接手（次数已在占位时记下）。
            app.logger.warning("调度轮次未获完整回执，等待补签核实")
            record_history(kind, error="本轮结果待核实：{0}".format(public_error(exc)))
            return
        finally:
            _active_schedule_claim = None

        # 附带的看板取数不是签到回执的一部分；其成败绝不影响今天是否已派发。
        if kind == "scheduled":
            snapshots = refresh_all_bookmarks(store)
            if snapshots and not persist_field_snapshots(snapshots):
                app.logger.warning("定时签到已结束，但看板快照未保存")


def _scheduler_tick():
    _scheduled_batch_tick("scheduled")


def pending_configs(store, metrics=None, today=None):
    """今天还没签到成功的启用配置。

    判据用指标快照里的 last_checkin_date，而不是上一轮的 results 数组——
    快照按 base_url|user_id 索引，配置增删改排序都不会错位，当天晚些时候
    新加的配置也会被自然带上。

    metrics 可由调用方传入，避免同一次请求里重复读盘。
    """
    if metrics is None:
        metrics = read_metrics()
    today = today or _today_str()
    pending = []
    for cfg in store.get("configs") or []:
        if not cfg.get("enabled", True):
            continue
        snap = metrics.get(metrics_key(cfg)) or {}
        if snap.get("last_checkin_date") != today:
            pending.append(cfg)
    return pending


def _retry_tick():
    _scheduled_batch_tick("retry")


def _refresh_tick():
    """按设定间隔刷新站点看板的全部接口字段，让余额 / 到期时间不必手点也保持新鲜。

    与定时签到相互独立：签到一天一次，刷新按分钟级间隔。上一轮还没跑完就跳过本轮
    （站点慢的时候不堆叠请求）。
    """
    try:
        store = read_store()
    except RuntimeError:
        return
    cfg = store.get("refresh") or {}
    if not cfg.get("enabled"):
        return
    if not any(b.get("fields") for b in store.get("bookmarks") or []):
        return
    interval = int(cfg.get("interval_minutes") or DEFAULT_REFRESH_INTERVAL) * 60
    last = float(cfg.get("last_run_ts") or 0)
    now = time.time()
    # last 为 0（从未跑过 / 刚开启）时立刻跑一次，让用户马上看到效果。
    # 时钟回拨会让 now - last 变负数，同样当作「该跑了」。
    if last and 0 <= now - last < interval:
        return
    if not _refresh_lock.acquire(False):
        return  # 上一轮还在跑
    try:
        persist_field_snapshots(refresh_all_bookmarks(store), refresh_run=True)
    finally:
        _refresh_lock.release()


def _scheduler_loop():
    while True:
        for tick in (_scheduler_tick, _retry_tick, _refresh_tick, hub_library.tick):
            try:
                tick()
            except Exception:  # noqa: BLE001 - 调度线程必须长存。
                pass
        time.sleep(30)


def start_scheduler():
    global _sched_thread
    if not SCHEDULER_ENABLED or _sched_thread is not None:
        return
    _sched_thread = threading.Thread(target=_scheduler_loop, name="gyqd-scheduler", daemon=True)
    _sched_thread.start()


# 收藏库的扩展（稍后看、回收站、体检、订阅……）在自己的模块里，这里把路由、备份和调度接上。
hub_library.install(sys.modules[__name__])
# 模块导入即启动调度（gunicorn 单 worker 下仅启动一次）。
start_scheduler()
# 「AI 聊天」的启动握手：后台线程，不阻塞启动，失败也只是记一笔。
start_chat_handshake()
# 笔记服务：启动时只说一句配没配，不发任何请求。
log_vault_state()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5525")))
