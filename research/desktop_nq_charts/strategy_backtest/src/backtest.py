"""
多日回测引擎:按交易日切分数据,每天在 AM session 窗口内跑 扫荡->MSS->FVG 信号,
模拟限价入场(等价格回踩到FVG才算成交)+ 止损止盈结局,汇总统计。
"""

from dataclasses import dataclass

import pandas as pd

from src.fvg import find_fvgs
from src.market_structure import alternate_swings, find_swings
from src.signals import build_signals, find_mss_events, in_macro_window

SESSION_START = "08:00"
SESSION_END = "11:30"

DEGRADED_DAYS = {"2024-09-18", "2025-09-17", "2025-09-24"}


@dataclass
class Trade:
    date: str
    direction: str
    sweep_time: pd.Timestamp
    mss_time: pd.Timestamp
    entry_time: pd.Timestamp  # 信号成立、开始等待回踩成交的起始时刻(不是真正成交时刻)
    fill_time: pd.Timestamp | None  # 价格真正回踩碰到入场位、实际成交的那根K线时刻
    entry: float
    stop: float
    target: float
    rr: float
    in_macro: bool
    filled: bool
    outcome: str  # 'target' / 'stop' / 'unfilled' / 'open_at_session_end'
    exit_time: pd.Timestamp | None
    r_multiple: float


def simulate_fill_and_outcome(
    df: pd.DataFrame,
    sig,
    session_end_ts: pd.Timestamp,
    require_reaction: bool,
    max_fill_delay: pd.Timedelta | None = None,
    instant_fill: bool = False,
) -> Trade:
    future = df.loc[(df.index > sig.entry_time) & (df.index <= session_end_ts)]
    fill_deadline = sig.entry_time + max_fill_delay if max_fill_delay is not None else None

    # require_reaction=True 或 instant_fill=True(entry_mode='immediate_mss')时,entry
    # 已经是确认时刻的价格,fill_time 就是 entry_time 本身;否则维持"价格回踩触碰到FVG
    # 边界才算成交"的模拟,真正成交时刻记录在 fill_time 里,不能再用 entry_time 当成交
    # 时间(那只是开始扫描的起点)。max_fill_delay 限制:超过这个时间还没回踩到就算信号
    # 作废(银弹策略讲究一小时内搞定,不该放着限价单无限期等下去)。
    filled = require_reaction or instant_fill
    fill_time = sig.entry_time if filled else None
    outcome = "unfilled"
    exit_time = None
    r_multiple = 0.0

    for ts, bar in future.iterrows():
        if not filled:
            if fill_deadline is not None and ts > fill_deadline:
                break
            if bar["low"] <= sig.entry <= bar["high"]:
                filled = True
                fill_time = ts
            else:
                continue

        if sig.direction == "bullish":
            if bar["low"] <= sig.stop:
                outcome, exit_time = "stop", ts
                r_multiple = -1.0
                break
            if bar["high"] >= sig.target:
                outcome, exit_time = "target", ts
                r_multiple = sig.rr
                break
        else:
            if bar["high"] >= sig.stop:
                outcome, exit_time = "stop", ts
                r_multiple = -1.0
                break
            if bar["low"] <= sig.target:
                outcome, exit_time = "target", ts
                r_multiple = sig.rr
                break

    if filled and outcome == "unfilled":
        outcome = "open_at_session_end"

    return Trade(
        date=str(sig.mss_time.date()),
        direction=sig.direction,
        sweep_time=sig.sweep_time,
        mss_time=sig.mss_time,
        entry_time=sig.entry_time,
        fill_time=fill_time,
        entry=sig.entry,
        stop=sig.stop,
        target=sig.target,
        rr=sig.rr,
        in_macro=sig.in_macro,
        filled=filled,
        outcome=outcome,
        exit_time=exit_time,
        r_multiple=r_multiple,
    )


