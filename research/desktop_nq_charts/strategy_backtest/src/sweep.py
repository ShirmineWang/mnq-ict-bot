"""扫荡(liquidity sweep)检测:价格刺破摆动高/低点后又收回,区别于直接收盘突破(结构破坏)。"""

import pandas as pd

from src.market_structure import alternate_swings, find_swings


def find_sweeps(df: pd.DataFrame, alt_swings: pd.DataFrame) -> pd.DataFrame:
    """
    对每个交替摆动点,在其确认之后往后扫描:
      - 摆动低点:某根K线 low < 摆动低点价位
          - 若该K线 close > 摆动低点价位 -> 扫荡(sweep),记录并停止扫描该摆动点
          - 否则(收盘价也跌破) -> 结构破坏(broken),停止扫描该摆动点
      - 摆动高点同理(方向相反)
    返回每个摆动点的结局:'swept' / 'broken' / 'unresolved'(扫描到数据末尾都没发生)。
    """
    results = []
    bars = df

    for swing_ts, row in alt_swings.iterrows():
        price, kind = row["price"], row["kind"]
        future = bars.loc[bars.index > swing_ts]

        outcome = "unresolved"
        event_ts = None
        for ts, bar in future.iterrows():
            if kind == "low":
                if bar["low"] < price:
                    if bar["close"] > price:
                        outcome = "swept"
                    else:
                        outcome = "broken"
                    event_ts = ts
                    break
            else:  # high
                if bar["high"] > price:
                    if bar["close"] < price:
                        outcome = "swept"
                    else:
                        outcome = "broken"
                    event_ts = ts
                    break

        results.append(
            {
                "swing_timestamp": swing_ts,
                "price": price,
                "kind": kind,
                "outcome": outcome,
                "event_timestamp": event_ts,
            }
        )

    return pd.DataFrame(results).set_index("swing_timestamp")


if __name__ == "__main__":
    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    sample = df.loc["2024-03-26 08:00":"2024-03-26 11:05"]
    swings = find_swings(sample, left=3, right=3)
    alt = alternate_swings(swings)
    sweeps = find_sweeps(sample, alt)
    print(sweeps)
    print("\nswept only:")
    print(sweeps[sweeps["outcome"] == "swept"])
