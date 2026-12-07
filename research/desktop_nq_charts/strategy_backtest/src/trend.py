"""日线级别的趋势/偏向过滤。
compute_daily_regime: 用日收盘价相对于其移动平均线的位置判断"大趋势偏向"——
    测试下来发现这其实不是ICT的方法,均线对日内策略来说太粗糙,效果不好,保留代码
    只是作为反面案例记录。
compute_ict_daily_bias: 真正贴近 ICT 方法论的版本——用"前一交易日的高低区间"判断
    当天的 premium/discount:处在discount(下半区)只找多头信号,处在premium
    (上半区)只找空头信号。
"""

import pandas as pd


def compute_ict_daily_bias(df: pd.DataFrame) -> dict:
    """
    返回 {date: (prev_high, prev_low)} 映射,每个交易日对应"前一交易日"的高低区间
    (用完整的23小时电子盘数据算前一天高低,而不是只用RTH),调用方自己用某个时刻的
    价格相对这个区间算 premium/discount。
    """
    daily_high = df["high"].resample("1D").max().dropna()
    daily_low = df["low"].resample("1D").min().dropna()
    prev_high = daily_high.shift(1)
    prev_low = daily_low.shift(1)
    result = {}
    for d in daily_high.index:
        ph, pl = prev_high.get(d), prev_low.get(d)
        if pd.notna(ph) and pd.notna(pl):
            result[d.date()] = (ph, pl)
    return result


def compute_daily_regime(df: pd.DataFrame, sma_window: int = 20) -> pd.Series:
    """
    返回按日期索引的 Series,值为 'bullish' / 'bearish' / None(数据不够算不出均线)。
    用当天收盘价 vs 该均线(含当天在内,不用未来数据)判断。
    """
    daily_close = df["close"].resample("1D").last().dropna()
    sma = daily_close.rolling(sma_window).mean()
    regime = pd.Series(index=daily_close.index, dtype=object)
    regime[daily_close > sma] = "bullish"
    regime[daily_close <= sma] = "bearish"
    regime[sma.isna()] = None
    regime.index = regime.index.date
    return regime


if __name__ == "__main__":
    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    for w in [10, 20, 50]:
        regime = compute_daily_regime(df, sma_window=w)
        counts = regime.value_counts(dropna=False)
        print(f"sma_window={w}: {dict(counts)}")