def run_backtest(
    df: pd.DataFrame,
    min_rr: float = 1.0,
    require_macro: bool = False,
    swing_left: int = 3,
    swing_right: int = 3,
    target_mode: str = "nearest_swing",
    require_reaction: bool = False,
    max_legs_per_session: int | None = None,
    require_discount_premium: bool = False,
    session_start: str = SESSION_START,
    session_end: str = SESSION_END,
    max_fill_delay: pd.Timedelta | None = None,
    entry_mode: str = "fvg_retrace",
    fvg_entry_point: str = "edge",
    fvg_stop_mode: str = "sweep",
    killzone_windows: list[tuple[str, str]] | None = None,
    daily_bias_map: dict | None = None,
) -> list[Trade]:
    """
    killzone_windows: 和 require_macro 的用法一样——不缩小 session_start/session_end
    的结构探测范围(swing/sweep/MSS/FVG 仍然用完整 session 算,保留足够的历史摆动点
    上下文),只在信号生成之后,按 sig.mss_time 是否落在这些时间窗口内做事后过滤。
    这是为了修复之前直接把 session_start/session_end 收窄到银弹1小时窗口本身
    (比如 10:00-11:00)导致的 bug:那样会让 find_swings/find_mss_events 只能看到
    窗口内这一小时的K线,丢失窗口开始前已经形成的摆动结构,严重低估真实信号数量,
    STRATEGY.md 里 v3 系列"严格银弹窗口"的历史数字就是这样跑出来、且事后验证对不上的。
    用这个参数配合更宽的 session_start/session_end(比如整个 RTH)才是正确用法。
    daily_bias_map: {date: (prev_high, prev_low)},来自 trend.py 的
    compute_ict_daily_bias——真正的"前一交易日区间"版本,而不是
    require_discount_premium 用的"本次扫荡腿区间"版本。按 sig.entry 相对这个区间的
    premium/discount 过滤方向,同样是事后过滤,不影响信号生成本身。
    """
    trades = []
    dates = sorted(set(df.index.date))

    for d in dates:
        d_str = str(d)
        if d_str in DEGRADED_DAYS:
            continue

        try:
            day_start = pd.Timestamp(f"{d_str} {session_start}", tz=df.index.tz)
            day_end = pd.Timestamp(f"{d_str} {session_end}", tz=df.index.tz)
        except ValueError:
            continue  # 夏令时切换日(比如3月的"跳过一小时"),这天的session窗口不存在,跳过
        session = df.loc[(df.index >= day_start) & (df.index <= day_end)]
        if len(session) < 50:
            continue

        swings = find_swings(session, left=swing_left, right=swing_right)
        alt = alternate_swings(swings)
        if len(alt) < 3:
            continue

        events = find_mss_events(session, alt)
        if not events:
            continue

        fvgs = find_fvgs(session)
        sigs = build_signals(
            session,
            events,
            fvgs,
            alt,
            min_rr=min_rr,
            target_mode=target_mode,
            require_reaction=require_reaction,
            max_legs_per_session=max_legs_per_session,
            require_discount_premium=require_discount_premium,
            entry_mode=entry_mode,
            fvg_entry_point=fvg_entry_point,
            fvg_stop_mode=fvg_stop_mode,
        )

        instant_fill = entry_mode == "immediate_mss"
        for sig in sigs:
            if require_macro and not sig.in_macro:
                continue
            if killzone_windows is not None and not in_macro_window(sig.mss_time, killzone_windows):
                continue
            if daily_bias_map is not None:
                bias = daily_bias_map.get(sig.mss_time.date())
                if bias is None:
                    continue
                prev_high, prev_low = bias
                equilibrium = (prev_high + prev_low) / 2
                if sig.direction == "bullish" and sig.entry > equilibrium:
                    continue
                if sig.direction == "bearish" and sig.entry < equilibrium:
                    continue
            trades.append(
                simulate_fill_and_outcome(session, sig, day_end, require_reaction, max_fill_delay, instant_fill)
            )

    return trades


