"""最近 10 則相關新聞與整理。來源為 Yahoo 股市與 Google 新聞的 RSS，只取標題與摘要，內文請讀者點回原站。"""
import hashlib
import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from xml.etree import ElementTree

from .web import get

COUNT = 10
# 報價頁、個股總覽頁不是新聞
NOT_NEWS = re.compile(r"個股概覽|即時行情|即時股價|股價走勢|走勢圖|歷史股價|技術分析圖|股票報價|基本資料|討論區|基金-|每月派息|stock price.*quote", re.I)
GOOD = "創高 創新高 新高 成長 大漲 上漲 漲停 反彈 上修 調升 優於 買超 看好 利多 擴產 得標 獲利 回升 突破 beat upgrade surge rally gain record rise".split()
BAD = "下跌 大跌 重挫 跌停 暴跌 衰退 下修 調降 不如 賣超 看壞 利空 虧損 裁員 制裁 調查 警告 風險 疲弱 miss downgrade plunge fall drop loss probe slump cut".split()
TOPICS = [("法人與籌碼", "外資 投信 自營商 法人 買超 賣超 籌碼 融資 融券 持股 目標價 評等 analyst upgrade downgrade"),
          ("業績與財務", "營收 獲利 eps 財報 毛利 盈餘 股利 配息 除息 法說 earnings revenue profit dividend"),
          ("政策與國際", "關稅 制裁 管制 聯準會 fed 央行 降息 升息 利率 川普 中國 地緣 戰 政府 法案 通膨 tariff rate inflation"),
          ("產業與產品", "ai 晶片 先進製程 產能 訂單 供應鏈 新廠 擴產 合作 需求 庫存 開發 chip demand supply"),
          ("價格走勢", "漲 跌 盤中 收盤 開盤 高點 低點 rally surge plunge shares")]


# 社群貼文不當作新聞來源
SKIP_SOURCES = {"Facebook", "Threads", "Instagram", "YouTube", "PTT", "Dcard", "Mobile01", "vocus.cc"}


def clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(text or ""))).strip()


def parse_rss(raw, default_source) -> list[dict]:
    out = []
    for node in ElementTree.fromstring(raw).iter("item"):
        title, source = clean(node.findtext("title")), clean(node.findtext("source")) or default_source
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        title = re.sub(r"(\s*\|\s*[^|]{1,6})+$", "", title)      # 去掉「| 股市 | 全球」這類版位名稱
        try:
            when = parsedate_to_datetime(node.findtext("pubDate")).astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        link = (node.findtext("link") or "").strip()
        if not title or not link.startswith("https://") or NOT_NEWS.search(title) or source in SKIP_SOURCES:
            continue
        text = clean(node.findtext("description"))
        # Google 新聞的描述只是重複標題
        if SequenceMatcher(None, title, text[: len(title)]).ratio() > .8:
            text = ""
        out.append(dict(title=title, source=source, link=link, time=when.isoformat(), text=text[:200]))
    return out


def keywords(entry) -> list[str]:
    name = re.sub(r"\s*(ADR|ETF)$", "", entry["name"])
    if entry["kind"] in ("index", "commodity", "fx", "crypto", "rate"):
        extra = {"^TWII": ["台股"], "GC=F": ["金價"], "CL=F": ["油價", "原油"], "^TNX": ["美債殖利率", "美債"],
                 "^TYX": ["美債殖利率", "美債"], "^GSPC": ["標普500", "美股"], "^IXIC": ["那斯達克", "美股"],
                 "TWD=X": ["新台幣", "台幣匯率"]}
        return extra.get(entry["symbol"], []) + [name]
    # 太短的美股代號（如 F、V）會誤中一般單字，只用名稱
    return [name] + ([entry["code"]] if len(entry["code"]) >= 3 else [])


def related(news, words) -> bool:
    text = (news["title"] + " " + news["text"]).lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w.lower())}(?![a-z0-9])", text) if w.isascii() else w.lower() in text
               for w in words)


def pick(candidates, words, now=None) -> list[dict]:
    """相關、去重、由新到舊取 10 則。"""
    now = now or datetime.now(timezone.utc)
    kept = []
    for n in sorted((c for c in candidates if related(c, words)), key=lambda c: c["time"], reverse=True):
        if datetime.fromisoformat(n["time"]) < now - timedelta(days=30):
            continue
        if any(SequenceMatcher(None, n["title"], k["title"]).ratio() > .7 for k in kept):
            continue
        kept.append(n)
        if len(kept) == COUNT:
            break
    return kept


def fetch(entry) -> list[dict]:
    words = keywords(entry)
    query = quote("(" + " OR ".join(f'"{w}"' for w in words) + ") when:14d")
    urls = [(f"https://news.google.com/rss/search?q={query}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant", "Google 新聞")]
    if entry["market"] == "TW" and entry["kind"] != "index":
        urls.append((f"https://tw.stock.yahoo.com/rss?s={quote(entry['symbol'])}", "Yahoo 股市"))
    elif entry["market"] == "US" and entry["kind"] in ("stock", "etf"):
        urls.append((f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote(entry['symbol'])}&region=US&lang=en-US",
                     "Yahoo Finance"))
    found, errors = [], []
    with ThreadPoolExecutor(2) as pool:
        for f in [pool.submit(lambda u=u, s=s: parse_rss(get(u), s)) for u, s in urls]:
            try:
                found += f.result()
            except (OSError, ElementTree.ParseError) as e:
                errors.append(e)
    if not found and errors:
        raise errors[0]
    return pick(found, words)


def digest_key(items) -> str:
    return hashlib.sha1("\n".join(n["title"] for n in items).encode()).hexdigest()[:16]


def hits(text, words):
    text = text.lower()
    return sum(w in text for w in words)


def rule_digest(items) -> dict:
    """LLM 不可用時的整理：依主題分組並引用原標題，不自行生成內容。"""
    tone = sum(hits(n["title"] + n["text"], GOOD) - hits(n["title"] + n["text"], BAD) for n in items)
    groups = {}
    for i, n in enumerate(items, 1):
        topic = max(TOPICS, key=lambda t: hits(n["title"], t[1].split()))
        name = topic[0] if hits(n["title"], topic[1].split()) else "其他"
        groups.setdefault(name, []).append((i, n))
    points = []
    for name, group in sorted(groups.items(), key=lambda g: (g[0] == "其他", -len(g[1])))[:4]:
        mood = sum(hits(n["title"], GOOD) - hits(n["title"], BAD) for _, n in group)
        points.append(dict(text=f"{name}：{group[0][1]['title']}", refs=[i for i, _ in group],
                           impact="利多" if mood > 0 else "利空" if mood < 0 else "觀察"))
    return dict(by="rule", tone="偏多" if tone > 1 else "偏空" if tone < -1 else "中性",
                summary="、".join(f"{k} {len(v)} 則" for k, v in groups.items()), points=points)
