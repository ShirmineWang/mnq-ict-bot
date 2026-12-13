"""
多日回测引擎:按交易日切分数据,每天在 AM session 窗口内跑 扫荡->MSS->FVG 信号,
模拟限价入场(等价格回踩到FVG才算成交)+ 止损止盈结局,汇总统计。
"""

from dataclasses import dataclass

import pandas as pd

from src.fvg import find_fvgs
from src.market_structure import alternate_swings, find_swings, has_equal_level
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
    mfe_r: float = 0.0  # 诊断用:成交后到离场为止,价格顺方向最多走到过几倍R(不管最终按什么出场)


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
    risk = abs(sig.entry - sig.stop)
    mfe_r = 0.0  # 诊断字段:不影响出场逻辑本身,只记录成交后顺方向最多走到过几倍R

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
            if risk > 0:
                mfe_r = max(mfe_r, (bar["high"] - sig.entry) / risk)
            if bar["low"] <= sig.stop:
                outcome, exit_time = "stop", ts
                r_multiple = -1.0
                break
            if bar["high"] >= sig.target:
                outcome, exit_time = "target", ts
                r_multiple = sig.rr
                break
        else:
            if risk > 0:
                mfe_r = max(mfe_r, (sig.entry - bar["low"]) / risk)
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
        mfe_r=mfe_r,
    )


def simulate_managed_exit(
    df: pd.DataFrame,
    sig,
    session_end_ts: pd.Timestamp,
    max_fill_delay: pd.Timedelta | None = None,
    breakeven_at_r: float | None = None,
    trail_trigger_r: float | None = None,
    trail_distance_r: float = 1.0,
    partial_at_r: float | None = None,
    partial_fraction: float = 0.5,
    hard_target_r: float | None = None,
) -> Trade:
    """
    和 simulate_fill_and_outcome 用同样的"回踩成交"模拟,但出场规则可配置:
    - breakeven_at_r: 浮盈达到这个R数后,把止损移到入场价(保本)。None=不启用。
    - trail_trigger_r / trail_distance_r: 浮盈达到trail_trigger_r后开始跟踪止损,
      止损始终保持在"成交以来顺方向最高/最低点"往回trail_distance_r个R的位置,
      只会越跟越紧(单向移动,不会松动)。None=不启用跟踪。
    - partial_at_r / partial_fraction: 浮盈达到partial_at_r时,平掉partial_fraction
      比例的仓位,锁定这部分的收益;剩余仓位继续按上面的保本/跟踪规则走。None=不分批。
    - hard_target_r: 剩余仓位的硬止盈上限(达到后强制全部平仓)。None=不设上限,
      一直跟踪到止损或session结束。

    同一根K线内止损和出场条件都触发时,和原函数一样保守地认为止损先触发
    (`risk`不等于0是前提,避免除零)。session结束时仍有仓位(没有被打止损/触发
    止盈/触发硬止盈上限)的话,按最后一根K线收盘价结算,outcome记为
    'open_at_session_end'。
    """
    future = df.loc[(df.index > sig.entry_time) & (df.index <= session_end_ts)]
    fill_deadline = sig.entry_time + max_fill_delay if max_fill_delay is not None else None
    risk = abs(sig.entry - sig.stop)
    bullish = sig.direction == "bullish"

    filled = False
    fill_time = None
    outcome = "unfilled"
    exit_time = None
    r_multiple = 0.0
    mfe_r = 0.0

    dynamic_stop = sig.stop
    breakeven_done = False
    partial_done = False
    partial_r_realized = 0.0
    remaining_fraction = 1.0
    best_favorable_price = None  # 只在trail_trigger_r触发之后才开始记录

    last_close = None
    last_ts = None

    for ts, bar in future.iterrows():
        if not filled:
            if fill_deadline is not None and ts > fill_deadline:
                break
            if bar["low"] <= sig.entry <= bar["high"]:
                filled = True
                fill_time = ts
            else:
                continue

        last_close, last_ts = bar["close"], ts
        if risk == 0:
            continue

        favorable_now = (bar["high"] - sig.entry) / risk if bullish else (sig.entry - bar["low"]) / risk
        mfe_r = max(mfe_r, favorable_now)

        # 关键:止损判定必须先用"上一根K线结束时就已经定好"的 dynamic_stop,
        # 不能用这根K线自己的高/低先把止损往有利方向移动、再拿同一根K线的
        # 另一侧去触发这个刚移动过的止损——那是同一根K线内的未来数据泄露
        # (1分钟K线内到底是先摸高还是先摸低,OHLC数据根本不知道,不能假设对
        # 自己有利的顺序)。所以本bar的出场判定全部用进入这根K线前的状态,
        # 保本/跟踪止损/分批止盈的"更新"放到判定之后,只影响下一根K线。
        stop_hit = bar["low"] <= dynamic_stop if bullish else bar["high"] >= dynamic_stop
        if stop_hit:
            remainder_r = (dynamic_stop - sig.entry) / risk if bullish else (sig.entry - dynamic_stop) / risk
            r_multiple = partial_r_realized + remainder_r * remaining_fraction
            outcome, exit_time = "stop" if dynamic_stop == sig.stop else "trail_stop", ts
            break

        if hard_target_r is not None:
            target_hit = favorable_now >= hard_target_r
            if target_hit:
                r_multiple = partial_r_realized + hard_target_r * remaining_fraction
                outcome, exit_time = "target", ts
                break

        # 没有在这根K线出场,才允许这根K线的高/低去更新保本/跟踪/分批状态,
        # 从下一根K线开始生效。
        if partial_at_r is not None and not partial_done and favorable_now >= partial_at_r:
            partial_r_realized = partial_at_r * partial_fraction
            remaining_fraction = 1.0 - partial_fraction
            partial_done = True

        if breakeven_at_r is not None and not breakeven_done and favorable_now >= breakeven_at_r:
            dynamic_stop = sig.entry
            breakeven_done = True

        if trail_trigger_r is not None and favorable_now >= trail_trigger_r:
            bar_extreme = bar["high"] if bullish else bar["low"]
            best_favorable_price = (
                bar_extreme if best_favorable_price is None
                else (max(best_favorable_price, bar_extreme) if bullish else min(best_favorable_price, bar_extreme))
            )
            candidate_stop = (
                best_favorable_price - trail_distance_r * risk if bullish
                else best_favorable_price + trail_distance_r * risk
            )
            dynamic_stop = max(dynamic_stop, candidate_stop) if bullish else min(dynamic_stop, candidate_stop)

    if filled and outcome == "unfilled":
        outcome = "open_at_session_end"
        if last_close is not None and risk > 0:
            mtm_r = (last_close - sig.entry) / risk if bullish else (sig.entry - last_close) / risk
            r_multiple = partial_r_realized + mtm_r * remaining_fraction
            exit_time = last_ts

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
        mfe_r=mfe_r,
    )


