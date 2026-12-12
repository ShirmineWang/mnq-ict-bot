"""IFVG(Inversion/Inverse Fair Value Gap,反转公允价值缺口)检测。

一个FVG形成之后,如果后续价格收盘完全突破它(不是插针,是收盘价),这个FVG就
"失效"了——同一个区间翻转极性,原来的看涨FVG(支撑区)失效后反过来当看跌/阻力区用,
原来的看跌FVG(阻力区)失效后反过来当看涨/支撑区用。区间本身([gap_low, gap_high])
不变,只是极性和后续用途变了。

失效判定用收盘价(不是影线触碰),是相对保守的一种定义——也有用影线判定的版本,
但影线判定容易把正常的插针也算成失效,这里先用更保守的收盘价版本。
"""

import pandas as pd


def find_inversion_fvgs(
    df: pd.DataFrame,
    fvgs: pd.DataFrame,
    max_lookahead: pd.Timedelta = pd.Timedelta(hours=6),
) -> pd.DataFrame:
    """
    对每个FVG,往后扫描(最多 max_lookahead 这么久),找它第一次被"收盘价完全突破"
    的时刻。返回失效时刻、反转后的方向(kind,用于后续当入场方向判断)、原区间。
    因果式:只用fvg形成之后的K线判断,不往回看。
    """
    if fvgs.empty:
        return pd.DataFrame(columns=["original_fvg_time", "kind", "gap_low", "gap_high"])

    close = df["close"]
    results = []
    for fvg_ts, fvg in fvgs.iterrows():
        future = close.loc[(close.index > fvg_ts) & (close.index <= fvg_ts + max_lookahead)]
        if future.empty:
            continue
        if fvg["kind"] == "bullish":
            violated = future[future < fvg["gap_low"]]
            inverted_kind = "bearish"
        else:
            violated = future[future > fvg["gap_high"]]
            inverted_kind = "bullish"
        if violated.empty:
            continue
        inv_time = violated.index[0]
        results.append({
            "inverted_at": inv_time,
            "original_fvg_time": fvg_ts,
            "kind": inverted_kind,
            "gap_low": fvg["gap_low"],
            "gap_high": fvg["gap_high"],
        })

    if not results:
        return pd.DataFrame(columns=["original_fvg_time", "kind", "gap_low", "gap_high"])
    return pd.DataFrame(results).set_index("inverted_at").sort_index()
