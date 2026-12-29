"""小型 HTTP 工具。所有來源都免費、免金鑰。"""
import json
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

HEADERS = {"User-Agent": "Mozilla/5.0"}


def get(url, params=None, timeout=20, tries=3) -> bytes:
    if params:
        url += "?" + urlencode(params)
    for attempt in range(tries):
        try:
            with urlopen(Request(url, headers=HEADERS), timeout=timeout) as r:
                return r.read()
        except OSError as e:
            # 4xx（429 除外）重試也不會好
            if isinstance(e, HTTPError) and e.code < 500 and e.code != 429:
                raise
            if attempt == tries - 1:
                raise
            time.sleep(1.5 * 2 ** attempt)


def get_json(url, params=None, **kw):
    return json.loads(get(url, params, **kw))
