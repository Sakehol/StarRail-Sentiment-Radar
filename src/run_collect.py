# -*- coding: utf-8 -*-
"""采集入口。

用法：
    python -m src.run_collect 47      # 只采 4.7
    python -m src.run_collect 46      # 只采 4.6 对照
    python -m src.run_collect bili    # B站热度信号
    python -m src.run_collect all     # 全部
"""
import sys

from . import config as C
from .collect import collect_bilibili, collect_miyoushe
from .store import connect, init_db, stats


def main():
    which = (sys.argv[1] if len(sys.argv) > 1 else "all").lower()
    init_db()
    with connect() as conn:
        if which in ("47", "all"):
            print("[4.7] 开始采集", flush=True)
            collect_miyoushe(conn, "4.7", C.SEARCH_KEYWORDS, C.MAX_POSTS_47,
                             C.REPLY_TARGET, C.WINDOW_47)
        if which in ("46", "all"):
            print("[4.6] 开始采集（对照组）", flush=True)
            collect_miyoushe(conn, "4.6", C.SEARCH_KEYWORDS_46, C.MAX_POSTS_46,
                             C.REPLY_TARGET_46, C.WINDOW_46)
        if which in ("bili", "all"):
            print("[B站] 热度信号", flush=True)
            collect_bilibili(conn, "4.7", C.BILI_KEYWORD, C.BILI_VIDEO_LIMIT)
            collect_bilibili(conn, "4.6", C.BILI_KEYWORD_46, C.BILI_VIDEO_LIMIT)
        print("\n=== 当前库存 ===", flush=True)
        for k, v in stats(conn).items():
            print(f"  {k}: {v}", flush=True)


if __name__ == "__main__":
    main()