def run_backtest_hybrid(
    df: pd.DataFrame,
    min_rr_retrace: float = 1.0,
    min_rr_immediate: float = 0.8,
    swing_left: int = 3,
    swing_right: int = 3,
    max_legs_per_session: int | None = None,
    session_start: str = SESSION_START,
    session_end: str = SESSION_END,
    switch_after: pd.Timedelta = pd.Timedelta(minutes=30),
    killzone_windows: list[tuple[str, str]] | None = None,
    daily_bias_map: dict | None = None,
    fvg_entry_point: str = "edge",
    fvg_stop_mode: str = "sweep",
) -> list[Trade]:
    """
    fvg_entry_point / fvg_stop_mode:同 build_signals 里的参数,直接透传给两套信号
    (CE中点入场对immediate_sigs没有意义,entry_mode='immediate_mss'时会被忽略,但
    fvg_stop_mode 对两者都生效,因为止损计算在entry_mode分支之前)。

    killzone_windows / daily_bias_map:和 run_backtest 里的用法一样——事后按
    sig.mss_time / sig.entry 过滤,不收窄 session_start/session_end 本身的探测范围
    (见 run_backtest 的同名参数注释,这里之前漏加了同样的修复)。

    每个MSS事件优先按"等回踩FVG"打(斐波那契半腿目标,已验证62.9%胜率的配置);
    如果在 switch_after 时长内没等到回踩,放弃等待,改用"放弃那一刻的实时价格"直接
    入场接住(最近前高前低目标)——注意是放弃那一刻的实时价格,不是MSS确认时刻的旧
    价格(用旧价格是look-ahead:真实交易里你不可能等了半天发现没回踩、再穿越回去用
    老价格下单)。switch_after=0分钟 等价于"完全不等,MSS一确认就直接入场"。
    同一个MSS事件只产出一笔交易,不会重复计入。
    """
    trades = []
    dates = sorted(set(df.index.date))

    for d in dates:
        d_str = str(d)
        if d_str in DEGRADED_DAYS:
            continue

        try:
            day_start = pd.Timestamp(f"{d_str} {session_start}", tz=df.index.tz)
            day_end = pd.Timestamp(f"{d_str} {session_end}", tz=df.index.tz)
        except ValueError:
            continue  # 夏令时切换日(比如3月的"跳过一小时"),这天的session窗口不存在,跳过
        session = df.loc[(df.index >= day_start) & (df.index <= day_end)]
        if len(session) < 50:
            continue

        swings = find_swings(session, left=swing_left, right=swing_right)
        alt = alternate_swings(swings)
        if len(alt) < 3:
            continue

        events = find_mss_events(session, alt)
        if not events:
            continue

        fvgs = find_fvgs(session)

        # 给每个事件算好"放弃等待那一刻"的真实价格(不是MSS确认时的旧价格)
        anchor = {}
        for ev in events:
            switch_time = ev.mss_time + switch_after
            future = session.loc[session.index >= switch_time]
            if future.empty:
                continue
            bar_ts = future.index[0]
            anchor[(ev.sweep_time, ev.mss_time, ev.direction)] = (future.iloc[0]["close"], bar_ts)

        retrace_sigs = build_signals(
            session, events, fvgs, alt, min_rr=min_rr_retrace,
            target_mode="fib_half_leg", max_legs_per_session=max_legs_per_session,
            fvg_entry_point=fvg_entry_point, fvg_stop_mode=fvg_stop_mode,
        )
        immediate_sigs = build_signals(
            session, events, fvgs, alt, min_rr=min_rr_immediate,
            target_mode="nearest_swing", max_legs_per_session=max_legs_per_session,
            entry_mode="immediate_mss", immediate_anchor=anchor,
            fvg_stop_mode=fvg_stop_mode,
        )
        retrace_by_key = {(s.sweep_time, s.mss_time, s.direction): s for s in retrace_sigs}
        immediate_by_key = {(s.sweep_time, s.mss_time, s.direction): s for s in immediate_sigs}

        # 两套信号的并集:一个事件只要在任意一套规则下合格,就有资格参与"先等回踩、
        # 不行再直接入场"的流程——不能要求必须先通过斐波那契目标的盈亏比门槛才有
        # 资格尝试立即入场兜底,那样会漏掉"斐波那契目标盈亏比不够、但最近前高前低
        # 目标盈亏比够"的事件。
        def passes_bias(sig_entry: float, direction: str, mss_time: pd.Timestamp) -> bool:
            # 每种入场方式(回踩 vs 直接入场)用自己的成交价各自判断premium/discount,
            # 两者成交价不同,不能用其中一个的判断结果代替另一个。
            if daily_bias_map is None:
                return True
            bias = daily_bias_map.get(mss_time.date())
            if bias is None:
                return False
            prev_high, prev_low = bias
            equilibrium = (prev_high + prev_low) / 2
            if direction == "bullish" and sig_entry > equilibrium:
                return False
            if direction == "bearish" and sig_entry < equilibrium:
                return False
            return True

        all_keys = set(retrace_by_key) | set(immediate_by_key)
        for key in all_keys:
            sweep_time, mss_time, direction = key
            if killzone_windows is not None and not in_macro_window(mss_time, killzone_windows):
                continue

            retrace_sig = retrace_by_key.get(key)
            trade = None
            if retrace_sig is not None and passes_bias(retrace_sig.entry, direction, mss_time):
                trade = simulate_fill_and_outcome(session, retrace_sig, day_end, False, switch_after, False)
                if trade.filled:
                    trades.append(trade)
                    continue
            fallback_sig = immediate_by_key.get(key)
            if fallback_sig is not None and passes_bias(fallback_sig.entry, direction, mss_time):
                trades.append(simulate_fill_and_outcome(session, fallback_sig, day_end, False, None, True))
            elif trade is not None:
                trades.append(trade)  # 回踩没成交、直接入场又被daily bias拦住,保留原始的"unfilled"记录

    return trades


def summarize(trades: list[Trade]) -> dict:
    filled = [t for t in trades if t.filled and t.outcome in ("target", "stop")]
    n = len(filled)
    if n == 0:
        return {"signals": len(trades), "filled_resolved": 0}
    wins = [t for t in filled if t.outcome == "target"]
    total_r = sum(t.r_multiple for t in filled)
    return {
        "signals": len(trades),
        "filled_resolved": n,
        "unfilled": sum(1 for t in trades if not t.filled),
        "open_at_session_end": sum(1 for t in trades if t.outcome == "open_at_session_end"),
        "win_rate": len(wins) / n,
        "avg_r": total_r / n,
        "total_r": total_r,
        "avg_rr_offered": sum(t.rr for t in filled) / n,
    }


if __name__ == "__main__":
    df = pd.read_parquet("data/processed/mnq_1min.parquet")
    trades = run_backtest(df, min_rr=1.0)
    stats = summarize(trades)
    print(f"period: {df.index.min().date()} -> {df.index.max().date()}")
    print(f"trading days processed, total signals/trades generated:")
    for k, v in stats.items():
        print(f"  {k}: {v}")
