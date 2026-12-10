# -*- coding: utf-8 -*-
"""把 Markdown 周报渲染成可直接在浏览器打开的单文件 HTML。

为什么单独做这一步：
    报告是给人看的。.md 在别人的电脑上大概率是纯文本，
    表格和图片全散掉。所以要有一个「双击就能看」的版本。

设计约束：
    1. 单文件（图片 base64 内联），方便发邮件/上传，不依赖目录结构。
    2. 不引入 CDN，离线可看。
    3. 中文排版优先：正文字号、行高、表格边框都按中文可读性调。

用法：
    python -m src.run_html
"""
import base64
import re
from pathlib import Path

import markdown

from . import config as C

CSS = """
:root{
  --fg:#1f2328; --muted:#57606a; --line:#d0d7de; --bg:#ffffff;
  --accent:#0b5fff; --warn:#bf8700; --bad:#cf222e; --good:#1a7f37;
}
*{box-sizing:border-box}
body{
  margin:0; padding:48px 24px 96px; background:#f6f8fa; color:var(--fg);
  font-family:"Microsoft YaHei","PingFang SC","Hiragino Sans GB",
              "Source Han Sans SC","Noto Sans CJK SC",-apple-system,sans-serif;
  font-size:15.5px; line-height:1.85; letter-spacing:.01em;
}
.page{
  max-width:900px; margin:0 auto; background:var(--bg); padding:56px 64px 72px;
  border:1px solid var(--line); border-radius:10px;
  box-shadow:0 1px 3px rgba(27,31,36,.04);
}
h1{
  font-size:30px; line-height:1.4; margin:0 0 8px; padding-bottom:18px;
  border-bottom:3px solid var(--fg); font-weight:700;
}
h2{
  font-size:21px; margin:52px 0 18px; padding-left:12px;
  border-left:5px solid var(--accent); font-weight:700;
}
h3{font-size:17px; margin:32px 0 12px; color:#24292f; font-weight:700}
h4{font-size:15.5px; margin:22px 0 8px; color:var(--muted)}
p{margin:12px 0}
strong{font-weight:700; color:#0d1117}
a{color:var(--accent); text-decoration:none}
a:hover{text-decoration:underline}
ul,ol{padding-left:26px; margin:12px 0}
li{margin:6px 0}
table{
  border-collapse:collapse; width:100%; margin:20px 0; font-size:14px;
  display:block; overflow-x:auto; white-space:nowrap;
}
th,td{border:1px solid var(--line); padding:9px 13px; text-align:left}
th{background:#f6f8fa; font-weight:700; white-space:nowrap}
tr:nth-child(even) td{background:#fcfcfd}
blockquote{
  margin:18px 0; padding:14px 20px; background:#f6f8fa;
  border-left:4px solid var(--muted); border-radius:0 6px 6px 0;
  color:#3d4451; font-size:14.5px;
}
blockquote p{margin:6px 0}
code{
  background:#eff1f3; padding:2px 6px; border-radius:4px;
  font-family:Consolas,"Courier New",monospace; font-size:13px;
}
pre{
  background:#f6f8fa; padding:16px 18px; border-radius:8px; overflow-x:auto;
  border:1px solid var(--line);
}
pre code{background:none; padding:0; font-size:13px; line-height:1.7}
img{
  max-width:100%; height:auto; display:block; margin:22px auto;
  border:1px solid var(--line); border-radius:8px; background:#fff;
}
hr{border:none; border-top:1px solid var(--line); margin:40px 0}
em{color:var(--muted); font-style:normal; font-size:14px}
@media print{
  body{background:#fff; padding:0; font-size:12pt}
  .page{border:none; box-shadow:none; padding:0; max-width:none}
  h2{page-break-after:avoid}
  table,img,blockquote{page-break-inside:avoid}
}
@media (max-width:720px){
  body{padding:16px 8px 48px}
  .page{padding:28px 20px 40px}
  h1{font-size:23px}
  h2{font-size:18px}
}
"""


def _inline_images(html: str, base: Path) -> str:
    """把 <img src="..."> 换成 base64 data URI，做成单文件。"""
    def repl(m):
        src = m.group(1)
        if src.startswith(("data:", "http://", "https://")):
            return m.group(0)
        p = (base / src).resolve()
        if not p.exists():
            print(f"  !! 图片缺失，跳过内联: {src}")
            return m.group(0)
        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        return m.group(0).replace(src, f"data:image/png;base64,{b64}")
    return re.sub(r'<img[^>]+src="([^"]+)"', repl, html)


def build_html(md_path: Path, out_path: Path) -> Path:
    text = md_path.read_text(encoding="utf-8")
    body = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "sane_lists", "toc"],
    )
    body = _inline_images(body, md_path.parent)
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{md_path.stem}</title>
<style>{CSS}</style>
</head>
<body>
<div class="page">
{body}
</div>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")
    return out_path


def main():
    md = C.OUTPUT / "版本舆情周报_4.7.md"
    if not md.exists():
        print(f"!! 找不到 {md}，先跑 python -m src.run_report")
        return
    out = C.OUTPUT / "版本舆情周报_4.7.html"
    build_html(md, out)
    kb = out.stat().st_size / 1024
    print(f"[HTML] {out}  ({kb:.0f} KB，图片已内联，单文件可离线打开)")


if __name__ == "__main__":
    main()
