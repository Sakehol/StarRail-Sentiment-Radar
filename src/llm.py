# -*- coding: utf-8 -*-
"""LLM 抽象层：可插拔 provider + 限速 + 容错 JSON 解析 + 成本记录。

设计要点：
1. provider 可插拔 —— 换模型只改 config，不动业务代码。
2. 限速优先 —— 免费额度是「1 次/45 秒」，所以策略是「大批量 + 串行 + 定速」，
   而不是「小批量 + 高并发」。这个取舍直接决定 1200 条要跑 15 小时还是 30 分钟。
3. JSON 容错 —— LLM 输出 JSON 的失败率高得惊人（截断/多说话/中文引号），
   必须做四层兜底：直接 parse -> 提取 ```json 块 -> 括号截取 -> 单条重试。
4. 成本可观测 —— 每次调用记录 token，报告里能给出"跑一次多少钱"。
"""
import json
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from . import config as C
from .store import log_llm


class LLMError(Exception):
    pass


class RateLimited(LLMError):
    """命中服务端限流（402/429/503），需要等待后重试。"""


_rate_lock = threading.Lock()
_last_call_at = [0.0]


def _wait_turn():
    """全局定速：保证相邻两次请求间隔不小于 LLM_MIN_INTERVAL。"""
    interval = getattr(C, "LLM_MIN_INTERVAL", 0.0)
    if interval <= 0:
        return
    with _rate_lock:
        gap = time.time() - _last_call_at[0]
        if gap < interval:
            time.sleep(interval - gap)
        _last_call_at[0] = time.time()


def _cfg():
    name = C.LLM_PROVIDER
    cfg = C.LLM_CONFIG.get(name)
    if not cfg:
        raise LLMError(f"未知 provider: {name}")
    return name, cfg


def chat(messages, temperature=0.2, max_tokens=1200, response_json=False,
         nonce=None):
    """单次调用。返回 (text, usage_dict)。

    402/429/503 视为限流：等待一个窗口后重试，最多 max_retry 次。
    """
    name, cfg = _cfg()
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if response_json and name != "pollinations":
        payload["response_format"] = {"type": "json_object"}

    last_err = ""
    for attempt in range(cfg["max_retry"]):
        # 非首次尝试时注入 nonce，绕开服务端对相同 body 的缓存
        if attempt > 0 or nonce:
            p = dict(payload)
            msgs = [dict(m) for m in messages]
            tag = nonce if nonce else f"{random.random():.6f}"
            msgs[-1]["content"] = msgs[-1]["content"] + f"\n\n[req-{tag}]"
            p["messages"] = msgs
        else:
            p = payload
        try:
            _wait_turn()
            r = requests.post(cfg["base_url"], headers=headers, json=p,
                              timeout=cfg["timeout"])
            if r.status_code in (402, 429, 503):
                last_err = f"HTTP {r.status_code}: {r.text[:160]}"
                time.sleep(min(60, 20 * (attempt + 1)))
                continue
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}: {r.text[:160]}"
                time.sleep(2 * (attempt + 1))
                continue
            j = r.json()
            text = (j["choices"][0]["message"].get("content") or "").strip()
            usage = j.get("usage") or {}
            if not text:
                last_err = "空响应"
                continue
            return text, usage
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            time.sleep(2 * (attempt + 1))
    raise LLMError(last_err)


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def parse_json(text, expect="list"):
    """四层 JSON 容错解析。LLM 输出不可信，这是必要工程。"""
    if not text:
        raise LLMError("空响应")
    t = text.strip()

    # 1) 直接解析
    try:
        return json.loads(t)
    except Exception:
        pass

    # 2) 提取 ```json 代码块
    m = _FENCE_RE.search(t)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except Exception:
            pass

    # 3) 括号截取：找第一个 { 或 [ 到最后一个对应括号
    for opener, closer in (("[", "]"), ("{", "}")):
        i, j = t.find(opener), t.rfind(closer)
        if i != -1 and j > i:
            frag = t[i:j + 1]
            frag = frag.replace("，", ",").replace("：", ":")  # 中文标点误用
            try:
                return json.loads(frag)
            except Exception:
                # 3b) 修尾逗号
                frag2 = re.sub(r",\s*([}\]])", r"\1", frag)
                try:
                    return json.loads(frag2)
                except Exception:
                    pass
    raise LLMError(f"JSON 解析失败: {t[:160]}")


def classify_batch(items, system_prompt, build_user_prompt, parse_item,
                   stage="classify", batch_size=None, concurrency=None,
                   log=print, conn=None, on_batch=None):
    """批量分类。

    items: 待处理列表
    build_user_prompt(items_subset) -> prompt 字符串
    parse_item(obj, idx) -> dict | None   把 LLM 输出项转成结果
    on_batch(out_dict) -> None            每批完成后的回调（用于增量落库，
                                          中途被杀也不丢已完成的结果）
    返回 ({item_id: result_dict}, meta)

    关键：batch_size 要大、concurrency 要小 —— 免费额度按"次"计费，
    一次塞 24 条比一次塞 8 条快 3 倍且不额外消耗额度。
    """
    name, cfg = _cfg()
    bs = batch_size or C.LLM_BATCH_SIZE
    workers = max(1, concurrency or C.LLM_CONCURRENCY)
    batches = [items[i:i + bs] for i in range(0, len(items), bs)]
    results, failed = {}, 0
    t0 = time.time()

    def work(batch):
        prompt = build_user_prompt(batch)
        text, usage = chat(
            [{"role": "system", "content": system_prompt},
             {"role": "user", "content": prompt}],
            max_tokens=min(8000, 110 * len(batch) + 500),
            nonce=abs(hash(prompt)) % 10 ** 8,
        )
        data = parse_json(text)
        if isinstance(data, dict):
            # 有些模型会包一层 {"results": [...]}
            for key in ("results", "data", "items", "list"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
            else:
                data = [data]
        out = {}
        # 用 LLM 返回的 i 字段定位，而不是按顺序对齐 —— 模型可能漏项
        for obj in data:
            if not isinstance(obj, dict):
                continue
            try:
                idx = int(obj.get("i", -1))
            except (TypeError, ValueError):
                idx = -1
            if 0 <= idx < len(batch):
                try:
                    r = parse_item(obj, idx)
                    if r:
                        out[batch[idx]["item_id"]] = r
                except Exception:
                    pass
        return out, usage, len(data)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(work, b): b for b in batches}
        done = 0
        for f in as_completed(futs):
            done += 1
            try:
                out, usage, n = f.result()
                results.update(out)
                if on_batch is not None and out:
                    try:
                        on_batch(out)
                    except Exception as e:
                        log(f"    落库回调失败: {str(e)[:100]}")
                if conn is not None:
                    log_llm(conn, name, cfg["model"], stage,
                            int(usage.get("prompt_tokens") or 0),
                            int(usage.get("completion_tokens") or 0),
                            len(out), True, "")
            except Exception as e:
                failed += 1
                if conn is not None:
                    log_llm(conn, name, cfg["model"], stage, 0, 0, 0, False, str(e))
                log(f"    batch 失败: {str(e)[:120]}")
            el = time.time() - t0
            eta = el / done * (len(batches) - done)
            log(f"    进度 {done}/{len(batches)} batch, 成功 {len(results)} 条, "
                f"{el:.0f}s, 预估剩余 {eta / 60:.1f}min")
    return results, {"batches": len(batches), "failed_batches": failed,
                     "elapsed": round(time.time() - t0, 1)}
