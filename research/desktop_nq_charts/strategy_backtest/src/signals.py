"""
单次正向扫描的状态机:扫荡 -> MSS -> FVG入场,只跟踪"当前最近一个未缓解的摆动点",
避免对任意久远的历史摆动点重复触发(之前 sweep.py + mss.py 分离实现的已知问题)。
"""

from dataclasses import dataclass, field

import pandas as pd

from src.fvg import find_fvgs
from src.market_structure import alternate_swings, find_swings

# ICT 常见的 "macro" 时间窗口(纽约时间),默认值,待用真实交易数据校准
DEFAULT_MACRO_WINDOWS = [
    ("09:50", "10:10"),
    ("10:50", "11:10"),
    ("13:10", "13:40"),
    ("15:15", "15:45"),
]


@dataclass
class PendingSetup:
    direction: str  # 'bullish' or 'bearish'
    trigger_price: float  # MSS 确认需要突破的价位(扫荡前最近反向摆动点)
    sweep_price: float  # 被扫荡的价位
    sweep_time: pd.Timestamp


@dataclass
class MSSEvent:
    direction: str
    sweep_price: float
    sweep_time: pd.Timestamp
    trigger_price: float
    mss_time: pd.Timestamp
    mss_close: float


def in_macro_window(ts: pd.Timestamp, windows=DEFAULT_MACRO_WINDOWS) -> bool:
    t = ts.strftime("%H:%M")
    return any(start <= t <= end for start, end in windows)


def find_mss_events(df: pd.DataFrame, alt_swings: pd.DataFrame) -> list[MSSEvent]:
    """单次正向扫描:维护"当前最近未缓解的摆动高/低点",扫荡后等待 MSS 确认。"""
    events: list[MSSEvent] = []

    last_high = None  # (price, time)
    last_low = None
    prev_high_before_low = None  # last_low 形成前最近的摆动高点(看涨MSS触发位)
    prev_low_before_high = None  # last_high 形成前最近的摆动低点(看跌MSS触发位)
    pending: PendingSetup | None = None

    swings_iter = alt_swings.sort_index().iterrows()
    next_swing = next(swings_iter, None)

    for ts, bar in df.iterrows():
        # 先处理在这根K线之前/同时确认的摆动点,更新状态
        while next_swing is not None and next_swing[0] <= ts:
            s_ts, s_row = next_swing
            if s_row["kind"] == "high":
                prev_low_before_high = last_low
                last_high = (s_row["price"], s_ts)
            else:
                prev_high_before_low = last_high
                last_low = (s_row["price"], s_ts)
            next_swing = next(swings_iter, None)

        if pending is None:
            if last_low is not None and prev_high_before_low is not None and bar["low"] < last_low[0]:
                if bar["close"] > last_low[0]:
                    pending = PendingSetup(
                        direction="bullish",
                        trigger_price=prev_high_before_low[0],
                        sweep_price=last_low[0],
                        sweep_time=ts,
                    )
                    last_low = None
            if pending is None and last_high is not None and prev_low_before_high is not None and bar["high"] > last_high[0]:
                if bar["close"] < last_high[0]:
                    pending = PendingSetup(
                        direction="bearish",
                        trigger_price=prev_low_before_high[0],
                        sweep_price=last_high[0],
                        sweep_time=ts,
                    )
                    last_high = None
        else:
            if pending.direction == "bullish":
                if bar["low"] < pending.sweep_price:
                    pending.sweep_price = bar["low"]
                    pending.sweep_time = ts
                elif bar["close"] > pending.trigger_price:
                    events.append(
                        MSSEvent(
                            direction="bullish",
                            sweep_price=pending.sweep_price,
                            sweep_time=pending.sweep_time,
                            trigger_price=pending.trigger_price,
                            mss_time=ts,
                            mss_close=bar["close"],
                        )
                    )
                    pending = None
            else:
                if bar["high"] > pending.sweep_price:
                    pending.sweep_price = bar["high"]
                    pending.sweep_time = ts
                elif bar["close"] < pending.trigger_price:
                    events.append(
                        MSSEvent(
                            direction="bearish",
                            sweep_price=pending.sweep_price,
                            sweep_time=pending.sweep_time,
                            trigger_price=pending.trigger_price,
                            mss_time=ts,
                            mss_close=bar["close"],
                        )
                    )
                    pending = None

    return events


@dataclass
class TradeSignal:
    direction: str
    sweep_time: pd.Timestamp
    sweep_price: float
    mss_time: pd.Timestamp
    fvg_time: pd.Timestamp
    leg_index: int
    entry: float
    entry_time: pd.Timestamp
    stop: float
    target: float
    rr: float
    in_macro: bool
    in_discount_or_premium: bool


