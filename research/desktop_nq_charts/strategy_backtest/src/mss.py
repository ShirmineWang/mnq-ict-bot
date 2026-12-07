"""MSS(Market Structure Shift)检测:扫荡之后,价格收盘突破扫荡前最近一个反向摆动点。"""

import pandas as pd

from src.market_structure import alternate_swings, find_swings
from src.sweep import find_sweeps


def find_mss(df: pd.DataFrame, alt_swings: pd.DataFrame, sweeps: pd.DataFrame) -> pd.DataFrame:
    """
    对每个 'swept' 的扫荡事件:
      - 扫的是摆动低点(sell-side liquidity) -> 看涨 MSS:找扫荡事件时刻之前
        最近一个已确认的摆动高点,之后第一根收盘价突破该高点的K线 = MSS 确认
      - 扫的是摆动高点 -> 看跌 MSS:找最近一个摆动低点,之后第一根收盘价
        跌破该低点的K线 = MSS 确认
    返回每个扫荡事件对应的 MSS 结果(可能 None,即扫荡后一直没有发生结构反转确认)。
    """
    results = []
    swept = sweeps[sweeps["outcome"] == "swept"].reset_index()

    for _, r in swept.iterrows():
        sweep_ts = r["swing_timestamp"]
        sweep_event_ts = r["event_timestamp"]
        swept_kind = r["kind"]  # 'low' sweep -> bullish MSS; 'high' sweep -> bearish MSS
        direction = "bullish" if swept_kind == "low" else "bearish"
        target_kind = "high" if swept_kind == "low" else "low"

        prior = alt_swings[
            (alt_swings.index < sweep_event_ts) & (alt_swings["kind"] == target_kind)
        ]
        if prior.empty:
            continue
        trigger_ts = prior.index[-1]
        trigger_price = prior.iloc[-1]["price"]

        future = df.loc[df.index > sweep_event_ts]
        mss_ts = None
        for ts, bar in future.iterrows():
            if direction == "bullish" and bar["close"] > trigger_price:
                mss_ts = ts
                break
            if direction == "bearish" and bar["close"] < trigger_price:
                mss_ts = ts
                break

        results.append(
            {
                "sweep_swing_timestamp": sweep_ts,
                "sweep_price": r["price"],
                "sweep_event_timestamp": sweep_event_ts,
                "direction": direction,
                "trigger_timestamp": trigger_ts,
                "trigger_price": trigger_price,
                "mss_timestamp": mss_ts,
            }
        )

    return pd.DataFrame(results)


if __name__ == "__main__":
    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    sample = df.loc["2024-03-26 08:00":"2024-03-26 11:05"]
    swings = find_swings(sample, left=3, right=3)
    alt = alternate_swings(swings)
    sweeps = find_sweeps(sample, alt)
    mss = find_mss(sample, alt, sweeps)
    print(mss)
    print("\nconfirmed MSS only:")
    print(mss.dropna(subset=["mss_timestamp"]))
