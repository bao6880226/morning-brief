#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日晨间新闻简报：抓取官媒 RSS -> 排版 HTML -> 邮件推送。"""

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
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
NOW = datetime.now(JST)
UA = {"User-Agent": "Mozilla/5.0 (compatible; morning-brief/1.0)"}

# ---- 数据源 ----
def gn(keyword, hl="zh-CN", gl="CN", ceid="CN:zh-Hans"):
    q = urllib.parse.quote(keyword)
    return f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"

FEEDS = [
    ("今日要闻", [
        ("人民日报", gn("site:people.com.cn", "zh-CN", "CN", "CN:zh-Hans")),
        ("新华社",   gn("site:news.cn", "zh-CN", "CN", "CN:zh-Hans")),
        ("央视新闻", gn("site:cctv.com", "zh-CN", "CN", "CN:zh-Hans")),
    ]),
    ("财经与社会", [
        ("中新网·财经", "https://www.chinanews.com.cn/rss/finance.xml"),
        ("中新网·社会", "https://www.chinanews.com.cn/rss/society.xml"),
    ]),
    ("半导体 / 芯片", [
        ("半导体·产业",  gn("半导体 芯片 产业", "zh-CN", "CN", "CN:zh-Hans")),
        ("财新·半导体",  gn("site:caixin.com 半导体 芯片", "zh-CN", "CN", "CN:zh-Hans")),
        ("集微网",       gn("site:ijiwei.com 半导体 芯片", "zh-CN", "CN", "CN:zh-Hans")),
        ("国际·大厂",    gn("TSMC Nvidia ASML semiconductor when:3d", "en-US", "US", "US:en")),
    ]),
    ("国际视角", [
        ("中新网·国际", "https://www.chinanews.com.cn/rss/world.xml"),
        ("参考消息",   gn("site:cankaoxiaoxi.com", "zh-CN", "CN", "CN:zh-Hans")),
    ]),
    ("赤峰 / 内蒙古", [
        ("赤峰本地",   gn("赤峰", "zh-CN", "CN", "CN:zh-Hans")),
        ("内蒙古新闻", gn("site:nmgnews.com.cn 赤峰", "zh-CN", "CN", "CN:zh-Hans")),
        ("赤峰·民生",  gn("赤峰 降雪 天气 交通 通知", "zh-CN", "CN", "CN:zh-Hans")),
    ]),
    ("大阪 / 关西本地", [
        ("NHK",       "https://www3.nhk.or.jp/rss/news/cat0.xml"),
        ("大阪·气象", gn("大阪 天気 気象警報", "ja", "JP", "JP:ja")),
        ("大阪·交通", gn("大阪 電車 運行情報", "ja", "JP", "JP:ja")),
        ("大阪·市政", gn("大阪市 大阪府 発表", "ja", "JP", "JP:ja")),
    ]),
]

MAX_AGE_HOURS = 40  # 只保留近 40 小时内的条目
PER_SOURCE = 4      # 每个源最多取几条

# 明显软广 / 节目单 / 生活随笔类标题，过滤掉
BLOCK_WORDS = ["惠懂你", "音乐厅", "音乐会", "《", "身边事", "反馈", "倾情", "随笔", "广告", "推广"]
# 赤峰板块专属：排除「赤峰黄金」股票新闻，保留赤峰本地民生
CHIFENG_BLOCK = ["赤峰黄金", "大宗交易", "涨停", "个股", "收盘", "股价", "A股"]
# 半导体板块专属：排除 ETF 基金营销、纯股价行情，保留产业/技术/政策动态
SEMI_BLOCK = ["ETF", "净申购", "标的指数", "交投升温", "盘中", "涨停", "股价", "收盘", "涨超", "基金"]
# 标题至少要命中一个行业词，避免财新源混入宏观财经
SEMI_KEYWORDS = ["半导体", "芯片", "晶圆", "光刻", "封装", "存储", "算力", "良率", "制程",
                 "IC", "GPU", "CPO", "台积电", "英伟达", "摩尔线程", "代工", "IDM",
                 "semiconductor", "chip", "TSMC", "Nvidia", "ASML", "wafer", "fab"]
WMO = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇", 51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 71: "小雪", 73: "中雪", 75: "大雪",
    80: "阵雨", 81: "阵雨", 82: "强阵雨", 95: "雷阵雨", 96: "雷阵雨", 99: "雷阵雨",
}