def find_reactive_entry(
    df: pd.DataFrame,
    start_time: pd.Timestamp,
    direction: str,
    gap_low: float,
    gap_high: float,
    invalidation_price: float,
    max_bars: int = 20,
):
    """
    等价格回踩进 FVG 区间(含穿过区间继续走,这是正常的深度回踩)后出现"反应"
    (更低一级的拒绝性结构)才算入场,而不是一碰到区间边界就假定成交:跟踪区间内
    (或穿过区间后)最极端的那根K线,等后面某根K线收盘价收回突破那根极端K线的
    高(看涨)/低(看跌)点,才确认反应、在该K线收盘价入场。
    真正的失效条件是价格先碰到止损位(扫荡点)而不是单纯碰到FVG另一侧——碰到
    FVG另一侧、甚至略微穿过,往往还是正常回踩的一部分。
    """
    future = df.loc[df.index > start_time].iloc[:max_bars]
    extreme_price = None
    extreme_level = None  # 反应需要收盘突破的那根极端K线的 high(看涨)/low(看跌)

    for ts, bar in future.iterrows():
        if direction == "bullish":
            if bar["low"] <= invalidation_price:
                return None
            if bar["low"] <= gap_high:
                if extreme_price is None or bar["low"] < extreme_price:
                    extreme_price = bar["low"]
                    extreme_level = bar["high"]
            if extreme_price is not None and bar["close"] > extreme_level:
                return bar["close"], ts, extreme_price
        else:
            if bar["high"] >= invalidation_price:
                return None
            if bar["high"] >= gap_low:
                if extreme_price is None or bar["high"] > extreme_price:
                    extreme_price = bar["high"]
                    extreme_level = bar["low"]
            if extreme_price is not None and bar["close"] < extreme_level:
                return bar["close"], ts, extreme_price

    return None


