#!/usr/bin/env python3
"""Generate real live GitHub Stats, Top Languages, and Medium Blog Bento SVGs.

Uses only the Python 3 standard library.
- In GitHub Actions: reads GITHUB_TOKEN and GITHUB_REPOSITORY_OWNER (or --user)
  to fetch live contribution metrics & language byte counts via GraphQL, and
  fetches the latest 3 posts from Medium RSS.
- With --init-placeholders: writes honest initial stats/langs SVGs (no fake
  numbers) plus blog card SVGs seeded from existing Medium URLs.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
README = ROOT / "README.md"

DEFAULT_MEDIUM_FEED = "https://medium.com/feed/@fardee.useng"
FALLBACK_LANG_COLORS = {
    "TypeScript": "#38BDF8",
    "JavaScript": "#FBBF24",
    "CSS": "#A855F7",
    "SCSS": "#EC4899",
    "HTML": "#F97316",
    "Python": "#34D399",
    "Vue": "#10B981",
    "Go": "#22D3EE",
    "Rust": "#FB923C",
    "Shell": "#94A3B8",
}

SEED_POSTS = [
    {
        "title": "ทำไมไม่ควรเก็บ Secret Key ใน Frontend และไฟล์ .env",
        "url": "https://medium.com/@fardee.useng/%E0%B8%97%E0%B8%B3%E0%B9%84%E0%B8%A1%E0%B9%84%E0%B8%A1%E0%B9%88%E0%B8%84%E0%B8%A7%E0%B8%A3%E0%B9%80%E0%B8%81%E0%B9%87%E0%B8%9A-secret-key-%E0%B9%83%E0%B8%99-frontend-%E0%B9%81%E0%B8%A5%E0%B8%B0%E0%B9%84%E0%B8%9F%E0%B8%A5%E0%B9%8C-env-5a45db0a8de1?source=rss-1e8648f22efd------2",
        "meta": "Security · Frontend",
    },
    {
        "title": "Clickjacking คืออะไร? วิธีป้องกันด้วย X-Frame-Options และ CSP",
        "url": "https://medium.com/@fardee.useng/clickjacking-%E0%B8%84%E0%B8%B7%E0%B8%AD%E0%B8%AD%E0%B8%B0%E0%B9%84%E0%B8%A3-%E0%B8%A7%E0%B8%B4%E0%B8%98%E0%B8%B5%E0%B8%9B%E0%B9%89%E0%B8%AD%E0%B8%87%E0%B8%81%E0%B8%B1%E0%B8%99%E0%B8%94%E0%B9%89%E0%B8%A7%E0%B8%A2-x-frame-options-%E0%B9%81%E0%B8%A5%E0%B8%B0-csp-b950b6762d9d?source=rss-1e8648f22efd------2",
        "meta": "Security · CSP",
    },
    {
        "title": "Content Security Policy (CSP) คืออะไร พร้อมตัวอย่าง Next.js",
        "url": "https://medium.com/@fardee.useng/content-security-policy-csp-%E0%B8%84%E0%B8%B7%E0%B8%AD%E0%B8%AD%E0%B8%B0%E0%B9%84%E0%B8%A3-%E0%B8%9E%E0%B8%A3%E0%B9%89%E0%B8%AD%E0%B8%A1%E0%B8%95%E0%B8%B1%E0%B8%A7%E0%B8%AD%E0%B8%A2%E0%B9%88%E0%B8%B2%E0%B8%87-next-js-4109de46987e?source=rss-1e8648f22efd------2",
        "meta": "Next.js · Security",
    },
]

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
    pullRequests {
      totalCount
    }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes {
        stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
"""


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def fetch_github_data(username: str, token: str) -> dict:
    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-cards-updater",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    if "errors" in data:
        raise RuntimeError(f"GitHub GraphQL errors: {data['errors']}")

    user = data["data"]["user"]
    contrib = user["contributionsCollection"]
    calendar = contrib["contributionCalendar"]

    commits = int(contrib.get("totalCommitContributions", 0)) + int(
        contrib.get("restrictedContributionsCount", 0)
    )
    prs = int(user["pullRequests"]["totalCount"])

    repos = user["repositories"]["nodes"]
    stars = sum(int(r.get("stargazerCount", 0)) for r in repos)

    # Weekly series for sparkline (last 28 weeks for crisp curve, or all 52 weeks)
    weeks = calendar.get("weeks", [])
    weekly_counts = [
        sum(int(d.get("contributionCount", 0)) for d in w.get("contributionDays", []))
        for w in weeks
    ]

    # Longest streak & current streak from daily calendar
    all_days = [d for w in weeks for d in w.get("contributionDays", [])]
    longest = 0
    running = 0
    for d in all_days:
        if int(d.get("contributionCount", 0)) > 0:
            running += 1
            if running > longest:
                longest = running
        else:
            running = 0

    current = 0
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    yesterday_str = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    for d in reversed(all_days):
        cnt = int(d.get("contributionCount", 0))
        date_str = d.get("date", "")
        if cnt > 0:
            current += 1
        elif date_str in (today_str, yesterday_str) and current == 0:
            continue
        else:
            break

    streak = current if current > 0 else longest
    streak_label = "Day Streak 🔥" if current > 0 else "Best Streak 🔥"

    # Byte-weighted language totals
    lang_sizes: dict[str, int] = {}
    lang_colors: dict[str, str] = {}
    for repo in repos:
        for edge in repo.get("languages", {}).get("edges", []):
            name = edge["node"]["name"]
            size = int(edge.get("size", 0))
            if size <= 0:
                continue
            lang_sizes[name] = lang_sizes.get(name, 0) + size
            if name not in lang_colors:
                lang_colors[name] = edge["node"].get("color") or FALLBACK_LANG_COLORS.get(name, "#818CF8")

    sorted_langs = sorted(lang_sizes.items(), key=lambda x: x[1], reverse=True)
    total_bytes = sum(s for _, s in sorted_langs) or 1
    top_langs = []
    for name, size in sorted_langs[:5]:
        pct = round(size * 100 / total_bytes)
        if pct == 0:
            continue
        top_langs.append({"name": name, "pct": pct, "color": lang_colors.get(name, "#818CF8")})

    # Normalize percentages to sum to 100
    if top_langs:
        diff = 100 - sum(l["pct"] for l in top_langs)
        top_langs[0]["pct"] += diff

    return {
        "commits": commits,
        "stars": stars,
        "prs": prs,
        "streak": streak,
        "streak_label": streak_label,
        "weekly": weekly_counts,
        "langs": top_langs,
        "synced": True,
    }


