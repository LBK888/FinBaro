"""可搜尋的商品清單：台股上市櫃、ETF、美股、指數、原物料、匯率。支援代號、中英文名稱。"""
import re
from concurrent.futures import ThreadPoolExecutor

from .web import get, get_json

# (Yahoo 代號, 顯示代號, 名稱, 類型, 市場, 搜尋別名)
BUILTIN = [
    ("^TWII", "TAIEX", "加權指數", "index", "TW", "台股 大盤 台灣加權"),
    ("^TWOII", "TPEx", "櫃買指數", "index", "TW", "上櫃 otc"),
    ("^GSPC", "S&P 500", "標普500", "index", "US", "美股 sp500 spx"),
    ("^IXIC", "NASDAQ", "那斯達克", "index", "US", "美股 納斯達克 nasdaq"),
    ("^DJI", "DJIA", "道瓊工業", "index", "US", "美股 dow jones"),
    ("^SOX", "SOX", "費城半導體", "index", "US", "費半"),
    ("^VIX", "VIX", "恐慌指數", "index", "US", "波動率"),
    ("^N225", "N225", "日經225", "index", "JP", "日股 nikkei"),
    ("^HSI", "HSI", "恆生指數", "index", "HK", "港股"),
    ("2330.TW", "2330", "台積電", "stock", "TW", "tsmc"),        # 預設關注，清單下載完成前也要有名稱
    ("0050.TW", "0050", "元大台灣50", "etf", "TW", ""),
    ("NVDA", "NVDA", "輝達", "stock", "US", "nvidia"),
    ("GC=F", "GC", "黃金", "commodity", "US", "gold 金價 xauusd"),
    ("SI=F", "SI", "白銀", "commodity", "US", "silver"),
    ("HG=F", "HG", "銅", "commodity", "US", "copper"),
    ("CL=F", "CL", "西德州原油", "commodity", "US", "oil wti 油價 石油"),
    ("NG=F", "NG", "天然氣", "commodity", "US", "natural gas"),
    ("^TNX", "US10Y", "美債10年殖利率", "rate", "US", "公債 美國公債 treasury"),
    ("^TYX", "US30Y", "美債30年殖利率", "rate", "US", "公債 美國公債 treasury"),
    ("ZN=F", "ZN", "美債10年期貨", "commodity", "US", "公債"),
    ("TWD=X", "USD/TWD", "美元台幣", "fx", "FX", "匯率 美金"),
    ("JPYTWD=X", "JPY/TWD", "日圓台幣", "fx", "FX", "匯率 日幣"),
    ("JPY=X", "USD/JPY", "美元日圓", "fx", "FX", "匯率 日幣"),
    ("BTC-USD", "BTC", "比特幣", "crypto", "7D", "bitcoin 加密貨幣"),
    ("ETH-USD", "ETH", "以太幣", "crypto", "7D", "ethereum 加密貨幣"),
]

US_ZH = dict(line.split(":") for line in """NVDA:輝達;AAPL:蘋果;MSFT:微軟;GOOGL:谷歌 Alphabet;GOOG:谷歌 Alphabet;AMZN:亞馬遜
META:Meta 臉書;TSLA:特斯拉;AVGO:博通;AMD:超微;INTC:英特爾;QCOM:高通;MU:美光;TSM:台積電 ADR;ASML:艾司摩爾;ARM:安謀
AMAT:應用材料;LRCX:科林研發;KLAC:科磊;MRVL:邁威爾;TXN:德州儀器;SMCI:美超微;DELL:戴爾;HPE:慧與;ORCL:甲骨文;CRM:賽富時
ADBE:奧多比;NFLX:網飛;DIS:迪士尼;PLTR:帕蘭泰爾;COIN:Coinbase;JPM:摩根大通;BAC:美國銀行;GS:高盛;MS:摩根士丹利;V:Visa 威士
MA:萬事達卡;BRK-B:波克夏;KO:可口可樂;PEP:百事;MCD:麥當勞;SBUX:星巴克;NKE:耐吉;WMT:沃爾瑪;COST:好市多;HD:家得寶
JNJ:嬌生;PFE:輝瑞;LLY:禮來;MRK:默克;UNH:聯合健康;XOM:埃克森美孚;CVX:雪佛龍;BA:波音;CAT:開拓重工;GE:奇異;F:福特;GM:通用汽車
IBM:IBM 國際商業機器;CSCO:思科;UBER:優步;ABNB:愛彼迎;BABA:阿里巴巴 ADR;SPY:標普500 ETF;VOO:先鋒標普500 ETF;QQQ:那斯達克100 ETF
VTI:美國整體股市 ETF;TLT:美國長天期公債 ETF;GLD:黃金 ETF;SOXX:半導體 ETF;SMH:半導體 ETF""".replace("\n", ";").split(";"))

KIND_LABEL = dict(stock="股票", etf="ETF", index="指數", commodity="原物料", fx="匯率", crypto="加密貨幣", rate="殖利率")


def item(symbol, code, name, kind, market, alias=""):
    return dict(symbol=symbol, code=code, name=name, kind=kind, market=market, alias=alias)


def norm(text):
    return text.lower().replace("臺", "台").strip()