def run_backtest_managed(
    df: pd.DataFrame,
    min_rr: float = 1.0,
    swing_left: int = 3,
    swing_right: int = 3,
    max_legs_per_session: int | None = None,
    session_start: str = SESSION_START,
    session_end: str = SESSION_END,
    killzone_windows: list[tuple[str, str]] | None = None,
    require_macro: bool = False,
    daily_bias_map: dict | None = None,
    fvg_entry_point: str = "edge",
    fvg_stop_mode: str = "sweep",
    max_fill_delay: pd.Timedelta | None = None,
    breakeven_at_r: float | None = None,
    trail_trigger_r: float | None = None,
    trail_distance_r: float = 1.0,
    partial_at_r: float | None = None,
    partial_fraction: float = 0.5,
    hard_target_r: float | None = None,
    require_equal_level: bool = False,
    equal_level_tolerance: float = 2.0,
) -> list[Trade]:
    """
    和 run_backtest 用同一套信号生成(扫荡+MSS+FVG,target_mode固定用
    'fib_half_leg'只是为了算出初始rr/sig.target,實際出场完全由上面
    simulate_managed_exit 的参数决定,不受target_mode里的固定止盈约束),
    只是把出场模拟换成 simulate_managed_exit。

    require_macro:在 killzone_windows 的基础上再叠加一层过滤——不止要求
    mss_time落在银弹1小时窗口内,还要求同时落在 ICT macro 窗口(默认每小时
    :50-:10 和 :20-:40,见 signals.py 的 DEFAULT_MACRO_WINDOWS)内。用户自己
    早期的截图笔记里明确提到"没在macro不做",这个过滤器之前只在 run_backtest
    (固定止盈止损版本)里支持,这次补到 managed 版本上来验证。

    require_equal_level / equal_level_tolerance:只接受"等高/等低点"被扫荡
    的信号——即被扫掉的那个摆动高/低点,在 equal_level_tolerance points 范围内
    还有至少一个同方向的更早摆动点(market_structure.py 的 has_equal_level)。
    ICT理论认为这种位置聚集了更多止损/突破单,是更高概率的流动性目标,不是
    随便一个单一摆动点都算数。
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
            continue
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
            session, events, fvgs, alt, min_rr=min_rr,
            target_mode="fib_half_leg", max_legs_per_session=max_legs_per_session,
            fvg_entry_point=fvg_entry_point, fvg_stop_mode=fvg_stop_mode,
        )

        for sig in sigs:
            if require_macro and not sig.in_macro:
                continue
            if killzone_windows is not None and not in_macro_window(sig.mss_time, killzone_windows):
                continue
            if require_equal_level:
                swept_kind = "high" if sig.direction == "bearish" else "low"
                if not has_equal_level(swings, swept_kind, sig.sweep_price, sig.sweep_time, equal_level_tolerance):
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
            trades.append(simulate_managed_exit(
                session, sig, day_end, max_fill_delay=max_fill_delay,
                breakeven_at_r=breakeven_at_r, trail_trigger_r=trail_trigger_r,
                trail_distance_r=trail_distance_r, partial_at_r=partial_at_r,
                partial_fraction=partial_fraction, hard_target_r=hard_target_r,
            ))

    return trades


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