def smooth_sparkline_paths(values: list[int], x0: float, x1: float, y_top: float, y_bottom: float) -> tuple[str, str]:
    if not values or max(values) == 0:
        mid = y_bottom - 8
        line = f"M{x0:.1f},{mid:.1f} C{x0 + 160:.1f},{mid:.1f} {x1 - 160:.1f},{mid - 14:.1f} {x1:.1f},{mid - 10:.1f}"
        area = f"{line} L{x1:.1f},{y_bottom:.1f} L{x0:.1f},{y_bottom:.1f} Z"
        return line, area

    max_v = max(values)
    n = len(values)
    pts = []
    for i, v in enumerate(values):
        x = x0 + (x1 - x0) * (i / max(n - 1, 1))
        ratio = v / max_v
        y = y_bottom - ratio * (y_bottom - y_top)
        pts.append((x, y))

    d = [f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for i in range(1, len(pts)):
        x_prev, y_prev = pts[i - 1]
        x_cur, y_cur = pts[i]
        cx = (x_prev + x_cur) / 2
        d.append(f"C{cx:.1f},{y_prev:.1f} {cx:.1f},{y_cur:.1f} {x_cur:.1f},{y_cur:.1f}")

    line = " ".join(d)
    area = f"{line} L{x1:.1f},{y_bottom:.1f} L{x0:.1f},{y_bottom:.1f} Z"
    return line, area


def render_stats_svg(stats: dict, theme: str) -> str:
    dark = theme == "dark"
    bg = "#111622" if dark else "#FFFFFF"
    title_c = "#F8FAFC" if dark else "#0F172A"
    num_c = "#F8FAFC" if dark else "#0F172A"
    lbl_c = "#94A3B8" if dark else "#64748B"
    sub_c = "#64748B" if dark else "#94A3B8"
    line_c = "#34D399" if dark else "#10B981"
    line_c2 = "#22D3EE" if dark else "#0EA5E9"
    grid_c = "#1E293B" if dark else "#F1F5F9"
    stop_op = "0.28" if dark else "0.20"

    synced = stats.get("synced", False)
    commits_s = f"{stats['commits']:,}" if synced else "—"
    stars_s = f"{stats['stars']:,}" if synced else "—"
    prs_s = f"{stats['prs']:,}" if synced else "—"
    streak_s = f"{stats['streak']:,}" if synced else "—"
    streak_lbl = stats.get("streak_label", "Day Streak 🔥")
    footer_note = (
        f"Updated {datetime.now(timezone.utc).strftime('%b %Y')}"
        if synced
        else "Live data syncs automatically via GitHub Actions"
    )

    line_d, area_d = smooth_sparkline_paths(
        stats.get("weekly", []), x0=18, x1=522, y_top=104, y_bottom=164
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="540" height="176" viewBox="0 0 540 176" fill="none" role="img" aria-label="GitHub Stats and Activity">
  <defs>
    <clipPath id="st-clip"><rect x="1.5" y="1.5" width="537" height="173" rx="14" /></clipPath>
    <linearGradient id="st-border" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#22D3EE" stop-opacity="0.78" />
      <stop offset="50%" stop-color="#6366F1" stop-opacity="0.55" />
      <stop offset="100%" stop-color="#34D399" stop-opacity="0.78" />
    </linearGradient>
    <linearGradient id="st-stroke" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{line_c2}" />
      <stop offset="100%" stop-color="{line_c}" />
    </linearGradient>
    <linearGradient id="st-fill" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{line_c}" stop-opacity="{stop_op}" />
      <stop offset="100%" stop-color="{line_c}" stop-opacity="0" />
    </linearGradient>
  </defs>
  <style>
    .sans {{ font-family: 'SF Pro Display', 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif; }}
    .mono {{ font-family: 'JetBrains Mono', 'Fira Code', 'SF Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }}
  </style>
  <g clip-path="url(#st-clip)">
    <rect x="1.5" y="1.5" width="537" height="173" fill="{bg}" />
    <line x1="20" y1="134" x2="520" y2="134" stroke="{grid_c}" stroke-width="1" stroke-dasharray="3 4" />
    <line x1="20" y1="164" x2="520" y2="164" stroke="{grid_c}" stroke-width="1" />

    <text x="20" y="28" class="sans" font-size="13.5" font-weight="700" fill="{title_c}">GitHub Stats &amp; Activity</text>
    <text x="520" y="28" text-anchor="end" class="mono" font-size="9.5" fill="{sub_c}">{esc(footer_note)}</text>

    <!-- KPI Row -->
    <g transform="translate(20, 44)">
      <text x="0" y="24" class="sans" font-size="23" font-weight="800" fill="{num_c}">{esc(commits_s)}</text>
      <text x="0" y="40" class="sans" font-size="10.2" fill="{lbl_c}">Commits</text>

      <text x="122" y="24" class="sans" font-size="23" font-weight="800" fill="{num_c}">{esc(stars_s)}</text>
      <text x="122" y="40" class="sans" font-size="10.2" fill="{lbl_c}">Stars</text>

      <text x="234" y="24" class="sans" font-size="23" font-weight="800" fill="{num_c}">{esc(prs_s)}</text>
      <text x="234" y="40" class="sans" font-size="10.2" fill="{lbl_c}">PRs</text>

      <text x="348" y="24" class="sans" font-size="23" font-weight="800" fill="{num_c}">{esc(streak_s)}</text>
      <text x="348" y="40" class="sans" font-size="10.2" fill="{lbl_c}">{esc(streak_lbl)}</text>
    </g>

    <!-- Contribution Sparkline Area -->
    <path d="{area_d}" fill="url(#st-fill)" />
    <path d="{line_d}" fill="none" stroke="url(#st-stroke)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" />
  </g>
  <rect x="1.5" y="1.5" width="537" height="173" rx="14" fill="none" stroke="url(#st-border)" stroke-width="1.4" />
</svg>
"""


def render_langs_svg(langs: list[dict], theme: str, synced: bool) -> str:
    dark = theme == "dark"
    bg = "#111622" if dark else "#FFFFFF"
    title_c = "#F8FAFC" if dark else "#0F172A"
    lbl_c = "#CBD5E1" if dark else "#334155"
    pct_c = "#F8FAFC" if dark else "#0F172A"
    track_c = "#1E293B" if dark else "#E2E8F0"
    sub_c = "#64748B" if dark else "#94A3B8"

    cx, cy, r = 74, 102, 38
    circ = 2 * math.pi * r

    segments_svg = []
    legend_svg = []

    if synced and langs:
        offset = 0.0
        for idx, lang in enumerate(langs[:5]):
            seg_len = circ * (lang["pct"] / 100.0)
            color = lang["color"]
            segments_svg.append(
                f'    <circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{esc(color)}" '
                f'stroke-width="15" stroke-dasharray="{seg_len:.2f} {circ - seg_len:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})" />'
            )
            offset += seg_len
            ly = 62 + idx * 22
            legend_svg.append(
                f'    <circle cx="144" cy="{ly - 4}" r="4.2" fill="{esc(color)}" />\n'
                f'    <text x="155" y="{ly}" class="sans" font-size="11" fill="{lbl_c}">{esc(lang["name"])}</text>\n'
                f'    <text x="326" y="{ly}" text-anchor="end" class="mono" font-size="11" font-weight="700" fill="{pct_c}">{lang["pct"]}%</text>'
            )
        center_text = "CODE"
    else:
        placeholder_segs = [
            (0.38, "#38BDF8"),
            (0.26, "#818CF8"),
            (0.20, "#FBBF24"),
            (0.16, "#A855F7"),
        ]
        offset = 0.0
        for frac, color in placeholder_segs:
            seg_len = circ * frac
            segments_svg.append(
                f'    <circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" stroke-opacity="0.45" '
                f'stroke-width="15" stroke-dasharray="{seg_len:.2f} {circ - seg_len:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})" />'
            )
            offset += seg_len
        legend_svg.append(
            f'    <text x="144" y="96" class="sans" font-size="11.5" font-weight="600" fill="{lbl_c}">Awaiting first sync</text>\n'
            f'    <text x="144" y="114" class="mono" font-size="9.5" fill="{sub_c}">Updates automatically</text>\n'
            f'    <text x="144" y="128" class="mono" font-size="9.5" fill="{sub_c}">via GitHub Actions</text>'
        )
        center_text = "SYNC"

    segs = "\n".join(segments_svg)
    legend = "\n".join(legend_svg)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="348" height="176" viewBox="0 0 348 176" fill="none" role="img" aria-label="Top Languages">
  <defs>
    <clipPath id="lg-clip"><rect x="1.5" y="1.5" width="345" height="173" rx="14" /></clipPath>
    <linearGradient id="lg-border" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#6366F1" stop-opacity="0.72" />
      <stop offset="50%" stop-color="#A855F7" stop-opacity="0.72" />
      <stop offset="100%" stop-color="#EC4899" stop-opacity="0.72" />
    </linearGradient>
  </defs>
  <style>
    .sans {{ font-family: 'SF Pro Display', 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Helvetica, Arial, sans-serif; }}
    .mono {{ font-family: 'JetBrains Mono', 'Fira Code', 'SF Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }}
  </style>
  <g clip-path="url(#lg-clip)">
    <rect x="1.5" y="1.5" width="345" height="173" fill="{bg}" />
    <text x="20" y="28" class="sans" font-size="13.5" font-weight="700" fill="{title_c}">Top Languages</text>

    <!-- Donut Chart -->
    <circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{track_c}" stroke-width="15" />
{segs}
    <text x="{cx}" y="{cy + 4}" text-anchor="middle" class="mono" font-size="9.5" font-weight="700" letter-spacing="0.8" fill="{sub_c}">{center_text}</text>

    <!-- Legend -->
{legend}
  </g>
  <rect x="1.5" y="1.5" width="345" height="173" rx="14" fill="none" stroke="url(#lg-border)" stroke-width="1.4" />
</svg>
"""


def fetch_medium_posts(feed_url: str) -> list[dict]:
    req = urllib.request.Request(feed_url, headers={"User-Agent": "profile-cards-updater"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}
    posts = []
    for item in root.findall("./channel/item")[:3]:
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        cats = [c.text.strip() for c in item.findall("category") if c.text]
        tag = cats[0].replace("-", " ").title() if cats else "Medium"

        body_el = item.find("content:encoded", ns)
        body = body_el.text if body_el is not None and body_el.text else ""
        plain = re.sub(r"<[^>]+>", " ", body)
        thai_chars = len(re.findall(r"[\u0E00-\u0E7F]", plain))
        eng_words = len(re.findall(r"[A-Za-z0-9]+", plain))
        mins = max(2, round(thai_chars / 650 + eng_words / 220)) if plain.strip() else 4

        posts.append({"title": title, "url": url, "meta": f"{tag} · {mins} min read"})
    return posts


def wrap_title(title: str, max_units: int = 34) -> tuple[str, str]:
    """Wrap Thai/English title into at most 2 crisp lines."""
    def units(s: str) -> float:
        # Thai combining marks take 0 width; Latin uppercase ~1, lowercase ~0.8
        total = 0.0
        for ch in s:
            code = ord(ch)
            if 0x0E31 <= code <= 0x0E3A or 0x0E47 <= code <= 0x0E4E:
                continue
            elif 0x0E00 <= code <= 0x0E7F:
                total += 0.92
            else:
                total += 0.85
        return total

    words = title.split(" ")
    line1, line2 = "", ""
    idx = 0
    while idx < len(words):
        cand = f"{line1} {words[idx]}".strip()
        if units(cand) <= max_units or not line1:
            line1 = cand
            idx += 1
        else:
            break

    rest = " ".join(words[idx:]).strip()
    if rest:
        if units(rest) > max_units + 2:
            acc = ""
            for ch in rest:
                if units(acc + ch) > max_units:
                    break
                acc += ch
            line2 = acc.rstrip() + "…"
        else:
            line2 = rest
    return line1, line2


def render_blog_svg(post: dict, theme: str, idx: int) -> str:
    dark = theme == "dark"
    bg = "#111622" if dark else "#FFFFFF"
    border = "#263042" if dark else "#E2E8F0"
    title_c = "#F1F5F9" if dark else "#0F172A"
    meta_c = "#94A3B8" if dark else "#64748B"
    accents = ["#38BDF8", "#A855F7", "#34D399"]
    accent = accents[(idx - 1) % len(accents)]

    l1, l2 = wrap_title(post["title"], max_units=33)
    if l2:
        text_block = (
            f'    <text x="16" y="34" class="sans" font-size="11.6" font-weight="700" fill="{title_c}">{esc(l1)}</text>\n'
            f'    <text x="16" y="51" class="sans" font-size="11.6" font-weight="700" fill="{title_c}">{esc(l2)}</text>'
        )
    else:
        text_block = f'    <text x="16" y="42" class="sans" font-size="11.8" font-weight="700" fill="{title_c}">{esc(l1)}</text>'

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="292" height="90" viewBox="0 0 292 90" fill="none" role="img" aria-label="{esc(post['title'])}">
  <defs>
    <clipPath id="b{idx}c"><rect x="1" y="1" width="290" height="88" rx="11" /></clipPath>
  </defs>
  <style>
    .sans {{ font-family: 'SF Pro Display', 'Noto Sans Thai', 'Thonburi', 'Sukhumvit Set', 'Segoe UI', -apple-system, BlinkMacSystemFont, Roboto, Arial, sans-serif; }}
  </style>
  <g clip-path="url(#b{idx}c)">
    <rect x="1" y="1" width="290" height="88" fill="{bg}" />
    <rect x="16" y="1" width="44" height="2.4" rx="1.2" fill="{accent}" />
{text_block}
    <text x="16" y="73" class="sans" font-size="9.6" font-weight="500" fill="{meta_c}">{esc(post['meta'])}</text>
    <text x="276" y="73" text-anchor="end" class="sans" font-size="10.5" font-weight="700" fill="{accent}">↗</text>
  </g>
  <rect x="1" y="1" width="290" height="88" rx="11" fill="none" stroke="{border}" stroke-width="1.2" />
</svg>
"""


def update_readme_blog_links(posts: list[dict]) -> None:
    if not README.exists() or len(posts) < 1:
        return
    content = README.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(<!-- BLOG-CARDS:START -->)(.*?)(<!-- BLOG-CARDS:END -->)",
        re.DOTALL,
    )
    if not pattern.search(content):
        return

    parts = []
    for i, post in enumerate(posts[:3], start=1):
        safe_url = esc(post["url"])
        safe_alt = esc(post["title"])
        parts.append(
            f'<a href="{safe_url}" target="_blank">'
            f'<picture>'
            f'<source media="(prefers-color-scheme: dark)" srcset="./assets/blog-{i}-dark.svg" />'
            f'<source media="(prefers-color-scheme: light)" srcset="./assets/blog-{i}-light.svg" />'
            f'<img src="./assets/blog-{i}-dark.svg" width="32.5%" alt="{safe_alt}" />'
            f'</picture></a>'
        )
    joined = "&nbsp;".join(parts)
    new_block = f"<!-- BLOG-CARDS:START -->\n<p align=\"center\">{joined}</p>\n<!-- BLOG-CARDS:END -->"
    updated = pattern.sub(lambda _: new_block, content, count=1)
    if updated != content:
        README.write_text(updated, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default=os.environ.get("GITHUB_REPOSITORY_OWNER", "FardeeUseng"))
    parser.add_argument("--feed", default=DEFAULT_MEDIUM_FEED)
    parser.add_argument("--init-placeholders", action="store_true")
    args = parser.parse_args()

    ASSETS.mkdir(parents=True, exist_ok=True)

    if args.init_placeholders:
        stats = {"commits": 0, "stars": 0, "prs": 0, "streak": 0, "weekly": [], "langs": [], "synced": False}
        posts = SEED_POSTS
    else:
        token = os.environ.get("GITHUB_TOKEN", "")
        if token:
            try:
                stats = fetch_github_data(args.user, token)
                print(f"Fetched live stats for {args.user}: commits={stats['commits']} stars={stats['stars']} prs={stats['prs']} streak={stats['streak']}")
            except Exception as exc:
                print(f"WARNING: Failed to fetch GitHub stats: {exc}", file=sys.stderr)
                stats = None
        else:
            print("WARNING: GITHUB_TOKEN not set; skipping stats update.", file=sys.stderr)
            stats = None

        try:
            posts = fetch_medium_posts(args.feed)
            print(f"Fetched {len(posts)} Medium posts from {args.feed}")
        except Exception as exc:
            print(f"WARNING: Failed to fetch Medium RSS: {exc}", file=sys.stderr)
            posts = None

    if stats is not None:
        for theme in ("dark", "light"):
            (ASSETS / f"stats-{theme}.svg").write_text(render_stats_svg(stats, theme), encoding="utf-8")
            (ASSETS / f"langs-{theme}.svg").write_text(
                render_langs_svg(stats.get("langs", []), theme, stats.get("synced", False)), encoding="utf-8"
            )

    if posts:
        for i, post in enumerate(posts[:3], start=1):
            for theme in ("dark", "light"):
                (ASSETS / f"blog-{i}-{theme}.svg").write_text(render_blog_svg(post, theme, i), encoding="utf-8")
        update_readme_blog_links(posts[:3])

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