def _taiwan(rows, code_key, name_key, suffix):
    out = []
    for r in rows:
        code, name = r[code_key].strip(), r[name_key].strip()
        # 股票四碼起、ETF 以 00 開頭；六碼權證不收
        if not re.fullmatch(r"00\d{2,4}[A-Z]?|[1-9]\d{3}[A-Z]?", code):
            continue
        out.append(item(code + suffix, code, name, "etf" if code.startswith("00") else "stock", "TW"))
    return out


def clean_us(name):
    name = re.split(r" - |, Inc\. Common| Common Stock| Class [A-C] | Ordinary Shares| American Depositary", name)[0]
    return re.sub(r"\s+", " ", name).strip(" ,.")


def _us(text):
    out = []
    for line in text.splitlines()[1:]:
        f = line.split("|")
        if len(f) < 8 or f[0] != "Y" or f[7] == "Y" or "$" in f[1]:
            continue
        if re.search(r"\b(Warrants?|Rights?|Units?|Notes due|Preferred)\b", f[2]):
            continue
        symbol, name = f[1].replace(".", "-"), clean_us(f[2])
        zh = US_ZH.get(symbol)
        shown = zh if zh and (f[5] == "Y" or zh.endswith("ADR")) else zh.split(" ")[0] if zh else name
        out.append(item(symbol, symbol, shown,
                        "etf" if f[5] == "Y" else "stock", "US", f"{name} {zh or ''}"))
    return out


def download():
    """各來源各自獨立，單一來源失敗時保留其他清單。回傳 (清單, 是否完整)。"""
    jobs = [
        lambda: _taiwan(get_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"), "Code", "Name", ".TW"),
        lambda: _taiwan(get_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"),
                        "SecuritiesCompanyCode", "CompanyName", ".TWO"),
        lambda: _us(get("https://www.nasdaqtrader.com/dynamic/symdir/nasdaqtraded.txt").decode("utf8", "replace")),
    ]
    found, complete = [], True
    with ThreadPoolExecutor(3) as pool:
        for f in [pool.submit(j) for j in jobs]:
            try:
                found += f.result()
            except (OSError, ValueError, KeyError):
                complete = False
    return found, complete


class Catalog:
    def __init__(self, store):
        self.store = store
        self._load(store.get("catalog", []))

    def _load(self, extra):
        self.items = {i["symbol"]: i for i in [item(*b) for b in BUILTIN] + extra}
        for custom in self.store.get("catalog.custom", []):
            self.items.setdefault(custom["symbol"], custom)
        self.index = [(norm(i["code"]), norm(i["name"]), norm(f'{i["name"]} {i["alias"]} {i["symbol"]}'), i)
                      for i in self.items.values()]

    def refresh(self):
        if self.store.get("catalog", max_age=7 * 86400):
            return
        found, complete = download()
        if complete or len(found) > len(self.store.get("catalog", [])):
            self.store.set("catalog", found)
            self._load(found)

    def find(self, symbol):
        market = "TW" if symbol.endswith((".TW", ".TWO")) else "US"
        return self.items.get(symbol) or item(symbol, symbol.split(".")[0], symbol, "stock", market)

    def remember(self, entry):
        """線上搜尋找到、清單裡沒有的商品。"""
        if entry["symbol"] not in self.items:
            self.store.set("catalog.custom", self.store.get("catalog.custom", []) + [entry])
            self._load(self.store.get("catalog", []))

    def search(self, query, limit=20):
        words = norm(query).split()
        if not words:
            return []
        q = " ".join(words)
        hits = []
        for code, name, text, i in self.index:
            if code == q or name == q:
                rank = 0
            elif code.startswith(q):
                rank = 1
            elif name.startswith(q):
                rank = 2
            elif q in name:
                rank = 3
            elif all(w in text for w in words):
                rank = 4 if re.search(r"(^|\s)" + re.escape(words[0]), text) else 6
            else:
                continue
            # 常見商品以別名命中時視同名稱命中。同級時台股先於美股，代號短的先
            known = i["symbol"] in BUILTIN_SET or i["symbol"] in US_ZH
            if known and rank == 4:
                rank = 1
            hits.append((rank, i["market"] != "TW", not known, len(code), code, i))
        hits.sort(key=lambda h: h[:-1])
        return [h[-1] for h in hits[:limit]]


BUILTIN_SET = {b[0] for b in BUILTIN}


def search_online(query):
    """本機清單沒有時（例如日股、港股）才問 Yahoo。"""
    kinds = dict(EQUITY="stock", ETF="etf", INDEX="index", CURRENCY="fx", CRYPTOCURRENCY="crypto", FUTURE="commodity",
                 MUTUALFUND="etf")
    doc = get_json("https://query2.finance.yahoo.com/v1/finance/search", dict(q=query, quotesCount=10, newsCount=0), tries=1)
    out = []
    for q in doc.get("quotes", []):
        kind, symbol = kinds.get(q.get("quoteType")), q.get("symbol", "")
        if not kind or not symbol:
            continue
        market = {"fx": "FX", "crypto": "7D"}.get(kind) or (
            "TW" if symbol.endswith((".TW", ".TWO")) else "US" if "." not in symbol else "OTHER")
        out.append(item(symbol, symbol, q.get("longname") or q.get("shortname") or symbol, kind, market))
    return out
