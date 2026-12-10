# -*- coding: utf-8 -*-
"""采集器：米游社 BBS（主文本源）+ B站（热度信号）。

实测约束（详见 docs/数据源调研.md）：
1. getForumPostList 的 last_id/page 分页失效，只能靠 searchPosts 扩量。
2. **searchPosts 单次返回就带完整正文**（content + structured_content），
   而 getPostFull 现在一律返回 retcode=1034（接口下线）。
   —— 这是本采集器最重要的一处设计妥协：不做详情请求，直接吃搜索结果。
   代价：拿不到 like_num / view_num；收益：请求量减半以上，且覆盖完全不受影响。
   声量权重因此改用 max_floor（楼层数）作为回复量的近似。
3. B站评论接口每视频硬返回 3 条，故只取播放/弹幕/评论数做声量强度。
"""
import hashlib
import html
import json
import re
import time
import urllib.parse
from datetime import datetime

import requests

from . import config as C
from .store import upsert_comment, upsert_post, upsert_video

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\u3000]+")
_NL_RE = re.compile(r"\n{3,}")
_IMG_RE = re.compile(r"\[图片\]|\[/?(?:表情|emoji)\][^ ]*")

# structured_content 是 Delta(Quill) 格式的 JSON 字符串：
# [{"insert":"纯文本\n"},{"insert":{"image":"..."}},{"insert":"更多文本"}]
# 比 content 字段完整得多，优先解析它。


def strip_html(s: str) -> str:
    """去标签 + 反转义 + 压空白。米游社正文两种格式都要处理。"""
    if not s:
        return ""
    s = s.replace("<br>", "\n").replace("<br/>", "\n").replace("</p>", "\n")
    s = _TAG_RE.sub("", s)
    s = html.unescape(s)
    s = s.replace("\u200b", "").replace("\xa0", " ")
    s = _IMG_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s)
    s = _NL_RE.sub("\n\n", s)
    return s.strip()


def delta_to_text(raw: str) -> str:
    """把 structured_content（Quill Delta JSON）还原成纯文本。"""
    if not raw:
        return ""
    try:
        ops = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return strip_html(raw)
    if not isinstance(ops, list):
        return strip_html(raw)
    buf = []
    for op in ops:
        ins = op.get("insert") if isinstance(op, dict) else None
        if isinstance(ins, str):
            buf.append(ins)
        elif isinstance(ins, dict):
            if "image" in ins:
                buf.append(" ")          # 图片不参与文本分析
            else:
                buf.append(" ")
    return strip_html("".join(buf))


def full_text(post: dict) -> str:
    """帖子正文：标题 + 最完整的可用正文。"""
    subject = strip_html(post.get("subject") or "")
    body = delta_to_text(post.get("structured_content") or "")
    if len(body) < 20:
        alt = strip_html(post.get("content") or "")
        if len(alt) > len(body):
            body = alt
    meta = delta_to_text(post.get("meta_content") or "")
    if len(meta) > len(body):
        body = meta
    return (subject + "\n" + body).strip()


def _session():
    s = requests.Session()
    s.headers.update(C.MIYOUSHE_HEADERS)
    return s


def _get(sess, path, params, retry=3):
    """带重试的 GET。返回 data 字段或 None。"""
    for i in range(retry):
        try:
            r = sess.get(C.MIYOUSHE_API + path, params=params, timeout=20)
            j = r.json()
            if j.get("retcode") == 0:
                return j.get("data")
            if j.get("retcode") in (-1, 10001):
                time.sleep(1.0 + i)
                continue
            return None
        except Exception:
            time.sleep(1.2 * (i + 1))
    return None


def to_iso(ts) -> str:
    """时间归一。

    实测坑：searchPosts 返回的 created_at 是 int 时间戳，
    而 getPostReplies 返回的是 "2026-12-10 09:33:12" 字符串。
    同一字段两种类型，必须归一，否则窗口过滤直接崩。
    """
    if ts is None or ts == "":
        return ""
    if isinstance(ts, (int, float)):
        try:
            return datetime.fromtimestamp(ts).isoformat(timespec="seconds")
        except (ValueError, OSError):
            return ""
    s = str(ts).strip()
    if s.isdigit():
        try:
            return datetime.fromtimestamp(int(s)).isoformat(timespec="seconds")
        except (ValueError, OSError):
            return ""
    return s.replace("T", " ")[:19]


def _in_window(ts, window: dict) -> bool:
    iso_ts = to_iso(ts)
    if not iso_ts:
        return False
    return window["start"] <= iso_ts[:10] <= window["end"]


