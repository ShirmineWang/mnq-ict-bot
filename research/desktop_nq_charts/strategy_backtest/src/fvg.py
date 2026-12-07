"""FVG(Fair Value Gap,公允价值缺口)检测:经典3根K线缺口。"""

import pandas as pd

from src.market_structure import alternate_swings, find_swings
from src.mss import find_mss
from src.sweep import find_sweeps


def find_fvgs(df: pd.DataFrame) -> pd.DataFrame:
    """
    3根K线缺口:
      - 看涨 FVG:第3根K线的 low > 第1根K线的 high,缺口 = [high(bar1), low(bar3)]
      - 看跌 FVG:第3根K线的 high < 第1根K线的 low,缺口 = [high(bar3), low(bar1)]
    在第3根K线收盘时确认(因果式,不用未来数据)。
    """
    idx = df.index
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    n = len(df)

    results = []
    for i in range(2, n):
        if low[i] > high[i - 2]:
            results.append(
                {
                    "confirmed_at": idx[i],
                    "kind": "bullish",
                    "gap_low": high[i - 2],
                    "gap_high": low[i],
                    "bar1": idx[i - 2],
                    "bar3": idx[i],
                }
            )
        elif high[i] < low[i - 2]:
            results.append(
                {
                    "confirmed_at": idx[i],
                    "kind": "bearish",
                    "gap_low": high[i],
                    "gap_high": low[i - 2],
                    "bar1": idx[i - 2],
                    "bar3": idx[i],
                }
            )

    return pd.DataFrame(results).set_index("confirmed_at")


def fvgs_in_mss_leg(fvgs: pd.DataFrame, mss: pd.DataFrame, lookahead_bars: pd.Timedelta = pd.Timedelta(minutes=10)) -> pd.DataFrame:
    """
    把 FVG 关联到对应的 MSS 位移腿:方向一致(bullish FVG 配 bullish MSS),
    且 FVG 确认时间落在 [sweep_event_timestamp, mss_timestamp + lookahead_bars] 区间内
    (位移腿从扫荡开始到MSS确认之后再放宽一点,因为位移经常延续到MSS确认之后几根K线)。
    """
    rows = []
    for _, r in mss.iterrows():
        kind = r["direction"]
        window = fvgs[
            (fvgs["kind"] == kind)
            & (fvgs.index >= r["sweep_event_timestamp"])
            & (fvgs.index <= r["mss_timestamp"] + lookahead_bars)
        ]
        for fvg_ts, fvg_row in window.iterrows():
            rows.append({**r.to_dict(), "fvg_confirmed_at": fvg_ts, **fvg_row.to_dict()})

    return pd.DataFrame(rows)


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 20)

    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    sample = df.loc["2024-03-26 08:00":"2024-03-26 11:05"]
    swings = find_swings(sample, left=3, right=3)
    alt = alternate_swings(swings)
    sweeps = find_sweeps(sample, alt)
    mss = find_mss(sample, alt, sweeps).dropna(subset=["mss_timestamp"])
    fvgs = find_fvgs(sample)
    linked = fvgs_in_mss_leg(fvgs, mss)
    print(linked[["direction", "sweep_event_timestamp", "mss_timestamp", "fvg_confirmed_at", "gap_low", "gap_high"]])
