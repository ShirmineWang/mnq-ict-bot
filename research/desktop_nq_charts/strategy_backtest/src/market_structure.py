"""摆动高低点(swing high/low)检测,因果式(不用未来数据)。"""

import numpy as np
import pandas as pd


def find_swings(df: pd.DataFrame, left: int = 3, right: int = 3) -> pd.DataFrame:
    """
    用 fractal 方式标记摆动高/低点:某根K线的 high 是左右 `left`/`right` 根
    K线里最高的,则为摆动高点;low 同理为摆动低点。
    注意:第 i 根K线的摆动点要等到第 i+right 根K线收盘才能确认(因果式,
    避免用到未来数据),输出里额外给出 confirmed_at 列标记确认时刻的索引。
    """
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    n = len(df)

    is_swing_high = np.zeros(n, dtype=bool)
    is_swing_low = np.zeros(n, dtype=bool)

    for i in range(left, n - right):
        window_high = high[i - left : i + right + 1]
        window_low = low[i - left : i + right + 1]
        if high[i] == window_high.max() and np.argmax(window_high) == left:
            is_swing_high[i] = True
        if low[i] == window_low.min() and np.argmin(window_low) == left:
            is_swing_low[i] = True

    out = df.copy()
    out["swing_high"] = np.where(is_swing_high, high, np.nan)
    out["swing_low"] = np.where(is_swing_low, low, np.nan)
    out["swing_high_confirmed_idx"] = np.where(
        is_swing_high, np.arange(n) + right, np.nan
    )
    out["swing_low_confirmed_idx"] = np.where(
        is_swing_low, np.arange(n) + right, np.nan
    )
    return out


def alternate_swings(swings: pd.DataFrame) -> pd.DataFrame:
    """
    把 find_swings 输出的原始摆动点(高低点独立判断,可能连续出现同类型)
    整理成严格交替的序列:高-低-高-低...。连续出现同类型时只保留更极端的
    那个(连续高点保留更高的,连续低点保留更低的)。
    返回一个按时间排序的 DataFrame,列为 timestamp / price / kind('high'/'low')。
    """
    highs = swings.dropna(subset=["swing_high"])[["swing_high"]].rename(
        columns={"swing_high": "price"}
    )
    highs["kind"] = "high"
    lows = swings.dropna(subset=["swing_low"])[["swing_low"]].rename(
        columns={"swing_low": "price"}
    )
    lows["kind"] = "low"

    candidates = pd.concat([highs, lows]).sort_index()

    result = []
    for ts, row in candidates.iterrows():
        price, kind = row["price"], row["kind"]
        if result and result[-1]["kind"] == kind:
            prev = result[-1]
            is_more_extreme = (
                price > prev["price"] if kind == "high" else price < prev["price"]
            )
            if is_more_extreme:
                result[-1] = {"timestamp": ts, "price": price, "kind": kind}
            # else: discard current candidate, keep prev
        else:
            result.append({"timestamp": ts, "price": price, "kind": kind})

    return pd.DataFrame(result).set_index("timestamp")


if __name__ == "__main__":
    import pandas as pd

    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    sample = df.loc["2024-03-26 08:00":"2024-03-26 11:05"]
    swings = find_swings(sample, left=3, right=3)
    alt = alternate_swings(swings)
    print(alt)


def has_equal_level(
    swings: pd.DataFrame,
    kind: str,
    price: float,
    before_time,
    tolerance: float,
) -> bool:
    """
    判断某个摆动高/低点是不是"等高/等低点"(至少还有一个同方向的摆动点,
    价格在 tolerance 范围内,且出现在 before_time 之前)——即市场上同一个大致
    价位被测试过不止一次,ICT理论认为这种位置聚集了更多止损/突破单,是更高
    概率的流动性目标,不是随便一个单一摆动点。

    用 find_swings 的原始输出(不是 alternate_swings 处理过的版本)——后者会把
    连续同方向的摆动点合并成只保留最极端的那个,等高/等低点的"另一个点"信息
    会在合并时丢失。
    """
    col = "swing_high" if kind == "high" else "swing_low"
    points = swings[col].dropna()
    points = points[points.index < before_time]
    matches = points[(points - price).abs() <= tolerance]
    return len(matches) >= 2
