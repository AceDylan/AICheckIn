# -*- coding: utf-8 -*-
"""收藏库的扩展：稍后看、正文存档、回收站、备注、批量整理、标签管理、书签导入导出、体检、在线监测、订阅。

app.py 末尾调一次 install()，把路由、调度和备份挂上去；app 里的东西一律通过 core.xxx 现取
（测试会把 DATA_DIR、抓取函数换掉，提前绑住就换不动了）。

为什么不写进 config.json：旧版本读 config.json 只留认识的键，退回旧版再存一次就把新数据丢了。
所以新数据全在自己的文件里，旧版本看不见也碰不到：
- data/library.json   稍后看、回收站、备注 / 备用地址、搜索直达、归类规则、订阅地址、在线监测名单（要紧，有备份）
- data/pages/<id>.json 存下来的正文（一条一个文件）
- data/uptime.json    在线监测的结果      ┐ 可以随时删，会重新生成
- data/feeds.json     订阅取回来的条目    ┘

锁的顺序固定：先 core._store_lock（config.json），后 _lock（library.json），不许反过来。
"""
import datetime
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from flask import jsonify, request

import hub_text

core = None
_lock = threading.RLock()

LATER_MAX = 500
TRASH_MAX = 500
TRASH_DAYS = 30
NOTE_MAX = 2000
KEYWORD_MAX = 40
RULE_MAX = 60
FEED_MAX = 30
WATCH_MAX = 30
PAGE_MAX = 800

_KEYWORD_RE = re.compile(r"^[^\s#%\-][^\s%]{0,11}$")
_RULE_MATCH_RE = re.compile(r"^(?:\*\.)?[^\s/?#:@]+(?::\d{1,5})?(?:/[^\s?#]*)?$")

# 搜索直达自带的几条。短词都挑平时不会打在搜索框开头的，免得抢了正常搜索（所以没有 npm、docker、wiki）。
DEFAULT_KEYWORDS = (
    {"key": "gh", "name": "GitHub", "url": "https://github.com/search?type=repositories&q=%s"},
    {"key": "bili", "name": "哔哩哔哩", "url": "https://search.bilibili.com/all?keyword=%s"},
    {"key": "zhihu", "name": "知乎", "url": "https://www.zhihu.com/search?type=content&q=%s"},
    {"key": "yt", "name": "YouTube", "url": "https://www.youtube.com/results?search_query=%s"},
    {"key": "dh", "name": "Docker Hub", "url": "https://hub.docker.com/search?q=%s"},
    {"key": "pypi", "name": "PyPI", "url": "https://pypi.org/search/?q=%s"},
    {"key": "npmjs", "name": "npm 包", "url": "https://www.npmjs.com/search?q=%s"},
    {"key": "mdn", "name": "MDN", "url": "https://developer.mozilla.org/zh-CN/search?q=%s"},
    {"key": "wk", "name": "维基百科", "url": "https://zh.wikipedia.org/w/index.php?search=%s"},
)


# ---------------------------------------------------------------------------
# library.json
# ---------------------------------------------------------------------------

def _data(name):
    return Path(core.DATA_DIR) / name          # 每次现取：测试会把它重定向到逐用例的临时目录


def _path():
    return _data("library.json")


def _stamp(value):
    text = str(value or "").strip()
    return text if core._STAMP_RE.match(text) else ""


def _id_ok(value):
    return isinstance(value, str) and bool(core._LINK_ID_RE.match(value))


def _coerce_url(value):
    try:
        return core._clean_link_url(value)
    except ValueError:
        return ""


def _coerce_note(value):
    text = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text).strip()[:NOTE_MAX]


def _coerce_list(raw, limit, make):
    out, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        made = make(item) if isinstance(item, dict) else None
        if made is None or made.get("id", made.get("key")) in seen:
            continue
        seen.add(made.get("id", made.get("key")))
        out.append(made)
        if len(out) >= limit:
            break
    return out


def _coerce_later(item):
    url = _coerce_url(item.get("url"))
    if not url or not _id_ok(item.get("id")):
        return None
    return {"id": item["id"], "url": url, "title": core._squash_text(item.get("title"), 200), "desc": core._squash_text(item.get("desc"), 160),
            "added_at": _stamp(item.get("added_at")), "read_at": _stamp(item.get("read_at")),
            "minutes": item["minutes"] if isinstance(item.get("minutes"), int) and 0 < item["minutes"] < 10000 else 0}


def _coerce_trash(item):
    group = item.get("group") if isinstance(item.get("group"), dict) else {}
    kind = "group" if item.get("kind") == "group" else "link"
    # 走和 config.json 一样的宽松规整：里面的链接保证还能原样放回去。
    cleaned = core._coerce_link_group(dict(group, links=item.get("links")), ())
    if not _id_ok(item.get("id")) or (kind == "link" and not cleaned["links"]):
        return None
    pos = item.get("pos")
    return {"id": item["id"], "kind": kind, "at": _stamp(item.get("at")) or core._now_str(),
            "pos": pos if isinstance(pos, int) and 0 <= pos <= 10000 else 0,
            "group": {k: cleaned[k] for k in ("id", "name", "icon", "color", "desc")}, "links": cleaned["links"]}


def _coerce_extra(item):
    out = {"note": _coerce_note(item.get("note")), "alt_url": _coerce_url(item.get("alt_url"))}
    return {k: v for k, v in out.items() if v}


def _coerce_keyword(item):
    key, url = str(item.get("key") or "").strip().lower(), _coerce_url(item.get("url"))
    if not _KEYWORD_RE.match(key) or key == "待办" or "%s" not in url:
        return None
    return {"key": key, "name": core._squash_text(item.get("name"), 20) or key, "url": url}


def _coerce_rule(item):
    match = str(item.get("match") or "").strip().lower()
    match = re.sub(r"^https?://", "", match)
    match = re.sub(r"^www\.", "", match).rstrip("/")
    if not _RULE_MATCH_RE.match(match) or len(match) > 200:
        return None
    tags = [str(t).strip()[:20] for t in item.get("tags") or [] if str(t).strip()] if isinstance(item.get("tags"), list) else []
    group = item.get("group") if _id_ok(item.get("group")) else ""
    if not group and not tags:
        return None
    return {"id": item["id"] if _id_ok(item.get("id")) else core._gen_link_id(), "match": match, "group": group, "tags": tags[:core.MAX_LINK_TAGS]}


def _coerce_feed(item):
    url = _coerce_url(item.get("url"))
    if not url or not _id_ok(item.get("id")):
        return None
    return {"id": item["id"], "url": url, "title": core._squash_text(item.get("title"), 60) or (urlparse(url).hostname or url),
            "site": _coerce_url(item.get("site"))}


def _coerce(raw):
    """读取路径的宽松规整：不抛错，坏掉的条目丢弃。"""
    raw = raw if isinstance(raw, dict) else {}
    extras = {}
    for lid, item in (raw.get("extras") if isinstance(raw.get("extras"), dict) else {}).items():
        cleaned = _coerce_extra(item) if isinstance(item, dict) and _id_ok(lid) else {}
        if cleaned:
            extras[lid] = cleaned
    watch = []
    for lid in raw.get("watch") if isinstance(raw.get("watch"), list) else []:
        if _id_ok(lid) and lid not in watch:
            watch.append(lid)
    return {
        "later": _coerce_list(raw.get("later"), LATER_MAX, _coerce_later),
        "trash": _coerce_list(raw.get("trash"), TRASH_MAX, _coerce_trash),
        "extras": extras,
        # None = 没动过，用自带的那几条；[] = 自己删光了。
        "keywords": _coerce_list(raw.get("keywords"), KEYWORD_MAX, _coerce_keyword) if isinstance(raw.get("keywords"), list) else None,
        "rules": _coerce_list(raw.get("rules"), RULE_MAX, _coerce_rule),
        "feeds": _coerce_list(raw.get("feeds"), FEED_MAX, _coerce_feed),
        "watch": watch[:WATCH_MAX],
    }