def _post_from_search(post: dict, version: str) -> dict:
    """搜索结果 -> 入库结构。不做详情请求，见文件头说明。"""
    return {
        "post_id": str(post.get("post_id")),
        "version": version,
        "forum_id": post.get("f_forum_id"),
        "subject": strip_html(post.get("subject") or ""),
        "content_raw": post.get("structured_content") or post.get("content") or "",
        "content_text": full_text(post),
        "created_at": to_iso(post.get("created_at")),
        # 不落库作者 uid：本项目的产出是群体统计，不需要也不应该保留个人标识
        "author_id": "",
        "view_num": 0,
        # 无 like/view 字段；用 max_floor（楼层数）近似互动量
        "like_num": 0,
        "reply_num": int(post.get("max_floor") or 0),
        "is_good": 1 if (post.get("post_status") or {}).get("is_good") else 0,
        "collected_at": datetime.now().isoformat(timespec="seconds"),
    }


def search_posts(sess, keyword: str, pages: int, page_size: int, version: str,
                 window: dict, seen: set, log=print):
    """按关键词搜索并翻页，命中窗口内的帖子直接入库。返回新增 id 列表。"""
    got = []
    last_id = ""
    for p in range(pages):
        data = _get(sess, "/post/wapi/searchPosts",
                    {"keyword": keyword, "size": page_size, "last_id": last_id})
        if not data:
            log(f"    [{keyword}] page {p}: 请求失败，停止该关键词")
            break
        items = data.get("posts") or []
        if not items:
            break
        new_here = 0
        for it in items:
            post = it.get("post") or {}
            pid = str(post.get("post_id") or "")
            if not pid or pid in seen:
                continue
            ts = post.get("created_at") or ""
            if not _in_window(ts, window):
                continue
            seen.add(pid)
            got.append(pid)
            new_here += 1
        last_id = data.get("last_id") or ""
        log(f"    [{keyword}] page {p}: +{new_here} (累计 {len(got)})")
        if data.get("is_last") or not last_id:
            break
        time.sleep(C.REQUEST_SLEEP)
    return got


def fetch_replies(sess, post_id: str, version: str, max_pages=3, size=20):
    """抓热评。实测必须 is_hot=true + last_id 参数。"""
    out = []
    last_id = ""
    for _ in range(max_pages):
        data = _get(sess, "/post/wapi/getPostReplies",
                    {"post_id": post_id, "is_hot": "true", "size": size,
                     "last_id": last_id, "filter_type": 0})
        if not data:
            break
        lst = data.get("list") or []
        if not lst:
            break
        for it in lst:
            rp = it.get("reply") or {}
            cid = str(rp.get("reply_id") or "")
            if not cid:
                continue
            # 楼中楼也收：sub_replies 里常有一句话诉求
            out.append({
                "comment_id": cid,
                "post_id": post_id,
                "version": version,
                "content_text": strip_html(rp.get("content") or ""),
                "created_at": to_iso(rp.get("created_at")),
                "author_id": "",   # 同上：不保存个人标识
                "floor": 0,
            })
            for sub in (it.get("sub_replies") or [])[:3]:
                sid = str(sub.get("reply_id") or "")
                if not sid:
                    continue
                out.append({
                    "comment_id": sid,
                    "post_id": post_id,
                    "version": version,
                    "content_text": strip_html(sub.get("content") or ""),
                    "created_at": to_iso(sub.get("created_at")),
                    "author_id": "",   # 同上：不保存个人标识
                    "floor": 0,
                })
        last_id = data.get("last_id") or ""
        if data.get("is_last") or not last_id:
            break
        time.sleep(C.REQUEST_SLEEP)
    return out