def build_signals(
    df: pd.DataFrame,
    events: list[MSSEvent],
    fvgs: pd.DataFrame,
    alt_swings: pd.DataFrame,
    fvg_lookahead: pd.Timedelta = pd.Timedelta(minutes=10),
    min_rr: float = 1.5,
    target_mode: str = "nearest_swing",  # 'nearest_swing' 或 'fib_half_leg'
    require_reaction: bool = False,
    max_legs_per_session: int | None = None,
    require_discount_premium: bool = False,
    entry_mode: str = "fvg_retrace",  # 'fvg_retrace'(等回踩,默认) 或 'immediate_mss'(直接入场)
    immediate_anchor: dict | None = None,  # entry_mode='immediate_mss' 时,{(sweep_time,mss_time,direction): (price, time)}
    # 覆盖默认的"MSS确认那一刻"入场点——用于混合入场里"放弃等回踩后,用放弃那一刻
    # 的实时价格入场"而不是用早就过时的MSS收盘价(否则是look-ahead)。
    fvg_entry_point: str = "edge",  # 'edge'(FVG边界,默认) 或 'ce'(50%中点,Consequent Encroachment)
    fvg_stop_mode: str = "sweep",  # 'sweep'(扫荡点,默认) 或 'fvg_bar1'(形成FVG那根K线的极值,ICT标准做法)
) -> list[TradeSignal]:
    """把 MSS 事件和同方向的 FVG 关联起来,计算入场/止损止盈/盈亏比,产出最终信号。
    止损:扫荡价位;入场:FVG区间边界,或开启 require_reaction 后等区间内反应确认,
         或 entry_mode='immediate_mss' 时在MSS确认那根K线收盘价直接入场(不等回踩)——
         用来接住"位移太强、根本不回踩FVG"的那部分行情,这类信号在 fvg_retrace 模式下
         会因为一直等不到回踩而大量作废。
    止盈:'nearest_swing' = 最近一个同方向的更早摆动点(保守基线);
         'fib_half_leg' = 被扫荡那一腿的一半(用户原话"前一个大move的一半")。
    """
    signals = []
    for leg_index, ev in enumerate(events, start=1):
        if max_legs_per_session is not None and leg_index > max_legs_per_session:
            continue

        window = fvgs[
            (fvgs["kind"] == ev.direction)
            & (fvgs.index >= ev.sweep_time)
            & (fvgs.index <= ev.mss_time + fvg_lookahead)
        ]
        if window.empty:
            continue
        fvg_row = window.iloc[0]
        fvg_time = window.index[0]

        if fvg_stop_mode == "fvg_bar1":
            bar1 = df.loc[fvg_row["bar1"]]
            stop = bar1["low"] if ev.direction == "bullish" else bar1["high"]
        else:
            stop = ev.sweep_price

        if entry_mode == "immediate_mss":
            key = (ev.sweep_time, ev.mss_time, ev.direction)
            if immediate_anchor is not None and key in immediate_anchor:
                entry, entry_time = immediate_anchor[key]
            else:
                entry = ev.mss_close
                entry_time = ev.mss_time
        elif require_reaction:
            # 反应确认只能从 MSS 真正确认之后开始找,即使FVG更早就已成形
            # (位移腿里缺口先出现、价格后续才收盘突破触发价确认MSS)——否则就是
            # 用了"MSS还没确认"时刻的K线来判断入场,属于未来数据泄露。
            reaction_start = max(fvg_time, ev.mss_time)
            reactive = find_reactive_entry(
                df, reaction_start, ev.direction, fvg_row["gap_low"], fvg_row["gap_high"], stop
            )
            if reactive is None:
                continue
            entry, entry_time, reaction_extreme = reactive
            # 反应已经证明"这个更浅的点才是真正的支撑/阻力",止损没必要死守最早那个
            # (往往远得多的)扫荡点——收紧到反应的极值点(留一点缓冲),风险算得更真实,
            # 而不是让"等反应"白白把风险做大而止盈目标没跟着变。
            buffer = max(1.0, 0.1 * abs(fvg_row["gap_high"] - fvg_row["gap_low"]))
            stop = reaction_extreme - buffer if ev.direction == "bullish" else reaction_extreme + buffer
        else:
            if fvg_entry_point == "ce":
                entry = (fvg_row["gap_low"] + fvg_row["gap_high"]) / 2
            else:
                entry = fvg_row["gap_high"] if ev.direction == "bullish" else fvg_row["gap_low"]
            entry_time = ev.mss_time  # 信号在MSS确认后才成立,回踩成交最早从这时刻算起

        known = df.loc[df.index <= ev.mss_time]
        leg_size = abs(ev.trigger_price - ev.sweep_price)
        if ev.direction == "bullish":
            prior_highs = alt_swings[
                (alt_swings.index < ev.sweep_time)
                & (alt_swings["kind"] == "high")
                & (alt_swings["price"] != ev.trigger_price)
            ]
            nearest_swing_target = (
                prior_highs["price"].max() if not prior_highs.empty else known["high"].max()
            )
            # 目标锚定在入场价往外加半腿——试过锚定在trigger_price(结构终点)而不是
            # 入场价,听起来更"原理正确",但实测让已验证有效的 fvg_retrace+daily bias
            # 基线胜率从62.9%掉到38%,所以改回来。真实回测结果优先于"听起来更合理"。
            fib_target = entry + 0.5 * leg_size
            target = fib_target if target_mode == "fib_half_leg" else nearest_swing_target
        else:
            prior_lows = alt_swings[
                (alt_swings.index < ev.sweep_time)
                & (alt_swings["kind"] == "low")
                & (alt_swings["price"] != ev.trigger_price)
            ]
            nearest_swing_target = (
                prior_lows["price"].min() if not prior_lows.empty else known["low"].min()
            )
            fib_target = entry - 0.5 * leg_size
            target = fib_target if target_mode == "fib_half_leg" else nearest_swing_target

        if target is None:
            continue

        if require_discount_premium:
            # 用"刚被扫荡的那条腿"本身的区间判断premium/discount(跟斐波那契止盈
            # 用的是同一条腿),而不是整个session从头到MSS确认的区间——后者在session
            # 刚开盘时区间太窄/太噪,到session后段又太陈旧,跟当前这笔交易的结构脱节。
            leg_high = max(ev.trigger_price, ev.sweep_price)
            leg_low = min(ev.trigger_price, ev.sweep_price)
            equilibrium = (leg_high + leg_low) / 2
            if ev.direction == "bullish" and entry > equilibrium:
                continue  # 只在 discount 区做多
            if ev.direction == "bearish" and entry < equilibrium:
                continue  # 只在 premium 区做空

        risk = abs(entry - stop)
        reward = abs(target - entry)
        if risk == 0:
            continue
        rr = reward / risk
        if rr < min_rr:
            continue

        signals.append(
            TradeSignal(
                direction=ev.direction,
                sweep_time=ev.sweep_time,
                sweep_price=ev.sweep_price,
                mss_time=ev.mss_time,
                fvg_time=fvg_time,
                leg_index=leg_index,
                entry=entry,
                entry_time=entry_time,
                stop=stop,
                target=target,
                rr=rr,
                in_macro=in_macro_window(ev.mss_time),
                in_discount_or_premium=True,
            )
        )
    return signals


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 20)

    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    sample = df.loc["2024-03-26 08:00":"2024-03-26 11:05"]
    swings = find_swings(sample, left=3, right=3)
    alt = alternate_swings(swings)
    events = find_mss_events(sample, alt)
    print(f"{len(events)} MSS events (clean, deduped):")
    for e in events:
        print(e)

    fvgs = find_fvgs(sample)
    sigs = build_signals(sample, events, fvgs, alt, min_rr=0.0)
    print(f"\n{len(sigs)} trade signals (no R:R filter):")
    for s in sigs:
        print(s)
