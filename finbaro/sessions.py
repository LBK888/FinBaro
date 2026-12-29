"""把「第 n 個交易日」換成日期。休市日取自證交所公告與紐約證交所固定規則。"""
from datetime import date, timedelta
from functools import lru_cache

from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
                                    USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday)

from .web import get_json

TWSE_URL = "https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule"


class NYSE(AbstractHolidayCalendar):
    rules = [
        Holiday("New Year", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, observance=nearest_workday),
        Holiday("Independence", month=7, day=4, observance=nearest_workday),
        USLaborDay, USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


@lru_cache(maxsize=8)
def _nyse(year):
    return {d.date() for d in NYSE().holidays(f"{year}-01-01", f"{year}-12-31")}


def parse_twse(rows) -> list[str]:
    out = []
    for r in rows:
        if "交易日" in r["Name"]:      # 「開始交易日」「最後交易日」當天有開市
            continue
        raw = r["Date"]
        out.append(date(int(raw[:-4]) + 1911, int(raw[-4:-2]), int(raw[-2:])).isoformat())
    return out


def refresh_tw(store):
    """證交所只公布單一年度，逐年累積下來。"""
    if store.get("holidays.tw.checked", max_age=7 * 86400):
        return
    known = set(store.get("holidays.tw", []))
    store.set("holidays.tw", sorted(known | set(parse_twse(get_json(TWSE_URL)))))
    store.set("holidays.tw.checked", True)


def future(market, last: date, n: int, tw_holidays=()) -> list[date]:
    out, day = [], last
    closed = set(tw_holidays)
    while len(out) < n:
        day += timedelta(days=1)
        if market != "7D" and day.weekday() >= 5:
            continue
        if market == "TW" and day.isoformat() in closed:
            continue
        if market == "US" and day in _nyse(day.year):
            continue
        out.append(day)
    return out