def usd_jpy():
    """USD/JPY 汇率卡片：现价 + 较前一交易日涨跌。失败返回空串。"""
    try:
        u = "https://query1.finance.yahoo.com/v8/finance/chart/USDJPY=X?interval=1d&range=5d"
        d = json.loads(fetch(u).decode())["chart"]["result"][0]
        m = d["meta"]
        price = float(m["regularMarketPrice"])
        closes = [c for c in d["indicators"]["quote"][0]["close"] if c is not None]
        prev = closes[-2] if len(closes) >= 2 else float(m.get("chartPreviousClose", price))
        diff = price - prev
        pct = diff / prev * 100
        # 中国习惯：涨红跌绿
        color = "#d32029" if diff >= 0 else "#0a8f3c"
        arrow = "▲" if diff >= 0 else "▼"
        ts = datetime.fromtimestamp(m["regularMarketTime"], JST)
        return (f"美元/日元 <b style='color:{color};font-size:17px;'>{price:.3f}</b> "
                f"<span style='color:{color};'>{arrow}{abs(diff):.3f} ({abs(pct):.2f}%)</span> "
                f"<span style='color:#999;font-size:11px;'>· {ts:%m-%d %H:%M} JST · Yahoo Finance</span>")
    except Exception as e:
        print(f"[汇率跳过] {e}")
        return ""


def city_weather(city, lat, lon, tz):
    """返回指定城市当日天气一句话，失败返回空串。"""
    url = ("https://api.open-meteo.com/v1/forecast?"
           f"latitude={lat}&longitude={lon}"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           f"&timezone={tz}&forecast_days=1")
    try:
        d = json.loads(fetch(url).decode())["daily"]
        code = d["weather_code"][0]
        desc = WMO.get(code, "天气多变")
        lo, hi = d["temperature_2m_min"][0], d["temperature_2m_max"][0]
        pop = d["precipitation_probability_max"][0]
        return f"{city}今日{desc}，{lo:.0f}～{hi:.0f}℃，降水概率 {pop}%。（Open-Meteo）"
    except Exception as e:
        print(f"[天气跳过] {city}: {e}")
        return ""


def fetch(url):
    # Google News 偶发 429 限流，退避重试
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
    text = text.strip()
    fmts = [
        "%a, %d %b %Y %H:%M:%S %z",
        "%a, %d %b %Y %H:%M:%S %Z",
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M:%S",
    ]
    for f in fmts:
        try:
            d = datetime.strptime(text, f)
            if d.tzinfo is None:
                d = d.replace(tzinfo=JST)
            return d.astimezone(JST)
        except ValueError:
            continue
    return None


def clean_title(t):
    t = html.unescape(t or "").strip()
    t = re.sub(r"\s+", " ", t)
    return t


def collect():
    result = {}
    cutoff = NOW - timedelta(hours=MAX_AGE_HOURS)
    for section, sources in FEEDS:
        items = []
        for source_name, url in sources:
            try:
                root = ET.fromstring(fetch(url))
            except Exception as e:
                print(f"[跳过] {source_name}: {e}")
                continue
            n = 0
            per_source = 3 if section == "半导体 / 芯片" else PER_SOURCE
            for it in root.findall(".//item"):
                title_el = it.find("title")
                if title_el is None or not title_el.text:
                    continue
                title = clean_title(title_el.text)
                if any(w in title for w in BLOCK_WORDS):
                    continue
                if section == "赤峰 / 内蒙古" and any(w in title for w in CHIFENG_BLOCK):
                    continue
                if section == "半导体 / 芯片":
                    if any(w in title for w in SEMI_BLOCK):
                        continue
                    if not any(w.lower() in title.lower() for w in SEMI_KEYWORDS):
                        continue
                d_el = it.find("pubDate")
                dt = parse_date(d_el.text) if d_el is not None else None
                if dt is not None and dt < cutoff:
                    continue
                # Google News 标题形如 "标题 - 来源"，去掉尾部来源
                title = re.sub(r"\s+-\s+[^-]{2,30}$", "", title)
                # 日文来源括号，如 "...（オリコン）"
                title = re.sub(r"（[^）]{2,20}）$", "", title)
                # 同板块内去重
                if any(t["title"] == title for t in items):
                    continue
                link_el = it.find("link")
                link = (link_el.text or "").strip() if link_el is not None else ""
                items.append({"title": title, "source": source_name,
                              "link": link, "date": dt})
                n += 1
                if n >= per_source:
                    break
        result[section] = items
    return result