def read_library():
    path = _path()
    if not path.is_file():
        return _coerce({})
    try:
        return _coerce(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, OSError) as exc:
        raise RuntimeError("读取稍后看与整理数据失败：{0}".format(exc))


def mutate(change):
    """锁内「读 → 改 → 写」。change(lib) 就地修改，可抛 ValueError / LookupError；返回写入后的整份数据。"""
    with _lock:
        lib = read_library()
        change(lib)
        _drop_expired_trash(lib)
        path = _path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            core._backup_before_write(path)
            core._write_text_atomic(path, json.dumps(lib, ensure_ascii=False, indent=2))
        except OSError as exc:
            raise RuntimeError("稍后看与整理数据写入失败（请检查数据目录是否可写）：{0}".format(exc))
        return lib


def _read_cache(name):
    """uptime.json / feeds.json：丢了能重新生成，读坏就当空的。"""
    try:
        raw = json.loads(_data(name).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (ValueError, OSError):
        return {}


def _write_cache(name, data):
    path = _data(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        core._write_text_atomic(path, json.dumps(data, ensure_ascii=False))
    except OSError:
        pass


def public_state():
    """给页面的整份状态。只在已解锁时调用：备注、稍后看都是私人内容。"""
    lib = read_library()
    texts = _page_ids()
    return {
        "locked": False, "error": "",
        "later": [dict(i, has_text=i["id"] in texts) for i in lib["later"]],
        "extras": lib["extras"], "texts": sorted(texts - {i["id"] for i in lib["later"]}),
        "trash_count": len(lib["trash"]),
        "keywords": effective_keywords(lib), "keywords_default": lib["keywords"] is None,
        "rules": lib["rules"],
        "feeds": lib["feeds"],
        "watch": watch_summary(lib),
        "background": bool(core.SCHEDULER_ENABLED),
    }


def state_for_page(unlocked):
    """/api/configs 里的 library 一项：没解锁只说一句「锁着」，条数都不给；读坏了只影响这几个功能。"""
    if not unlocked:
        return {"locked": True}
    try:
        return public_state()
    except RuntimeError as exc:
        return {"locked": False, "error": str(exc)}


def knows_origin(origin):
    """稍后看和订阅里出现过的站点：管理员看这两处列表时要图标。"""
    try:
        lib = read_library()
    except RuntimeError:
        return False
    urls = [i["url"] for i in lib["later"]] + [f["site"] or f["url"] for f in lib["feeds"]]
    return any(core.favicon_origin(url) == origin for url in urls)


def effective_keywords(lib):
    return [dict(k) for k in DEFAULT_KEYWORDS] if lib["keywords"] is None else lib["keywords"]


# ---------------------------------------------------------------------------
# 接口骨架
# ---------------------------------------------------------------------------

def _fail(exc):
    code = 400 if isinstance(exc, ValueError) else 404 if isinstance(exc, LookupError) else 500
    return jsonify({"ok": False, "error": str(exc).strip("'\"")}), code


def _reply(store=None, **extra):
    body = {"ok": True, "library": state_for_page(True)}
    if store is not None:
        body["link_groups"] = core.public_link_groups(store["link_groups"])
    body.update(extra)
    return jsonify(body)


def _admin(view):
    """管理接口：先鉴权，再把 ValueError / LookupError / RuntimeError 换成 400 / 404 / 500。"""
    def wrapped(*args, **kwargs):
        guard = core._guard_admin()
        if guard:
            return guard
        try:
            return view(*args, **kwargs)
        except (ValueError, LookupError, RuntimeError) as exc:
            return _fail(exc)
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def _body():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def _all_links(store):
    for group in store["link_groups"]:
        for link in group["links"]:
            yield group, link


def _link_by_id(store, lid):
    for group, link in _all_links(store):
        if link["id"] == lid:
            return group, link
    raise LookupError("这条网址已不存在，请刷新")


def _proxy():
    try:
        return str(core.read_store().get("proxy_url") or "")
    except RuntimeError:
        return ""


# ---------------------------------------------------------------------------
# 出站抓取：沿用 app.py 的抓取函数（只许 http(s)、限时、限量、走全局代理），这里再加一条
# 「公网地址不许把我们带进内网」：跳转到内网 / 本机地址的，内容不要。
# 自己填的内网地址照常能抓（那是自建服务）。
# ---------------------------------------------------------------------------

FETCH_TIMEOUT = 12
PAGE_FETCH_BYTES = 3 * 1024 * 1024
FEED_FETCH_BYTES = 2 * 1024 * 1024


def _is_local_host(url):
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "") or host.endswith((".local", ".internal", ".lan", ".home.arpa")) or core._from_local_proxy(host) or _link_local(host)


def _link_local(host):
    try:
        ip = core.ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_link_local or ip.is_reserved or ip.is_unspecified


def _leads_inside(url, target):
    """公网页面指到（跳转到、声明成）内网 / 本机的地址。"""
    return _is_local_host(target) and not _is_local_host(url)


def fetch(url, max_bytes, truncate=False, timeout=FETCH_TIMEOUT):
    data, ctype, final, status = core._favicon_http_get(url, _proxy(), timeout, max_bytes, truncate=truncate)
    final = final or url
    if data and final != url and _leads_inside(url, final):
        return None, "", final, 0
    return data, (ctype or "").lower(), final, status


# ---------------------------------------------------------------------------
# 正文存档
# ---------------------------------------------------------------------------

def _pages_dir():
    return _data("pages")


def _page_path(pid):
    if not _id_ok(pid):
        raise LookupError("标识无效")
    return _pages_dir() / (pid + ".json")


def _page_ids():
    try:
        return {name[:-5] for name in os.listdir(str(_pages_dir())) if name.endswith(".json") and _id_ok(name[:-5])}
    except OSError:
        return set()


def read_page(pid):
    try:
        raw = json.loads(_page_path(pid).read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return raw if isinstance(raw, dict) and isinstance(raw.get("blocks"), list) else None


def _drop_page(pid):
    try:
        _page_path(pid).unlink()
    except (OSError, LookupError):
        pass


def _move_page(old, new):
    try:
        os.replace(str(_page_path(old)), str(_page_path(new)))
    except (OSError, LookupError):
        pass


def _page_source(pid):
    """标识 → 网址：先看稍后看，再看收藏。"""
    for item in read_library()["later"]:
        if item["id"] == pid:
            return item["url"]
    return _link_by_id(core.read_store(), pid)[1]["url"]


def capture_page(pid, url):
    """抓网页、提正文、存成纯文字。返回存下的内容；读不到时抛 ValueError，原来存过的不动。"""
    if len(_page_ids() - {pid}) >= PAGE_MAX:
        raise ValueError("存下的正文已达上限（{0} 篇），先删掉一些已读的".format(PAGE_MAX))
    data, ctype, final, status = fetch(url, PAGE_FETCH_BYTES, truncate=True)
    if not data:
        raise ValueError("网页打不开（HTTP {0}）".format(status) if status else "网页打不开，可能是网络不通")
    if ctype and "html" not in ctype and "xml" not in ctype:
        raise ValueError("这不是网页，没有正文可读（{0}）".format(ctype[:40]))
    found = hub_text.extract_article(core._decode_page_piece(data, data, ctype), final)
    if not found:
        raise ValueError("没读到正文：可能要登录，或者内容要靠脚本加载")
    page = dict(found, id=pid, url=url, saved_at=core._now_str())
    path = _page_path(pid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        core._write_text_atomic(path, json.dumps(page, ensure_ascii=False))
    except OSError as exc:
        raise RuntimeError("正文保存失败：{0}".format(exc))
    return page


_capture_pool = None


def _submit(job, *args):
    """后台跑，最多两条同时抓。测试把它换成当场执行。"""
    global _capture_pool
    if _capture_pool is None:
        _capture_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hub-capture")
    _capture_pool.submit(job, *args)


def _capture_later(pid):
    """新加的「稍后看」：顺手补标题、存正文。失败不提示——没有正文照样能点开原网页看。"""
    try:
        item = next((i for i in read_library()["later"] if i["id"] == pid), None)
        if not item:
            return
        title, desc, page = "", "", None
        try:
            page = capture_page(pid, item["url"])
            title = page["title"]
        except ValueError:
            data, ctype, _final, _status = fetch(item["url"], core.LINK_TITLE_MAX_BYTES, truncate=True, timeout=core.FAVICON_TIMEOUT)
            if data and (not ctype or "html" in ctype):
                title, desc = core.page_title_from_html(data, ctype), core.page_desc_from_html(data, ctype)

        def change(lib):
            fresh = next((i for i in lib["later"] if i["id"] == pid), None)
            if fresh is None:                  # 抓的工夫里被删了
                _drop_page(pid)
                raise LookupError()
            fresh["title"] = fresh["title"] or core._squash_text(title, 200)
            fresh["desc"] = fresh["desc"] or core._squash_text(desc, 160)
            fresh["minutes"] = page["minutes"] if page else fresh["minutes"]
        if title or desc or page:
            mutate(change)
    except (LookupError, RuntimeError):
        pass


# ---------------------------------------------------------------------------
# 稍后看
# ---------------------------------------------------------------------------

def _find(items, iid, what):
    for item in items:
        if item["id"] == iid:
            return item
    raise LookupError(what + "已不存在，请刷新")


@_admin
def api_later_add():
    """{url, title?}。已经在单子里的挪到最前、标回未读，不重复加。"""
    body = _body()
    url = core.strip_tracking(core._clean_link_url(body.get("url")))
    title = core._squash_text(body.get("title"), 200)
    key = core.link_dedupe_key(url)
    result = {}

    def change(lib):
        old = next((i for i in lib["later"] if core.link_dedupe_key(i["url"]) == key), None)
        if old:
            lib["later"].remove(old)
            old.update(read_at="", added_at=core._now_str(), title=old["title"] or title)
            lib["later"].insert(0, old)
            result.update(id=old["id"], again=True)
            return
        if len(lib["later"]) >= LATER_MAX:
            raise ValueError("「稍后看」最多 {0} 条，先清掉一些已读的".format(LATER_MAX))
        item = {"id": core._gen_link_id({i["id"] for i in lib["later"]}), "url": url, "title": title, "desc": "",
                "added_at": core._now_str(), "read_at": "", "minutes": 0}
        lib["later"].insert(0, item)
        result.update(id=item["id"], again=False)
    mutate(change)
    if not result["again"] or result["id"] not in _page_ids():
        _submit(_capture_later, result["id"])
    return _reply(id=result["id"], again=result["again"])


@_admin
def api_later_update(iid):
    body = _body()

    def change(lib):
        item = _find(lib["later"], iid, "这一条")
        if "read" in body:
            item["read_at"] = (item["read_at"] or core._now_str()) if body["read"] is True else ""
        if "title" in body:
            item["title"] = core._clean_text(body["title"], 200, "标题")
    mutate(change)
    return _reply()


@_admin
def api_later_delete(iid):
    """?kept=<网址 id>：已经收进分组了，存下的正文跟过去；不带就连正文一起删。"""
    kept = request.args.get("kept") or ""

    def change(lib):
        lib["later"].remove(_find(lib["later"], iid, "这一条"))
    mutate(change)
    if kept and _id_ok(kept):
        _move_page(iid, kept)
    else:
        _drop_page(iid)
    return _reply()


@_admin
def api_later_clear():
    """清掉所有已读的。"""
    gone = []

    def change(lib):
        gone.extend(i["id"] for i in lib["later"] if i["read_at"])
        lib["later"] = [i for i in lib["later"] if not i["read_at"]]
    mutate(change)
    for pid in gone:
        _drop_page(pid)
    return _reply(removed=len(gone))


@_admin
def api_page_get(pid):
    page = read_page(pid)
    if page is None:
        return jsonify({"ok": False, "missing": True, "error": "还没有存过正文"}), 404
    return jsonify({"ok": True, "page": page})


@_admin
def api_page_capture(pid):
    return _reply(page=capture_page(pid, _page_source(pid)))


@_admin
def api_page_delete(pid):
    _drop_page(pid)
    return _reply()


_SEARCH_LIMIT = 30


@_admin
def api_page_search():
    """在存下来的正文里找：几个词都出现才算，回最前面那个词附近的一小段。"""
    words = [w for w in str(request.args.get("q") or "").lower().split() if w][:6]
    if not words or len("".join(words)) < 2:
        return jsonify({"ok": True, "hits": []})
    hits = []
    for pid in sorted(_page_ids()):
        page = read_page(pid)
        if not page:
            continue
        text = " ".join(str(b.get("x") or "") for b in page["blocks"] if isinstance(b, dict)).replace("\n", " ")
        low = text.lower()
        spots = [low.find(w) for w in words]
        if min(spots) < 0:
            continue
        at = max(0, min(spots) - 24)
        hits.append({"id": pid, "title": page.get("title") or "", "url": page.get("url") or "", "count": low.count(words[0]),
                     "snippet": ("…" if at else "") + text[at:at + 110].strip() + "…"})
    hits.sort(key=lambda h: -h["count"])
    return jsonify({"ok": True, "hits": hits[:_SEARCH_LIMIT]})


# ---------------------------------------------------------------------------
# 回收站
# ---------------------------------------------------------------------------

def _drop_expired_trash(lib):
    oldest = (datetime.datetime.now() - datetime.timedelta(days=TRASH_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    keep = [t for t in lib["trash"] if t["at"] >= oldest][:TRASH_MAX]
    for gone in lib["trash"]:
        if gone not in keep:
            _forget_links(lib, gone["links"])
    lib["trash"] = keep


def _forget_links(lib, links):
    """网址彻底没了：备注、监测名单、存下的正文跟着走。"""
    try:                       # 配置恢复 / 导入会让删掉的网址带着原 id 回来：回收站里那份过期了，也不能动它正在用的备注
        alive = {link["id"] for _, link in _all_links(core.read_store())}
    except RuntimeError:       # 分不清还在不在，就都留着
        return
    for link in links:
        if link["id"] in alive:
            continue
        lib["extras"].pop(link["id"], None)
        if link["id"] in lib["watch"]:
            lib["watch"].remove(link["id"])
        _drop_page(link["id"])


def put_in_trash(kind, group, links, positions=None):
    """删除前先放进回收站；放不进去就抛 RuntimeError，由调用方告诉用户「没有删除」。返回条目 id 列表。"""
    meta = {k: group.get(k, "") for k in ("id", "name", "icon", "color", "desc")}
    now, ids = core._now_str(), []

    def change(lib):
        taken = {t["id"] for t in lib["trash"]}
        batches = [list(links)] if kind == "group" else [[l] for l in links]
        for n, batch in enumerate(batches):
            entry = {"id": core._gen_link_id(taken), "kind": kind, "at": now, "pos": (positions or [0] * len(batches))[n], "group": meta, "links": batch}
            taken.add(entry["id"])
            ids.append(entry["id"])
            lib["trash"].insert(0, entry)
    mutate(change)
    return ids


def take_out_of_trash(ids):
    """删除没成功：把刚放进去的撤回来。"""
    try:
        mutate(lambda lib: lib.update(trash=[t for t in lib["trash"] if t["id"] not in ids]))
    except RuntimeError:
        pass


def _trash_view(entry):
    return {"id": entry["id"], "kind": entry["kind"], "at": entry["at"], "group": entry["group"],
            "links": [{"id": l["id"], "name": l["name"], "url": l["url"]} for l in entry["links"]]}


@_admin
def api_trash_list():
    return jsonify({"ok": True, "days": TRASH_DAYS, "trash": [_trash_view(t) for t in read_library()["trash"]]})


@_admin
def api_trash_restore():
    """{ids:[…]}。网址回原来的分组、原来的位置；分组也没了就照原样重建一个。"""
    ids = _body().get("ids")
    if not isinstance(ids, list) or not ids:
        raise ValueError("没有选中要恢复的内容")
    placed = []
    with core._store_lock:
        store = core.read_store()
        lib = read_library()
        entries = [t for t in lib["trash"] if t["id"] in ids]
        if not entries:
            raise LookupError("回收站里已经没有这一条了，请刷新")
        # 位置小的先放：一批删掉的几条按原来的次序插回去。
        for entry in sorted(entries, key=lambda t: t["pos"]):
            _, group = core._find_group(store, entry["group"]["id"])
            if group is None:
                # 分组改过 id 的可能性没有，但同名分组（自己又建了一个）更可能是想要的去处。
                group = next((g for g in store["link_groups"] if entry["kind"] == "link" and g["name"] == entry["group"]["name"]), None)
            if group is None:
                if len(store["link_groups"]) >= core.MAX_LINK_GROUPS:
                    raise ValueError("分组数量已达上限（{0}），先删掉一个再恢复".format(core.MAX_LINK_GROUPS))
                group = dict(entry["group"], links=[])
                store["link_groups"].insert(min(entry["pos"], len(store["link_groups"])) if entry["kind"] == "group" else len(store["link_groups"]), group)
            if len(group["links"]) + len(entry["links"]) > core.MAX_LINKS_PER_GROUP:
                raise ValueError("「{0}」放不下了（最多 {1} 条）".format(group["name"], core.MAX_LINKS_PER_GROUP))
            have = {l["id"] for l in group["links"]}
            for offset, link in enumerate(entry["links"]):
                if link["id"] in have:
                    link = dict(link, id=core._gen_link_id(have))
                have.add(link["id"])
                at = len(group["links"]) if entry["kind"] == "group" else min(entry["pos"] + offset, len(group["links"]))
                group["links"].insert(at, link)
            placed.append({"kind": entry["kind"], "group_id": group["id"], "group": group["name"], "links": [l["id"] for l in entry["links"]]})
        core.write_store(store)
        done = {t["id"] for t in entries}
        mutate(lambda fresh: fresh.update(trash=[t for t in fresh["trash"] if t["id"] not in done]))
    return _reply(store, restored=placed)


@_admin
def api_trash_purge():
    """{ids:[…]} 彻底删这几条；{all:true} 清空。"""
    body = _body()
    ids = body.get("ids") if isinstance(body.get("ids"), list) else []
    if body.get("all") is not True and not ids:
        raise ValueError("没有选中要删除的内容")

    def change(lib):
        gone = [t for t in lib["trash"] if body.get("all") is True or t["id"] in ids]
        lib["trash"] = [t for t in lib["trash"] if t not in gone]
        for entry in gone:
            _forget_links(lib, entry["links"])
    mutate(change)
    return _reply()


# ---------------------------------------------------------------------------
# 批量整理
# ---------------------------------------------------------------------------

def _picked(store, items):
    if not isinstance(items, list) or not items:
        raise ValueError("没有选中网址")
    found, seen = [], set()
    for item in items:
        gid, lid = (item.get("group"), item.get("id")) if isinstance(item, dict) else (None, None)
        if (gid, lid) in seen:
            continue
        seen.add((gid, lid))
        _, group = core._find_group(store, gid)
        at, link = core._find_link(group, lid) if group else (-1, None)
        if link is None:
            raise LookupError("选中的网址里有已经移走或删掉的，请刷新后重新选")
        found.append((group, link, at))
    return found


def _delete_links(store, picked):
    """删除一批网址：先进回收站，再从 store 里拿掉。返回回收站条目 id。调用方负责写盘与失败时撤回。"""
    ids = []
    for gid in dict.fromkeys(g["id"] for g, _, _ in picked):
        mine = sorted(((at, l) for g, l, at in picked if g["id"] == gid), key=lambda pair: pair[0])
        group = core._find_group(store, gid)[1]
        ids += put_in_trash("link", group, [l for _, l in mine], [at for at, _ in mine])
        gone = {l["id"] for _, l in mine}
        group["links"] = [l for l in group["links"] if l["id"] not in gone]
    return ids


def _add_tags(link, tags):
    have = {t.lower() for t in link["tags"]}
    for tag in tags:
        if tag.lower() not in have and len(link["tags"]) < core.MAX_LINK_TAGS:
            link["tags"].append(tag)
            have.add(tag.lower())


@_admin
def api_links_batch():
    """一次整理一批网址，要么全成要么不动。{items:[{group,id}…], op, …}
    op：move {to} · tag {add, remove} · home {on} · skip_check {on} · delete · merge {keep:{group,id}}（items 是要并掉的那几条）
    """
    body = _body()
    op = body.get("op")
    extra, trashed = {}, []
    with core._store_lock:
        store = core.read_store()
        picked = _picked(store, body.get("items"))
        now = core._now_str()
        if op == "move":
            _, target = core._find_group(store, body.get("to"))
            if target is None:
                raise LookupError("目标分组不存在")
            moving = [(g, l) for g, l, _ in picked if g is not target]
            if len(target["links"]) + len(moving) > core.MAX_LINKS_PER_GROUP:
                raise ValueError("「{0}」放不下（单个分组最多 {1} 条）".format(target["name"], core.MAX_LINKS_PER_GROUP))
            have = {l["id"] for l in target["links"]}
            renamed = {}
            for group, link in moving:
                group["links"].remove(link)
                if link["id"] in have:
                    renamed[link["id"]] = link["id"] = core._gen_link_id(have)
                have.add(link["id"])
                link["updated_at"] = now
                target["links"].append(link)
            extra["moved"] = len(moving)
        elif op == "tag":
            add, remove = core._clean_tags(body.get("add") or []), {str(t).lower() for t in body.get("remove") or []}
            if not add and not remove:
                raise ValueError("没有填标签")
            for _, link, _ in picked:
                link["tags"] = [t for t in link["tags"] if t.lower() not in remove]
                _add_tags(link, add)
                link["updated_at"] = now
        elif op in ("home", "skip_check"):
            for _, link, _ in picked:
                link["show_on_home" if op == "home" else "skip_check"] = body.get("on") is True
        elif op == "merge":
            keep = _picked(store, [body.get("keep")])[0][1]
            picked = [p for p in picked if p[1] is not keep]
            if not picked:
                raise ValueError("没有要合并的网址")
            for _, link, _ in picked:
                _add_tags(keep, link["tags"])
                for field in ("desc", "icon", "custom_icon"):
                    keep[field] = keep[field] or link[field]
                for flag in ("pinned", "show_on_home"):
                    keep[flag] = keep[flag] or link[flag]
            keep["updated_at"] = now
            _merge_extras(keep["id"], [l["id"] for _, l, _ in picked])
            trashed = _delete_links(store, picked)
        elif op == "delete":
            trashed = _delete_links(store, picked)
        else:
            raise ValueError("不认识的操作")
        try:
            core.write_store(store)
        except RuntimeError:
            take_out_of_trash(trashed)
            raise
    return _reply(store, count=len(picked), trashed=trashed, **extra)


def _merge_extras(keep_id, gone_ids):
    """合并重复时备注不能丢：保留的那条没写就接过来，都写了就接在后面。"""
    def change(lib):
        mine = dict(lib["extras"].get(keep_id) or {})
        for lid in gone_ids:
            other = lib["extras"].get(lid) or {}
            if other.get("note") and other["note"] not in mine.get("note", ""):
                mine["note"] = (mine.get("note", "") + "\n" + other["note"]).strip()[:NOTE_MAX]
            mine.setdefault("alt_url", other.get("alt_url", ""))
        mine = {k: v for k, v in mine.items() if v}
        if mine:
            lib["extras"][keep_id] = mine
    if any(lid in read_library()["extras"] for lid in gone_ids):
        mutate(change)


@_admin
def api_tags_rename():
    """{from, to}：全库改标签名；to 已经存在就是合并，to 留空就是删掉这个标签。"""
    body = _body()
    old = str(body.get("from") or "").strip().lower()
    new = core._clean_tags([body.get("to")] if body.get("to") else [])
    if not old:
        raise ValueError("没有说要改哪个标签")
    count = 0
    with core._store_lock:
        store = core.read_store()
        for _, link in _all_links(store):
            if not any(t.lower() == old for t in link["tags"]):
                continue
            tags, seen = [], set()
            for tag in link["tags"]:
                tag = new[0] if new and tag.lower() == old else "" if tag.lower() == old else tag
                if tag and tag.lower() not in seen:
                    seen.add(tag.lower())
                    tags.append(tag)
            link["tags"] = tags
            count += 1
        if not count:
            raise LookupError("没有网址带这个标签，请刷新")
        core.write_store(store)
    return _reply(store, count=count)


# ---------------------------------------------------------------------------
# 备注 / 备用地址，搜索直达，归类规则
# ---------------------------------------------------------------------------

@_admin
def api_link_extra(lid):
    body = _body()
    note = _coerce_note(body.get("note"))
    if len(str(body.get("note") or "")) > NOTE_MAX:
        raise ValueError("备注过长（最多 {0} 字）".format(NOTE_MAX))
    alt = core._clean_link_url(body["alt_url"]) if str(body.get("alt_url") or "").strip() else ""
    store = core.read_store()
    _link_by_id(store, lid)
    known = {l["id"] for _, l in _all_links(store)}

    def change(lib):
        kept = known | {l["id"] for t in lib["trash"] for l in t["links"]}
        extras = {k: v for k, v in lib["extras"].items() if k in kept}      # 顺手清掉网址早已不在的
        extras.pop(lid, None)
        fresh = {k: v for k, v in (("note", note), ("alt_url", alt)) if v}
        if fresh:
            extras[lid] = fresh
        lib["extras"] = extras
    mutate(change)
    return _reply()


@_admin
def api_keywords_save():
    """{items:[{key,name,url}…]} 整份替换；{reset:true} 回到自带的那几条。"""
    body = _body()
    if body.get("reset") is True:
        mutate(lambda lib: lib.update(keywords=None))
        return _reply()
    items, cleaned, seen = body.get("items"), [], set()
    if not isinstance(items, list) or len(items) > KEYWORD_MAX:
        raise ValueError("最多 {0} 条".format(KEYWORD_MAX))
    for item in items:
        key = str((item or {}).get("key") or "").strip().lower() if isinstance(item, dict) else ""
        made = _coerce_keyword(item) if isinstance(item, dict) else None
        if made is None:
            if not _KEYWORD_RE.match(key) or key == "待办":
                raise ValueError("「{0}」不能当关键词：1 到 12 个字、不含空格，不以 # 或 - 开头".format(key[:12]))
            raise ValueError("「{0}」的网址要以 http(s):// 开头，并且带上 %s（代表要搜的词）".format(key))
        if key in seen:
            raise ValueError("关键词「{0}」写了两次".format(key))
        seen.add(key)
        cleaned.append(made)
    mutate(lambda lib: lib.update(keywords=cleaned))
    return _reply()


@_admin
def api_rules_save():
    items, cleaned = _body().get("items"), []
    if not isinstance(items, list) or len(items) > RULE_MAX:
        raise ValueError("最多 {0} 条".format(RULE_MAX))
    known = {g["id"] for g in core.read_store()["link_groups"]}
    for item in items:
        made = _coerce_rule(item) if isinstance(item, dict) else None
        if made is None:
            raise ValueError("「{0}」这条不完整：要有域名，并且至少选一个分组或填一个标签".format(core._squash_text((item or {}).get("match") if isinstance(item, dict) else "", 40)))
        if made["group"] and made["group"] not in known:
            raise ValueError("规则「{0}」指向的分组已经不在了，重新选一个".format(made["match"]))
        cleaned.append(made)
    mutate(lambda lib: lib.update(rules=cleaned))
    return _reply()


# ---------------------------------------------------------------------------
# 浏览器书签文件
# ---------------------------------------------------------------------------

def _seconds(stamp):
    try:
        return int(time.mktime(time.strptime(str(stamp), "%Y-%m-%d %H:%M:%S")))
    except (ValueError, OverflowError):
        return 0


@_admin
def api_bookmarks_file_export():
    store = core.read_store()
    resp = core.app.response_class(hub_text.build_bookmarks_html(store["link_groups"], _seconds), mimetype="text/html")
    resp.headers["Content-Disposition"] = 'attachment; filename="bookmarks-{0}.html"'.format(datetime.date.today().isoformat())
    return resp


def _file_folders(html, store):
    """书签文件 → 按文件夹分好、标出库里已经有的。同一个文件里重复的只算第一条。"""
    items, skipped = hub_text.parse_bookmarks_html(html)
    if not items:
        raise ValueError("没读到书签。请选浏览器导出的 HTML 书签文件")
    known = {core.link_dedupe_key(l["url"]) for _, l in _all_links(store)}
    folders, seen = {}, set()
    for item in items:
        folder = folders.setdefault(item["folder"], {"name": item["folder"], "new": [], "dup": 0})
        key = core.link_dedupe_key(item["url"])
        if key in known or key in seen:
            folder["dup"] += 1
            continue
        seen.add(key)
        folder["new"].append(item)
    return list(folders.values()), skipped


@_admin
def api_bookmarks_file_import():
    """{html}：先看会导进来什么；{html, picks:[{folder, to}]}：照选的导入，to 是分组 id 或 "new"。只加不覆盖。"""
    body = _body()
    html, picks = body.get("html"), body.get("picks")
    if not isinstance(html, str) or not html.strip():
        raise ValueError("没有读到文件内容")
    if picks is None:
        store = core.read_store()
        folders, skipped = _file_folders(html, store)
        by_name = {g["name"].strip().lower(): g["id"] for g in store["link_groups"]}
        return jsonify({"ok": True, "skipped": skipped, "folders": [
            {"name": f["name"], "new": len(f["new"]), "dup": f["dup"], "to": by_name.get(f["name"].strip().lower(), "new"),
             "sample": [i["name"] or i["url"] for i in f["new"][:3]]} for f in folders]})
    if not isinstance(picks, list) or not picks:
        raise ValueError("没有选中要导入的文件夹")
    added, left_out, first = 0, 0, ""
    with core._store_lock:
        store = core.read_store()
        folders = {f["name"]: f for f in _file_folders(html, store)[0]}
        for pick in picks:
            folder = folders.get(pick.get("folder")) if isinstance(pick, dict) else None
            if not folder or not folder["new"]:
                continue
            links = [_link_from_file(i) for i in folder["new"]]
            target = None if pick.get("to") == "new" else core._find_group(store, pick.get("to"))[1]
            if target is None and pick.get("to") != "new":
                raise LookupError("「{0}」要放进的分组已经不在了，请重新选".format(folder["name"]))
            part = 1
            while links:
                if target is None:
                    if len(store["link_groups"]) >= core.MAX_LINK_GROUPS:
                        raise ValueError("分组最多 {0} 个，放不下「{1}」：少选几个文件夹，或者放进已有的分组".format(core.MAX_LINK_GROUPS, folder["name"]))
                    name = folder["name"] if part == 1 else "{0} {1}".format(folder["name"][:36], part)
                    target = core.clean_link_group({"name": name, "color": core.LINK_GROUP_COLORS[len(store["link_groups"]) % len(core.LINK_GROUP_COLORS)]},
                                                   None, {g["id"] for g in store["link_groups"]})
                    store["link_groups"].append(target)
                room = core.MAX_LINKS_PER_GROUP - len(target["links"])
                batch, links = links[:room], links[room:]
                have = {l["id"] for l in target["links"]}
                for link in batch:
                    if link["id"] in have:
                        link["id"] = core._gen_link_id(have)
                    have.add(link["id"])
                target["links"].extend(batch)
                added += len(batch)
                first = first or target["id"]
                if links and pick.get("to") != "new":      # 选的是已有分组：放满为止，剩下的说出来，不擅自新建
                    left_out += len(links)
                    break
                target, part = None, part + 1
        if not added and not left_out:
            raise ValueError("选中的文件夹里没有新网址")
        core.write_store(store)
    return _reply(store, added=added, left_out=left_out, group_id=first)


def _link_from_file(item):
    tags, seen = [], set()
    for tag in item["tags"]:
        tag = re.sub(r"[,，;；]", " ", str(tag)).strip()[:20]
        if tag and tag.lower() not in seen and len(tags) < core.MAX_LINK_TAGS:
            seen.add(tag.lower())
            tags.append(tag)
    created = datetime.datetime.fromtimestamp(item["added"]).strftime("%Y-%m-%d %H:%M:%S") if item["added"] else ""
    return core.clean_link({"url": core.strip_tracking(item["url"]), "name": item["name"], "desc": item["desc"], "tags": tags, "created_at": created})


# ---------------------------------------------------------------------------
# 收藏体检：全库检查死链（点了才跑，后台跑，页面看进度）
# ---------------------------------------------------------------------------

CHECK_WORKERS = 8
_check_lock = threading.Lock()
_check = {"running": False, "total": 0, "done": 0, "started_at": "", "finished_at": "", "stop": False, "summary": {}}


def moved_to(url, hops):
    """一路都是「永久搬走」的跳转（301 / 308）时，回最后落脚的地址；临时跳转、跳到登录页或首页的不算搬家。"""
    if not hops or any(code not in (301, 308) for code, _ in hops):
        return ""
    final = core.strip_tracking(hops[-1][1])
    if core.link_dedupe_key(final) == core.link_dedupe_key(url) or len(final) > 2048:
        return ""
    try:
        old, new = urlparse(url), urlparse(final)
    except ValueError:
        return ""
    if new.scheme not in ("http", "https") or _leads_inside(url, final):
        return ""
    bare = lambda host: re.sub(r"^www\.", "", (host or "").lower())      # noqa: E731
    old_home, new_home = old.path in ("", "/"), new.path in ("", "/")
    if re.search(r"/(?:login|signin|sign-in|auth|sso|passport)(?:/|$|\?)", new.path + "?" + new.query, re.I):
        return ""
    if new_home and not old_home:          # 原来的页面没了、被送回首页：换过去也找不回内容
        return ""
    if old_home and bare(old.hostname) == bare(new.hostname):      # 首页跳到 /zh/、/home 这种，不算搬家
        return ""
    return final


def _check_one(link, proxy):
    hops = []
    status, code = core.probe_link(link["url"], proxy, hops=hops)
    found = {"status": status, "code": code, "at": core._now_str()}
    target = moved_to(link["url"], hops) if status in ("ok", "blocked") else ""
    if target:
        found["to"] = target
    return found


def _run_check(jobs, proxy):
    """jobs：[(分组 id, 链接)]。每个分组查完就存一次，中途停掉也不白跑。"""
    left = {}
    for gid, _ in jobs:
        left[gid] = left.get(gid, 0) + 1
    results = {gid: {} for gid in left}
    summary = {}

    def work(job):
        gid, link = job
        found = None if _check["stop"] else _check_one(link, proxy)
        with _check_lock:
            _check["done"] += 1
            left[gid] -= 1
            if found:
                results[gid][link["id"]] = found
                summary[found["status"]] = summary.get(found["status"], 0) + 1
                if found.get("to"):
                    summary["moved"] = summary.get("moved", 0) + 1
            finished = not left[gid]
        if finished and results[gid]:
            core.persist_link_checks(gid, results[gid])
    try:
        with ThreadPoolExecutor(max_workers=CHECK_WORKERS, thread_name_prefix="hub-check") as pool:
            list(pool.map(work, jobs))
    finally:
        with _check_lock:
            _check.update(running=False, finished_at=core._now_str(), summary=summary)


def _check_view():
    with _check_lock:
        return {k: _check[k] for k in ("running", "total", "done", "started_at", "finished_at", "summary")}


@_admin
def api_library_check():
    """GET 看进度；POST 开始（已经在跑就接着看那一轮）；DELETE 停下，查到的留着。"""
    if request.method == "DELETE":
        _check["stop"] = True
        return jsonify({"ok": True, "job": _check_view()})
    if request.method == "POST":
        store = core.read_store()
        # 按分组轮流排，免得同一个站点的几十条挤在一起打。
        jobs = [(g["id"], l) for g, l in _all_links(store) if not l.get("skip_check")]
        if not jobs:
            raise ValueError("没有需要检查的网址")
        with _check_lock:
            if not _check["running"]:
                _check.update(running=True, stop=False, total=len(jobs), done=0, started_at=core._now_str(), finished_at="", summary={})
                threading.Thread(target=_run_check, args=(jobs, store.get("proxy_url", "")), name="hub-check", daemon=True).start()
        return jsonify({"ok": True, "job": _check_view()})
    view = _check_view()
    if request.args.get("groups") == "1":
        return _reply(core.read_store(), job=view)
    return jsonify({"ok": True, "job": view})


# ---------------------------------------------------------------------------
# 在线监测：自己点名要看的那几个，每 5 分钟问一次
# ---------------------------------------------------------------------------

WATCH_EVERY = 300
WATCH_TIMEOUT = 8
WATCH_CONFIRM = 3           # 第一次没答上来，隔几秒再问一次才算掉线
WATCH_DAYS = 30
_watch_lock = threading.Lock()


def _watch_state(entry, url):
    return entry if isinstance(entry, dict) and entry.get("url") == url else {}


def _uptime(days, span, today=None):
    today = today or datetime.date.today()
    ok = total = 0
    for back in range(span):
        pair = days.get((today - datetime.timedelta(days=back)).isoformat())
        if isinstance(pair, list) and len(pair) == 2:
            ok, total = ok + int(pair[0]), total + int(pair[1])
    return round(ok * 100.0 / total, 1) if total else None


def watch_summary(lib=None):
    """{网址 id: {state, since, at, ms, code, up7}}，页面上的小圆点用。"""
    lib = lib or read_library()
    if not lib["watch"]:
        return {}
    cache, out = _read_cache("uptime.json"), {}
    for lid in lib["watch"]:
        seen = cache.get(lid) if isinstance(cache.get(lid), dict) else {}
        out[lid] = {k: seen.get(k, "") for k in ("state", "since", "at", "ms", "code")}
        out[lid]["up7"] = _uptime(seen.get("days") or {}, 7)
    return out


def _ask_once(url, proxy):
    began = time.time()
    status, code = core.probe_link(url, proxy, WATCH_TIMEOUT)
    return status in ("ok", "blocked"), code, int((time.time() - began) * 1000)


def watch_round(only=None):
    """问一遍；only 给定时只问这几个。同一时刻只跑一轮，跑着的时候再叫就跳过。返回问了几个。"""
    if not _watch_lock.acquire(False):
        return 0
    try:
        lib, store = read_library(), core.read_store()
        wanted = {l["id"]: l["url"] for _, l in _all_links(store) if l["id"] in lib["watch"]}
        targets = {lid: url for lid, url in wanted.items() if only is None or lid in only}
        proxy = store.get("proxy_url", "")

        def ask(item):
            lid, url = item
            up, code, ms = _ask_once(url, proxy)
            if not up:
                time.sleep(WATCH_CONFIRM)
                up, code, ms = _ask_once(url, proxy)
            return lid, up, code, ms
        with ThreadPoolExecutor(max_workers=10, thread_name_prefix="hub-watch") as pool:
            answers = list(pool.map(ask, targets.items()))
        cache = {lid: v for lid, v in _read_cache("uptime.json").items() if lid in wanted}
        now, today = core._now_str(), datetime.date.today()
        oldest = (today - datetime.timedelta(days=WATCH_DAYS)).isoformat()
        for lid, up, code, ms in answers:
            seen = _watch_state(cache.get(lid), wanted[lid])      # 换了网址就从头记
            state = "up" if up else "down"
            events = seen.get("events") or []
            if state != seen.get("state"):
                events = ([{"at": now, "state": state}] + events)[:20]
            days = {d: v for d, v in (seen.get("days") or {}).items() if d >= oldest}
            ok, total = days.get(today.isoformat(), [0, 0])
            days[today.isoformat()] = [ok + (1 if up else 0), total + 1]
            cache[lid] = {"url": wanted[lid], "state": state, "since": seen.get("since") if state == seen.get("state") else now,
                          "at": now, "code": code, "ms": ms if up else 0, "days": days, "events": events}
        _write_cache("uptime.json", cache)
        return len(answers)
    finally:
        _watch_lock.release()


def _watch_detail():
    lib, cache = read_library(), _read_cache("uptime.json")
    names = {l["id"]: (g, l) for g, l in _all_links(core.read_store())}
    today, rows = datetime.date.today(), []
    for lid in lib["watch"]:
        if lid not in names:
            continue
        group, link = names[lid]
        seen = _watch_state(cache.get(lid), link["url"])
        days = seen.get("days") or {}
        strip = []
        for back in range(WATCH_DAYS - 1, -1, -1):
            day = (today - datetime.timedelta(days=back)).isoformat()
            pair = days.get(day)
            strip.append([day, round(pair[0] * 100.0 / pair[1], 1) if pair and pair[1] else None])
        rows.append({"id": lid, "group": group["id"], "name": link["name"], "url": link["url"], "state": seen.get("state", ""), "since": seen.get("since", ""),
                     "at": seen.get("at", ""), "ms": seen.get("ms", 0), "code": seen.get("code", 0),
                     "up7": _uptime(days, 7), "up30": _uptime(days, 30), "days": strip, "events": (seen.get("events") or [])[:5]})
    return rows


@_admin
def api_watch():
    if request.method == "POST":
        watch_round()
    return _reply(rows=_watch_detail(), every=WATCH_EVERY)


@_admin
def api_link_watch(lid):
    on = _body().get("on") is True
    _link_by_id(core.read_store(), lid)

    def change(lib):
        if on and lid not in lib["watch"]:
            if len(lib["watch"]) >= WATCH_MAX:
                raise ValueError("最多同时监测 {0} 个".format(WATCH_MAX))
            lib["watch"].append(lid)
        elif not on and lid in lib["watch"]:
            lib["watch"].remove(lid)
    mutate(change)
    if on:
        _submit(watch_round, [lid])
    return _reply()


# ---------------------------------------------------------------------------
# 订阅
# ---------------------------------------------------------------------------

FEED_EVERY = 3600
_GUESS_PATHS = ("/feed", "/rss.xml", "/atom.xml", "/index.xml")
_feed_lock = threading.Lock()


def _load_feed(url):
    data, _ctype, final, status = fetch(url, FEED_FETCH_BYTES, truncate=False)
    if not data:
        return None, "", ("打不开（HTTP {0}）".format(status) if status else "打不开，可能是网络不通")
    return hub_text.parse_feed(data, final), final, ""


def find_feed(url):
    """填的是订阅地址就直接用；填的是网站就去它页面里找。回 (订阅地址, 解析结果)。"""
    data, ctype, final, status = fetch(url, FEED_FETCH_BYTES, truncate=True)
    if not data:
        raise ValueError("打不开（HTTP {0}）".format(status) if status else "打不开，可能是网络不通")
    feed = hub_text.parse_feed(data, final)
    if feed:
        return url, feed
    root = "{0.scheme}://{0.netloc}".format(urlparse(final))
    declared = hub_text.discover_feeds(core._decode_page_piece(data, data, ctype), final)
    for candidate in declared[:3] + [root + path for path in _GUESS_PATHS if not declared]:
        if _leads_inside(url, candidate):          # 网页里写什么我们就去取什么的话，等于让对方借我们的手访问内网
            continue
        feed, _final, _err = _load_feed(candidate)
        if feed:
            return candidate, feed
    raise ValueError("这个网站没有找到订阅地址（RSS / Atom）")


def _store_feed(cache, fid, feed, error, now):
    """把新取回来的条目并进缓存：第一次见到一条记下时间，之后据此判断「有没有新的」。"""
    old = cache.get(fid) if isinstance(cache.get(fid), dict) else {}
    if feed is None:
        cache[fid] = dict(old, error=error or "取回来的不是订阅内容", at=now, items=old.get("items") or [])
        return
    known = {i["url"]: i.get("seen", "") for i in old.get("items") or [] if isinstance(i, dict) and i.get("url")}
    fresh = "" if not old.get("items") else now          # 刚订阅时已有的那些不算新
    cache[fid] = {"error": "", "at": now, "items": [dict(i, seen=known.get(i["url"], fresh)) for i in feed["items"]]}


def refresh_feeds(only=None):
    if not _feed_lock.acquire(False):
        return 0
    try:
        feeds = [f for f in read_library()["feeds"] if only is None or f["id"] in only]
        if not feeds:
            return 0

        def load(feed):
            found, _final, error = _load_feed(feed["url"])
            return feed["id"], found, error
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="hub-feed") as pool:
            loaded = list(pool.map(load, feeds))
        now, cache = core._now_str(), _read_cache("feeds.json")
        for fid, found, error in loaded:
            _store_feed(cache, fid, found, error, now)
        alive = {f["id"] for f in read_library()["feeds"]}
        _write_cache("feeds.json", {k: v for k, v in cache.items() if k in alive or k == "_seen_at"})
        return len(loaded)
    finally:
        _feed_lock.release()


def _feeds_view(lib=None):
    lib = lib or read_library()
    cache = _read_cache("feeds.json")
    seen_at, feeds, items = str(cache.get("_seen_at") or ""), [], []
    for feed in lib["feeds"]:
        got = cache.get(feed["id"]) if isinstance(cache.get(feed["id"]), dict) else {}
        feeds.append(dict(feed, error=got.get("error", ""), at=got.get("at", ""), count=len(got.get("items") or [])))
        for item in got.get("items") or []:
            items.append({"feed": feed["id"], "title": item.get("title", ""), "url": item.get("url", ""), "at": item.get("at", 0),
                          "new": bool(item.get("seen")) and item["seen"] > seen_at})
    items.sort(key=lambda i: -(i["at"] or 0))
    return {"feeds": feeds, "items": items[:80]}


@_admin
def api_feeds():
    """GET 看条目；POST {url} 新增；PUT {seen:true} 全部标为看过 / {refresh:true} 现在就取一遍。"""
    body = _body() if request.method != "GET" else {}
    if request.method == "PUT":
        if body.get("refresh") is True:
            refresh_feeds()
        if body.get("seen") is True:
            with _feed_lock:
                _write_cache("feeds.json", dict(_read_cache("feeds.json"), _seen_at=core._now_str()))
    if request.method == "POST":
        url = core._clean_link_url(body.get("url"))
        if len(read_library()["feeds"]) >= FEED_MAX:
            raise ValueError("最多订阅 {0} 个".format(FEED_MAX))
        address, feed = find_feed(url)
        made = {"id": core._gen_link_id(), "url": address, "title": feed["title"] or (urlparse(address).hostname or ""),
                "site": "" if _leads_inside(address, feed["site"] or address) else feed["site"]}       # 网站图标按它去取，同样不许指进内网

        def change(lib):
            if any(core.link_dedupe_key(f["url"]) == core.link_dedupe_key(address) for f in lib["feeds"]):
                raise ValueError("已经订阅过了")
            lib["feeds"].append(_coerce_feed(made))
        mutate(change)
        with _feed_lock:
            cache = _read_cache("feeds.json")
            _store_feed(cache, made["id"], feed, "", core._now_str())
            _write_cache("feeds.json", cache)
    return _reply(**_feeds_view())


@_admin
def api_feed_delete(fid):
    mutate(lambda lib: lib["feeds"].remove(_find(lib["feeds"], fid, "这个订阅")))
    return _reply(**_feeds_view())


# ---------------------------------------------------------------------------
# 调度、导出导入、接线
# ---------------------------------------------------------------------------

_due = {"watch": 0.0, "feeds": 0.0}


def _background(job):
    threading.Thread(target=job, name="hub-" + job.__name__, daemon=True).start()


def tick(now=None):
    """调度线程每 30 秒叫一次。没有点名监测、没有订阅时什么都不做；真要跑也另起线程，不耽误定时签到。"""
    now = time.time() if now is None else now
    lib = read_library()
    for name, wanted, every, job in (("watch", lib["watch"], WATCH_EVERY, watch_round), ("feeds", lib["feeds"], FEED_EVERY, refresh_feeds)):
        if wanted and not 0 <= now - _due[name] < every:
            _due[name] = now
            _background(job)


_PORTABLE = ("later", "extras", "keywords", "rules", "feeds", "watch")


def export_state():
    lib = read_library()
    return {k: lib[k] for k in _PORTABLE}


def import_state(raw):
    """导入：带了 library 才覆盖；回收站留着本机的。"""
    fresh = _coerce(raw)
    mutate(lambda lib: lib.update({k: fresh[k] for k in _PORTABLE}))


def _backup_from(raw):
    if not isinstance(raw, dict):
        raise ValueError("格式不是对象")
    lib = _coerce(raw)
    return lib, "稍后看 {0} 条 · 回收站 {1} 条 · 备注 {2} 条".format(len(lib["later"]), len(lib["trash"]), len(lib["extras"]))


def install(app_module):
    global core
    core = app_module
    core._DATA_BACKUP_KINDS["library"] = (_path, _lock, _backup_from, "稍后看与整理")
    for rule, view, methods in (
        ("/api/later", api_later_add, ["POST"]),
        ("/api/later/clear", api_later_clear, ["POST"]),
        ("/api/later/<iid>", api_later_update, ["PUT"]),
        ("/api/later/<iid>", api_later_delete, ["DELETE"]),
        ("/api/pages/search", api_page_search, ["GET"]),
        ("/api/pages/<pid>", api_page_get, ["GET"]),
        ("/api/pages/<pid>", api_page_capture, ["POST"]),
        ("/api/pages/<pid>", api_page_delete, ["DELETE"]),
        ("/api/trash", api_trash_list, ["GET"]),
        ("/api/trash/restore", api_trash_restore, ["POST"]),
        ("/api/trash/purge", api_trash_purge, ["POST"]),
        ("/api/links/batch", api_links_batch, ["POST"]),
        ("/api/links/<lid>/extra", api_link_extra, ["PUT"]),
        ("/api/links/<lid>/watch", api_link_watch, ["PUT"]),
        ("/api/tags/rename", api_tags_rename, ["POST"]),
        ("/api/library/keywords", api_keywords_save, ["PUT"]),
        ("/api/library/rules", api_rules_save, ["PUT"]),
        ("/api/library/bookmarks.html", api_bookmarks_file_export, ["GET"]),
        ("/api/library/bookmarks", api_bookmarks_file_import, ["POST"]),
        ("/api/library/check", api_library_check, ["GET", "POST", "DELETE"]),
        ("/api/watch", api_watch, ["GET", "POST"]),
        ("/api/feeds", api_feeds, ["GET", "POST", "PUT"]),
        ("/api/feeds/<fid>", api_feed_delete, ["DELETE"]),
    ):
        core.app.add_url_rule(rule, view.__name__, view, methods=methods)
