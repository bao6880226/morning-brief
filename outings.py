#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""周末去哪儿 · 西日本：每周五推送本周末活动 / 季节推荐 / 一日游 / 周末天气。
每月首个周五额外附「今月の特集」。抓取 Google News RSS + Open-Meteo -> HTML -> 邮件。
与 brief.py 完全独立，共用同一仓库的邮箱 Secrets。
"""

import os
import re
import html
import json
import time
import smtplib
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from email.headerregistry import Address
from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
NOW = datetime.now(JST)
UA = {"User-Agent": "Mozilla/5.0 (compatible; west-japan-outings/1.0)"}

WMO = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇", 51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪", 73: "中雪", 75: "大雪",
    80: "阵雨", 81: "阵雨", 82: "强阵雨", 95: "雷阵雨", 96: "雷阵雨", 99: "雷阵雨",
}

# 本周末（接下来的周六 / 周日）
_days_to_sat = (5 - NOW.weekday()) % 7
SAT = (NOW + timedelta(days=_days_to_sat)).date()
SUN = SAT + timedelta(days=1)
# 1~7 号里的周五必是当月第一个周五；FORCE_MONTHLY 供首次测试/手动补发
IS_MONTHLY = NOW.day <= 7 or os.environ.get("FORCE_MONTHLY") == "1"

CITIES = {
    "大阪": (34.6937, 135.5023),
    "京都": (35.0116, 135.7681),
    "神户": (34.6901, 135.1956),
}

# 软广 / 无关内容过滤
BLOCK_WORDS = [
    "クレジットカード", "保険", "新規入会", "番組をご紹介", "求人", "募集",
    "プレゼント企画", "口コミ", "ふるさと納税", "ふるさと割",
    "シルバーウィーク", "夏休みにおすすめ", "夏お出かけ", "夏休み",
    "ANA", "JAL連携", "株", "決算", "値上がり", "ランキングTOP",
    "QRきっぷ化", "新日本保険", "神宮", "初勝利",
]
# 必须命中「出游/活动」类词，光有地名（如体育新闻里的「神戸」）不算
ACTIVITY_WORDS = [
    "イルミネーション", "クリスマス", "紅葉", "温泉", "花火", "桜", "初詣", "初日の出",
    "イベント", "お出かけ", "日帰り", "旅", "旅行", "観光", "見頃", "ライトアップ",
    "マーケット", "マルシェ", "きっぷ", "割引", "周遊", "パス", "スポット", "絶景",
    "開催", "名所", "無料", "遊び", "おすすめ", "キャンペーン", "クーポン",
    "ハイキング", "海水浴", "雪見", "スキー", "梅", "紫陽花", "あじさい", "新緑",
]

PER_SOURCE = 3
MAX_AGE_DAYS = 14


def gn(keyword, hl="ja", gl="JP", ceid="JP:ja"):
    q = urllib.parse.quote(keyword)
    return f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"


def season_topics(month):
    """按月份返回当季游玩主题关键词，全年自动适配。"""
    table = {
        1:  ["初詣 初日の出 関西", "冬 温泉 雪見", "スキー 西日本"],
        2:  ["梅 咲き始め 関西", "節分 イベント", "バレンタイン イルミネーション"],
        3:  ["桜 開花 花見 関西", "春 お出かけ 西日本"],
        4:  ["桜 満開 花見 名所", "新緑 春の絶景 関西"],
        5:  ["GW 大型連休 お出かけ 関西", "新緑 ハイキング 西日本"],
        6:  ["紫陽花 あじさい 関西", "梅雨 屋内 お出かけ"],
        7:  ["夏祭り 花火大会 関西", "海水浴 避暑 西日本"],
        8:  ["花火大会 夏祭り 西日本", "避暑 高原 涼しい スポット"],
        9:  ["紅葉 見頃 早期 西日本", "秋 ハイキング 関西"],
        10: ["紅葉 見頃 関西", "秋祭り 収穫 イベント"],
        11: ["紅葉 ライトアップ 関西", "イルミネーション 開始 大阪"],
        12: ["イルミネーション クリスマスマーケット 関西", "冬 温泉 旅 西日本", "年末 初詣 準備 関西"],
    }
    return table.get(month, ["関西 お出かけ おすすめ", "西日本 観光 スポット"])


# ---- 数据源 ----
FEEDS = [
    ("今周末 · 活动速览", [
        ("周末活动精选", gn("関西 今週末 イベント おすすめ when:7d")),
        ("本周末日期",   gn(f"関西 イベント {SAT.month}月{SAT.day}日 {SUN.day}日 when:7d")),
        ("屋内 / 屋外",   gn("関西 今週末イベント 屋外 屋内 when:7d")),
        ("祭典 / 市集",   gn("関西 イベント マーケット 開催 when:7d")),
    ]),
    ("本季推荐 · 当季玩法", [
        (f"主题{i+1}", gn(f"{t} when:14d")) for i, t in enumerate(season_topics(NOW.month))
    ]),
    ("一日游 · 小旅行", [
        ("关西日归",   gn("関西 日帰り 旅行 おすすめ when:14d")),
        ("近畿周边",   gn("京都 奈良 神戸 和歌山 観光 おすすめ when:14d")),
        ("西日本远一点", gn("広島 岡山 四国 九州 旅行 おすすめ when:14d")),
    ]),
    ("交通 · 优惠票", [
        ("JR西日本 / 优惠券", gn("JR西日本 きっぷ 割引 周遊パス when:7d")),
        ("私铁 / 巴士",       gn("阪急 近鉄 南海 お得 きっぷ 観光 when:7d")),
    ]),
]

if IS_MONTHLY:
    FEEDS.append(("本月特辑 · 西日本深度", [
        ("中国·四国", gn("中国 四国 旅行 絶景 おすすめ when:30d")),
        ("九州方向",  gn("九州 観光 旅行 おすすめ スポット when:30d")),
        ("季节特辑",  gn(f"{season_topics(NOW.month)[0]} 特集 when:30d")),
    ]))


def fetch(url):
    """带 429 退避重试的抓取。"""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            raise
    raise RuntimeError(f"fetch failed: {url}")


def parse_date(text):
    if not text:
        return None
    for f in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
        try:
            dt = datetime.strptime(text.strip(), f)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def clean_title(t):
    t = re.sub(r"\s+", " ", (t or "")).strip()
    # Google News 标题可能带多层 " - 来源"，逐层去掉
    for _ in range(3):
        new = re.sub(r"\s+-\s+[^-]{2,40}$", "", t)
        if new == t:
            break
        t = new
    return t


def is_stale_date(title):
    """标题里写了具体日期且全部早于本周末 -> 是上周末的过期活动。"""
    hits = re.findall(r"(\d{1,2})月(\d{1,2})日", title)
    hits += re.findall(r"(\d{1,2})/(\d{1,2})", title)   # 如 "12/5・6"
    if not hits:
        return False
    for m, d in hits:
        m, d = int(m), int(d)
        year = NOW.year
        if NOW.month == 12 and m <= 3:   # 年末提及次年 1~3 月（初詣/初日の出）
            year += 1
        try:
            dt = date(year, m, d)
        except ValueError:
            return False
        if dt >= SAT:                    # 含本周末或更晚的日期 -> 有效
            return False
    return True


def collect():
    """返回 {板块: [(标题, 来源, 链接), ...]}"""
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    out = {}
    seen = set()   # 全局去重，避免同一篇在多个板块重复
    for section, sources in FEEDS:
        items = []
        for sname, url in sources:
            try:
                root = ET.fromstring(fetch(url))
            except Exception as e:
                print(f"[跳过] {section}/{sname}: {type(e).__name__}")
                continue
            n = 0
            for it in root.findall(".//item"):
                t_el, l_el, d_el = it.find("title"), it.find("link"), it.find("pubDate")
                if t_el is None or not t_el.text:
                    continue
                dt = parse_date(d_el.text) if d_el is not None else None
                if dt is not None and dt < cutoff:
                    continue
                title = clean_title(t_el.text)
                if any(w in title for w in BLOCK_WORDS):
                    continue
                if not any(w in title for w in ACTIVITY_WORDS):
                    continue
                if is_stale_date(title):
                    continue
                key = title[:28]
                if key in seen or len(title) < 8:
                    continue
                seen.add(key)
                # 从 <source> 或标题尾取来源名
                src_el = it.find("source")
                src = (src_el.text if src_el is not None and src_el.text else sname)
                if src.startswith("http"):       # 个别源给的是网址，换成域名更清爽
                    src = re.sub(r"^https?://(www\.)?", "", src).rstrip("/")
                link = (l_el.text or "") if l_el is not None else ""
                items.append((title, src, link))
                n += 1
                if n >= PER_SOURCE:
                    break
        out[section] = items
        print(f"[抓取] {section}: {len(items)} 条")
    return out


def weekend_weather():
    """返回 [(城市, 周六描述, 周日描述), ...]，并给出一句出行提示。"""
    rows, tips = [], []
    for city, (la, lo) in CITIES.items():
        u = (f"https://api.open-meteo.com/v1/forecast?latitude={la}&longitude={lo}"
             "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
             "&timezone=Asia%2FTokyo&forecast_days=7")
        try:
            d = json.loads(fetch(u).decode())["daily"]
            idx = {day: i for i, day in enumerate(d["time"])}
            cells = []
            for day in (SAT.isoformat(), SUN.isoformat()):
                i = idx.get(day)
                if i is None:
                    cells.append("—")
                    continue
                desc = WMO.get(d["weather_code"][i], "天气多变")
                lo, hi = d["temperature_2m_min"][i], d["temperature_2m_max"][i]
                pop = d["precipitation_probability_max"][i]
                cells.append(f"{desc} {lo:.0f}~{hi:.0f}℃ / 降水{pop}%")
                if pop >= 50:
                    tips.append(f"{city}周日降水概率偏高，记得带伞")
            rows.append((city, cells[0], cells[1]))
        except Exception as e:
            print(f"[天气跳过] {city}: {e}")
    return rows, tips


def render(data, weather, tips):
    P = []
    P.append("<div style='max-width:640px;margin:0 auto;font-family:-apple-system,"
             "BlinkMacSystemFont,\"Helvetica Neue\",\"PingFang SC\",\"Microsoft YaHei\",sans-serif;"
             "color:#222;line-height:1.65;padding:16px;'>")
    P.append(f"<h2 style='font-size:19px;margin:0 0 4px;'>周末去哪儿 · 西日本</h2>")
    P.append(f"<p style='color:#888;font-size:12px;margin:0 0 6px;'>"
             f"{SAT:%m月%d日}(土) – {SUN:%m月%d日}(日) · 每周五更新"
             f"{' · 本月特辑' if IS_MONTHLY else ''}</p>")
    P.append("<p style='color:#666;font-size:12px;margin:0 0 16px;background:#f5f7fa;"
             "padding:8px 10px;border-radius:6px;'>"
             "以大阪为中心，覆盖关西及西日本（中国·四国·九州方向）。"
             "标题为日文原文，点标题可看详情。</p>")

    # 周末天气置顶
    if weather:
        P.append("<h3 style='font-size:15px;margin:0 0 8px;border-left:3px solid #2a7;padding-left:8px;'>"
                 "周末天气 · 出门前先看</h3>")
        P.append("<table style='width:100%;border-collapse:collapse;font-size:13px;margin:0 0 8px;'>")
        P.append("<tr style='background:#eef2f7;color:#555;'><th style='padding:6px;text-align:left;'>城市</th>"
                 f"<th style='padding:6px;text-align:left;'>{SAT:%m/%d} 周六</th>"
                 f"<th style='padding:6px;text-align:left;'>{SUN:%m/%d} 周日</th></tr>")
        for city, a, b in weather:
            P.append(f"<tr style='border-bottom:1px solid #eee;'><td style='padding:6px;'>{html.escape(city)}</td>"
                     f"<td style='padding:6px;'>{html.escape(a)}</td>"
                     f"<td style='padding:6px;'>{html.escape(b)}</td></tr>")
        P.append("</table>")
        joined = " ".join(a + b for _, a, b in weather)
        if any(w in joined for w in ("雨", "雪", "雾", "毛毛")):
            note = "周末部分地区有雨雾，带把伞、早晚偏凉注意保暖；也建议备个室内方案。"
        else:
            note = "两天以晴到多云为主，适合出门走走；早晚偏凉，注意保暖。"
        if tips:
            note += " " + "；".join(tips[:1])
        P.append("<p style='font-size:12px;color:#a60;margin:0 0 14px;'>"
                 + html.escape(note) + "</p>")

    # 各板块
    for section, items in data.items():
        P.append(f"<h3 style='font-size:15px;margin:18px 0 8px;border-left:3px solid #d33;"
                 f"padding-left:8px;'>{html.escape(section)}</h3>")
        if not items:
            P.append("<p style='color:#999;font-size:13px;'>（本周暂无更新）</p>")
            continue
        P.append("<ul style='padding-left:18px;margin:0;'>")
        for title, src, link in items:
            t = html.escape(title)
            if link:
                t = f"<a href='{html.escape(link, quote=True)}' style='color:#1a5fb4;text-decoration:none;'>{t}</a>"
            P.append(f"<li style='margin:0 0 7px;font-size:13.5px;'>{t}"
                     f"<span style='color:#999;font-size:11.5px;'>（{html.escape(src)}）</span></li>")
        P.append("</ul>")

    P.append("<p style='color:#aaa;font-size:11px;margin:22px 0 0;border-top:1px solid #eee;padding-top:10px;'>"
             "信源：Google News 聚合（ウォーカープラス / ファッションプレス / るるぶ / トラベルWatch / 各官方发布等）"
             " · 天气 Open-Meteo · 活动详情请以主办方官网为准。</p>")
    P.append("<p style='color:#aaa;font-size:11px;margin:4px 0 0;'>以上为本周西日本出游推荐。</p>")
    P.append("</div>")
    return "<!doctype html><html><body style='margin:0;background:#fff;'>" + "".join(P) + "</body></html>"


def push(title, content):
    sender = os.environ.get("MAIL_FROM")
    password = os.environ.get("MAIL_PASSWORD")
    recipient = os.environ.get("MAIL_TO") or sender
    if not sender or not password:
        print("[提示] 未设置 MAIL_FROM / MAIL_PASSWORD，仅输出 HTML 预览")
        return False
    domain = sender.split("@")[-1].lower()
    smtp_map = {
        "qq.com": ("smtp.qq.com", 465), "foxmail.com": ("smtp.qq.com", 465),
        "163.com": ("smtp.163.com", 465), "126.com": ("smtp.126.com", 465),
        "gmail.com": ("smtp.gmail.com", 465),
        "outlook.com": ("smtp-mail.outlook.com", 587),
        "hotmail.com": ("smtp-mail.outlook.com", 587),
        "yahoo.co.jp": ("smtp.mail.yahoo.co.jp", 587),
    }
    host, port = smtp_map.get(domain, ("smtp.qq.com", 465))
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = Address(addr_spec=sender)
    msg["To"] = Address(addr_spec=recipient)
    msg.set_content("请使用支持 HTML 的邮箱客户端查看本邮件。")
    msg.add_alternative(content, subtype="html")
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=25) as s:
                s.login(sender, password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=25) as s:
                s.starttls()
                s.login(sender, password)
                s.send_message(msg)
        print(f"[推送结果] 邮件已发送至 {recipient}")
        return True
    except Exception as e:
        print(f"[推送失败] {type(e).__name__}: {e}")
        return False


def wait_for_target(hour, minute, max_wait_hours=3.5):
    """GitHub Actions 的 schedule 会排队延迟。提前启动后等到目标时刻再发信。
    仅在 GitHub Actions 环境生效，本地运行不受影响。"""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return "local"
    target = NOW.replace(hour=hour, minute=minute, second=0, microsecond=0)
    wait = (target - NOW).total_seconds()
    if wait <= 0:
        print(f"[补发] 已过目标 {hour:02d}:{minute:02d}（当前 {NOW:%H:%M}），立即发送")
        return "late"
    if wait > max_wait_hours * 3600:
        print(f"[提前] 距目标 {wait/60:.0f} 分钟超出等待上限，立即发送")
        return "early"
    print(f"[等待] 当前 {NOW:%H:%M}，等到 {hour:02d}:{minute:02d} 再发送（约 {wait/60:.0f} 分钟）")
    time.sleep(wait)
    print(f"[准点] 已到 {datetime.now(JST):%H:%M}，开始执行")
    return "on_time"


def main():
    wait_for_target(8, 30)
    print(f"[运行] {NOW:%Y-%m-%d %H:%M} JST | 本周末 {SAT} ~ {SUN} | 月度特辑={IS_MONTHLY}")
    data = collect()
    total = sum(len(v) for v in data.values())
    print(f"[抓取完成] 共 {total} 条")
    weather, tips = weekend_weather()
    content = render(data, weather, tips)
    with open("outings_preview.html", "w", encoding="utf-8") as f:
        f.write(content)
    title = f"周末去哪儿 · 西日本 {SAT:%m/%d}–{SUN:%m/%d}"
    if IS_MONTHLY:
        title += "（本月特辑）"
    push(title, content)


if __name__ == "__main__":
    main()