def collect_miyoushe(conn, version: str, keywords, max_posts: int,
                     reply_target: int, window: dict, log=print):
    """完整采集流程：搜索即入库 -> 按热度补评论。返回 (posts, comments)。"""
    sess = _session()
    seen = set()
    posts = []
    log(f"  [搜索] 关键词 {len(keywords)} 个，每词 {C.SEARCH_PAGES} 页")

    for kw in keywords:
        before = len(seen)
        last_id = ""
        for p in range(C.SEARCH_PAGES):
            data = _get(sess, "/post/wapi/searchPosts",
                        {"keyword": kw, "size": C.SEARCH_PAGE_SIZE,
                         "last_id": last_id})
            if not data:
                break
            items = data.get("posts") or []
            if not items:
                break
            for it in items:
                post = it.get("post") or {}
                pid = str(post.get("post_id") or "")
                if not pid or pid in seen:
                    continue
                if not _in_window(post.get("created_at"), window):
                    continue
                seen.add(pid)
                d = _post_from_search(post, version)
                if not d["content_text"] or len(d["content_text"]) < 6:
                    continue
                upsert_post(conn, d)
                posts.append(d)
            last_id = data.get("last_id") or ""
            if data.get("is_last") or not last_id:
                break
            time.sleep(C.REQUEST_SLEEP)
        log(f"  [{kw}] +{len(seen)-before}（累计帖子 {len(posts)}）")
        conn.commit()
        if len(posts) >= max_posts:
            log(f"  达到目标帖子数 {max_posts}，停止扩充关键词")
            break
        time.sleep(C.REQUEST_SLEEP)

    posts = posts[:max_posts]
    log(f"  [帖子] {version} 入库 {len(posts)} 帖")

    # 评论：按楼层数降序，把请求预算花在热帖
    posts.sort(key=lambda x: x["reply_num"], reverse=True)
    n_comments = 0
    log(f"  [评论] 目标 {reply_target} 条，按热度降序抓")
    for i, p in enumerate(posts, 1):
        if n_comments >= reply_target:
            break
        if p["reply_num"] < C.REPLY_MIN_COUNT:
            continue
        for c in fetch_replies(sess, p["post_id"], version, C.REPLY_MAX_PAGES):
            if len(c["content_text"]) < 4:
                continue
            upsert_comment(conn, c)
            n_comments += 1
        if i % 10 == 0:
            conn.commit()
            log(f"    评论 {n_comments}/{reply_target}（已处理 {i} 帖）")
        time.sleep(C.REQUEST_SLEEP)

    conn.commit()
    log(f"  [完成] {version}: {len(posts)} 帖 / {n_comments} 条评论")
    return len(posts), n_comments


# ---------------- B站：热度信号 ----------------

_BILI_MIX = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
             33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
             61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62,
             11, 36, 20, 34, 44, 52]


def _bili_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
        "Referer": "https://www.bilibili.com",
    })
    s.get("https://www.bilibili.com", timeout=20)
    return s


def _bili_mixin(sess):
    nav = sess.get("https://api.bilibili.com/x/web-interface/nav", timeout=20).json()
    img = ((nav.get("data") or {}).get("wbi_img") or {})
    ik = img.get("img_url", "").rsplit("/", 1)[-1].split(".")[0]
    sk = img.get("sub_url", "").rsplit("/", 1)[-1].split(".")[0]
    raw = ik + sk
    return "".join(raw[i] for i in _BILI_MIX if i < len(raw))[:32]


def _bili_sign(params: dict, mixin: str) -> dict:
    p = dict(params)
    p["wts"] = int(time.time())
    q = "&".join(f"{urllib.parse.quote(str(k))}={urllib.parse.quote(str(v))}"
                 for k, v in sorted(p.items()))
    p["w_rid"] = hashlib.md5((q + mixin).encode()).hexdigest()
    return p


def collect_bilibili(conn, version: str, keyword: str, limit: int, log=print):
    """只采视频元数据（播放/弹幕/评论数），不做文本。"""
    try:
        sess = _bili_session()
        mixin = _bili_mixin(sess)
        if len(mixin) != 32:
            log("  [B站] mixin key 获取失败，跳过")
            return 0
        n = 0
        for pn in (1, 2):
            params = _bili_sign({"search_type": "video", "keyword": keyword,
                                 "order": "totalrank", "page": pn}, mixin)
            r = sess.get("https://api.bilibili.com/x/web-interface/wbi/search/type",
                         params=params, timeout=20).json()
            for v in ((r.get("data") or {}).get("result") or []):
                if n >= limit:
                    break
                upsert_video(conn, {
                    "bvid": v.get("bvid"),
                    "version": version,
                    "title": re.sub(r"<[^>]+>", "", v.get("title") or ""),
                    "play": v.get("play") or 0,
                    "danmaku": v.get("video_review") or 0,
                    "review": v.get("review") or 0,
                    "pubdate": datetime.fromtimestamp(v["pubdate"]).isoformat(timespec="seconds")
                               if v.get("pubdate") else "",
                    "author": v.get("author") or "",
                })
                n += 1
            time.sleep(1.2)
        conn.commit()
        log(f"  [B站] {version}: {n} 个视频")
        return n
    except Exception as e:
        log(f"  [B站] 异常，跳过（不影响主流程）: {e}")
        return 0