def render(data):
    wd = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"][NOW.weekday()]
    parts = [
        "<div style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;"
        "font-size:15px;line-height:1.7;color:#222;'>",
        f"<h2 style='font-size:18px;margin:0 0 4px;'>晨间简报 · {NOW:%Y年%m月%d日} {wd}</h2>",
        "<p style='color:#888;font-size:12px;margin:0 0 14px;'>日本时间 07:50 · 官媒与主流信源</p>",
    ]
    fx = usd_jpy()
    if fx:
        parts.append(
            "<div style='background:#f7f8fa;border:1px solid #e5e7eb;border-radius:8px;"
            "padding:10px 12px;margin:0 0 14px;font-size:14px;'>"
            f"<div style='color:#555;font-size:12px;margin-bottom:4px;'>💱 外汇速览</div>{fx}</div>"
        )
    for section, items in data.items():
        parts.append(f"<h3 style='font-size:15px;margin:18px 0 8px;border-left:3px solid #d33;padding-left:8px;'>{html.escape(section)}</h3>")
        city_cfg = {
            "赤峰 / 内蒙古": ("赤峰", 42.2381, 118.9721, "Asia%2FShanghai"),
            "大阪 / 关西本地": ("大阪", 34.6937, 135.5023, "Asia%2FTokyo"),
        }
        if section in city_cfg:
            c, la, lo, tz = city_cfg[section]
            weather = city_weather(c, la, lo, tz)
            if weather:
                parts.append(f"<p style='background:#f5f7fa;padding:8px 10px;border-radius:6px;margin:0 0 10px;font-size:13px;'>{html.escape(weather)}</p>")
        if not items:
            parts.append("<p style='color:#999;font-size:13px;'>（暂无更新）</p>")
            continue
        parts.append("<ol style='margin:0;padding-left:20px;'>")
        for it in items:
            title = html.escape(it["title"])
            src = html.escape(it["source"])
            link = html.escape(it["link"], quote=True)
            if link:
                title = f"<a href='{link}' style='color:#06c;text-decoration:none;'>{title}</a>"
            parts.append(f"<li style='margin-bottom:8px;'>{title} <span style='color:#999;font-size:12px;'>({src})</span></li>")
        parts.append("</ol>")
    parts.append("<p style='color:#aaa;font-size:12px;margin-top:20px;'>以上为今日晨间简报</p></div>")
    return "".join(parts)


def push(title, content):
    """通过 SMTP 发送 HTML 邮件。所需环境变量在 README 中说明。"""
    sender = os.environ.get("MAIL_FROM")
    password = os.environ.get("MAIL_PASSWORD")
    recipient = os.environ.get("MAIL_TO") or sender
    smtp_host = os.environ.get("SMTP_HOST", "")
    smtp_port = int(os.environ.get("SMTP_PORT", "465"))

    if not sender or not password:
        print("[提示] 未设置 MAIL_FROM / MAIL_PASSWORD，仅输出 HTML 预览")
        return False

    # 未显式指定 host 时，按邮箱域名推断
    if not smtp_host:
        domain = sender.split("@")[-1].lower()
        smtp_map = {
            "qq.com": "smtp.qq.com", "foxmail.com": "smtp.qq.com",
            "163.com": "smtp.163.com", "126.com": "smtp.126.com",
            "gmail.com": "smtp.gmail.com", "outlook.com": "smtp-mail.outlook.com",
            "hotmail.com": "smtp-mail.outlook.com", "yahoo.co.jp": "smtp.mail.yahoo.co.jp",
        }
        smtp_host = smtp_map.get(domain)
        if not smtp_host:
            print(f"[错误] 无法识别邮箱域名 {domain}，请设置 SMTP_HOST")
            return False
        if smtp_port == 465 and domain in ("outlook.com", "hotmail.com", "yahoo.co.jp"):
            smtp_port = 587

    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = Address(addr_spec=sender)
    msg["To"] = Address(addr_spec=recipient)
    msg.set_content("请使用支持 HTML 的邮箱客户端查看本邮件。")
    msg.add_alternative(content, subtype="html")

    try:
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=25) as s:
                s.login(sender, password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=25) as s:
                s.starttls()
                s.login(sender, password)
                s.send_message(msg)
        print(f"[推送结果] 邮件已发送至 {recipient}")
        return True
    except Exception as e:
        print(f"[推送失败] {type(e).__name__}: {e}")
        return False


def wait_for_target(hour, minute, max_wait_hours=3.5):
    """GitHub Actions 的 schedule 会排队延迟（可能数十分钟到数小时）。
    workflow 提前启动后在此等到目标时刻再发信，抵消延迟。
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
    wait_for_target(7, 50)
    data = collect()
    content = render(data)
    with open("brief_preview.html", "w", encoding="utf-8") as f:
        f.write(content)
    total = sum(len(v) for v in data.values())
    print(f"[抓取完成] 共 {total} 条，预览已写入 brief_preview.html")
    push(f"晨间简报 {NOW:%m月%d日}", content)


if __name__ == "__main__":
    main()
