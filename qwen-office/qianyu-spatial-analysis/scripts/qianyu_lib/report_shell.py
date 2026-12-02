"""Shared branding, introduction, and attribution for Qianyu HTML reports."""
import base64
from html import escape
from pathlib import Path


_ASSETS = Path(__file__).resolve().parents[2] / "assets"
_PLATFORM_URL = "https://lbs.amap.com/"
_MARKET_URL = "https://lbs.amap.com/ai/skillzone"
_QIANYU_URL = "https://lbsai.amap.com/home"
_EXTERNAL = 'target="_blank" rel="noopener noreferrer"'
_ARROW = '<span aria-hidden="true">↗</span>'


def shell_parts(title, label, *, region="", has_basemap=False, attribution="分析数据来自高德千舆"):
    """Return the shell fragments with all user-facing values escaped."""
    brand = _ASSETS / "brand"
    logo = base64.b64encode((brand / "amap-open-platform.svg").read_bytes()).decode("ascii")
    icon = escape((brand / "qianyu-icon.txt").read_text(encoding="ascii").strip(), quote=True)
    masthead = f"""<header class="qianyu-report-masthead">
  <div class="qianyu-report-container">
    <a class="qianyu-report-brand" href="{_PLATFORM_URL}" {_EXTERNAL}>
      <img src="data:image/svg+xml;base64,{logo}" alt="高德开放平台" width="141" height="24">
    </a>
    <a class="qianyu-report-market" href="{_MARKET_URL}" {_EXTERNAL}>Skill 市场 {_ARROW}</a>
  </div>
</header>"""
    region_markup = f"<span>{escape(region)}</span>" if region else ""
    intro = f"""<header class="qianyu-report-hero">
  <div class="qianyu-report-meta"><strong>{escape(label)}</strong>{region_markup}</div>
  <h1>{escape(title)}</h1>
</header>
<section class="qianyu-report-intro" aria-labelledby="qianyu-report-skill-heading">
  <h2 id="qianyu-report-skill-heading">Skill 使用说明</h2>
  <p>在 <a href="{_QIANYU_URL}" {_EXTERNAL}><img src="data:image/png;base64,{icon}" alt="" width="14" height="14">高德千舆 {_ARROW}</a> 注册或登录，即可创建或管理 API Key、查看可用能力并管理积分（已有高德地图或高德开放平台账号可直接登录）。</p>
</section>"""
    sources = escape(attribution)
    if has_basemap:
        sources += " · 地图底图来自高德地图"
    footer = f"""<footer class="qianyu-report-footer">
  <span>{sources}</span>
  <a href="{_QIANYU_URL}" {_EXTERNAL}>了解千舆空间分析能力 {_ARROW}</a>
</footer>"""
    return {
        "SHELL_CSS": (_ASSETS / "templates" / "report-shell.css.txt").read_text(encoding="utf-8"),
        "SHELL_MASTHEAD": masthead,
        "SHELL_INTRO": intro,
        "SHELL_FOOTER": footer,
    }
