# -*- coding: utf-8 -*-
"""
业绩追踪模块
============
记录每次选股 -> 回填持有期收益 -> 统计胜率与回撤，支持按参数组合分组对比，
便于针对性调整策略。

核心概念
--------
1) 胜率(win rate)   : 持有期内收益 > 0 的选股占比（分 T+1 / T+3 / T+5）
2) 盈亏比(profit factor): 平均盈利 / 平均亏损绝对值，>1 表示赚多亏少
3) 个股最大浮亏    : 入选后持有期内 (期间最低价 - 入选价) / 入选价，衡量单票风险
4) 策略最大回撤    : 把每个选股日的等权组合收益串成净值曲线，峰值到谷值的最大跌幅

台账字段见 LEDGER_COLUMNS。所有统计函数为纯计算，可离线测试。
"""
import os

import numpy as np
import pandas as pd

import config
from utils.helpers import log, safe_float, fmt_date, today_str

# 台账列
LEDGER_COLUMNS = [
    "select_date",   # 选股日期 YYYYMMDD
    "code",          # 股票代码
    "name",          # 股票名称
    "entry_price",   # 入选价（选股当日收盘价）
    "score",         # 综合评分
    "params",        # 参数组合标签
    "ret_t1",        # T+1 收益(%)
    "ret_t3",        # T+3 收益(%)
    "ret_t5",        # T+5 收益(%)
    "mdd",           # 个股持有期最大浮亏(%)（负数）
    "status",        # pending / done / invalid
]

# 默认持有周期（交易日）
DEFAULT_HOLD_DAYS = (1, 3, 5)


# ---------------------------------------------------------------------------
# 纯计算函数（无网络依赖，可离线测试）
# ---------------------------------------------------------------------------
def win_rate(returns, threshold=0.0):
    """胜率：收益 > threshold 的比例。返回 0~1 的浮点数。"""
    s = pd.Series(returns, dtype=float).dropna()
    if len(s) == 0:
        return 0.0
    return float((s > threshold).mean())


def profit_factor(returns):
    """盈亏比：平均盈利 / 平均亏损绝对值。无亏损时返回 inf，无样本返回 0。"""
    s = pd.Series(returns, dtype=float).dropna()
    if len(s) == 0:
        return 0.0
    gains = s[s > 0]
    losses = s[s < 0]
    avg_gain = gains.mean() if len(gains) else 0.0
    avg_loss = abs(losses.mean()) if len(losses) else 0.0
    if avg_loss == 0:
        return float("inf") if avg_gain > 0 else 0.0
    return float(avg_gain / avg_loss)


def equity_curve(daily_returns):
    """由每期收益率序列(百分数)构造净值曲线，起点为 1.0。"""
    s = pd.Series(daily_returns, dtype=float).fillna(0.0)
    return (1.0 + s / 100.0).cumprod()


def max_drawdown(equity):
    """
    最大回撤：净值曲线从历史峰值到谷值的最大跌幅，返回正数百分比。
    例如峰值 1.2 跌到 0.96 -> 20.0
    """
    s = pd.Series(equity, dtype=float)
    if len(s) == 0:
        return 0.0
    peak = s.cummax()
    dd = (peak - s) / peak * 100.0
    return float(dd.max())


def stock_max_drawdown(prices):
    """
    个股买入后最大浮亏(%)：以首个价格为成本，持有期内最低价相对成本的跌幅，
    返回正数百分比（如 8.5 表示最多浮亏 8.5%）。
    """
    s = pd.Series(prices, dtype=float).dropna()
    if len(s) == 0:
        return 0.0
    cost = s.iloc[0]
    if cost <= 0:
        return 0.0
    return float((cost - s.min()) / cost * 100.0)


# ---------------------------------------------------------------------------
# 参数组合标签
# ---------------------------------------------------------------------------
def make_params_tag():
    """根据当前 config 生成参数组合标签，用于分组对比不同策略配置。"""
    ma = getattr(config, "MA_MODE", "all")
    gap = "on" if getattr(config, "GAP_ENABLED", True) else "off"
    macro = "on" if getattr(config, "MACRO_ENABLED", True) else "off"
    cap = int(getattr(config, "MAX_MARKET_CAP", 1000))
    return f"MA({ma})_GAP({gap})_MACRO({macro})_CAP({cap})"


# ---------------------------------------------------------------------------
# 台账管理
# ---------------------------------------------------------------------------
class PerformanceTracker:
    """选股业绩追踪器：记录 -> 回填 -> 统计"""

    def __init__(self, ledger_path=None):
        self.ledger_path = ledger_path or os.path.join(
            config.OUTPUT_DIR, getattr(config, "PERFORMANCE_LEDGER", "performance_ledger.csv")
        )

    # ---------- 读 / 写台账 ----------
    def load(self):
        if not os.path.exists(self.ledger_path):
            return pd.DataFrame(columns=LEDGER_COLUMNS)
        try:
            df = pd.read_csv(self.ledger_path, dtype={"code": str})
            for c in LEDGER_COLUMNS:
                if c not in df.columns:
                    df[c] = np.nan
            df["code"] = df["code"].astype(str).str.zfill(6)
            return df[LEDGER_COLUMNS]
        except Exception as e:  # noqa: BLE001 - 台账损坏时给出提示并重建
            log(f"读取台账失败({e})，将使用空台账", "WARN")
            return pd.DataFrame(columns=LEDGER_COLUMNS)

    def save(self, df):
        os.makedirs(os.path.dirname(self.ledger_path) or ".", exist_ok=True)
        df.to_csv(self.ledger_path, index=False, encoding="utf-8-sig")

    # ---------- 记录选股 ----------
    def record(self, df_selected, params=None, select_date=None):
        """
        把一次选股结果写入台账（只记录尚未入库的 选股日期+代码 组合）。
        df_selected 兼容中英文列名。
        """
        if df_selected is None or df_selected.empty:
            return 0
        params = params or make_params_tag()
        select_date = select_date or today_str()

        # 列名兼容
        col_code = next((c for c in ("代码", "code") if c in df_selected.columns), None)
        col_name = next((c for c in ("名称", "name") if c in df_selected.columns), None)
        col_price = next((c for c in ("最新价", "price", "entry_price") if c in df_selected.columns), None)
        col_score = next((c for c in ("综合评分", "score") if c in df_selected.columns), None)
        if not col_code:
            log("选股结果缺少代码列，无法记录", "WARN")
            return 0

        ledger = self.load()
        exist = set(zip(ledger["select_date"].astype(str), ledger["code"].astype(str)))
        new_rows = []
        for _, row in df_selected.iterrows():
            code = str(row[col_code]).zfill(6)
            key = (str(select_date), code)
            if key in exist:
                continue
            new_rows.append({
                "select_date": str(select_date),
                "code": code,
                "name": row[col_name] if col_name else "",
                "entry_price": safe_float(row[col_price]) if col_price else np.nan,
                "score": safe_float(row[col_score]) if col_score else np.nan,
                "params": params,
                "ret_t1": np.nan, "ret_t3": np.nan, "ret_t5": np.nan,
                "mdd": np.nan, "status": "pending",
            })
            exist.add(key)
        if not new_rows:
            log("本次选股已全部入库，无新增记录")
            return 0
        ledger = pd.concat([ledger, pd.DataFrame(new_rows)], ignore_index=True)
        self.save(ledger[LEDGER_COLUMNS])
        log(f"业绩台账新增 {len(new_rows)} 条选股记录 -> {self.ledger_path}")
        return len(new_rows)

    # ---------- 回填收益 ----------
    def update(self, fetcher, hold_days=DEFAULT_HOLD_DAYS, lookback=None):
        """
        用历史K线回填 pending 记录的 T+N 收益与个股最大浮亏。
        收益基准 = 选股当日收盘价（而非实时快照价），保证口径一致。
        """
        ledger = self.load()
        pending = ledger[ledger["status"] == "pending"]
        if pending.empty:
            log("台账无待回填记录")
            return {"updated": 0, "invalid": 0}

        lookback = lookback or getattr(config, "PERF_LOOKBACK_DAYS", 120)
        max_hold = max(hold_days)
        updated = invalid = 0
        # 按代码分组拉取历史，减少重复请求
        by_code = {}
        for code, grp in pending.groupby("code"):
            try:
                hist = fetcher.get_history(code, days=lookback)
            except Exception as e:  # noqa: BLE001 - 单只失败不影响其它
                log(f"{code} 历史行情获取失败: {e}", "WARN")
                hist = None
            by_code[code] = hist

        for idx, rec in pending.iterrows():
            hist = by_code.get(rec["code"])
            if hist is None or hist.empty or "date" not in hist.columns or "close" not in hist.columns:
                ledger.at[idx, "status"] = "invalid"
                invalid += 1
                continue
            dates = hist["date"].apply(fmt_date).tolist()
            closes = pd.to_numeric(hist["close"], errors="coerce").tolist()
            d = str(rec["select_date"])
            try:
                pos = dates.index(d)
            except ValueError:
                # 选股日非交易日/停牌：找第一个 >= 选股日的位置
                later = [i for i, x in enumerate(dates) if x >= d]
                if not later:
                    ledger.at[idx, "status"] = "invalid"
                    invalid += 1
                    continue
                pos = later[0]
            entry = closes[pos]
            if not entry or entry <= 0 or np.isnan(entry):
                ledger.at[idx, "status"] = "invalid"
                invalid += 1
                continue
            ledger.at[idx, "entry_price"] = round(entry, 3)

            # T+N 收益
            for n in hold_days:
                j = pos + n
                val = np.nan
                if j < len(closes) and closes[j] and not np.isnan(closes[j]):
                    val = round((closes[j] / entry - 1) * 100, 2)
                ledger.at[idx, f"ret_t{n}"] = val

            # 个股持有期最大浮亏
            end = min(pos + max_hold, len(closes) - 1)
            segment = closes[pos:end + 1]
            ledger.at[idx, "mdd"] = round(stock_max_drawdown(segment), 2)
            ledger.at[idx, "status"] = "done"
            updated += 1

        self.save(ledger[LEDGER_COLUMNS])
        log(f"收益回填完成：更新 {updated} 条，无效 {invalid} 条")
        return {"updated": updated, "invalid": invalid}

    # ---------- 统计报告 ----------
    def report(self, hold=5, group_by_params=True):
        """
        生成业绩报告。
        hold: 用于胜率/净值的主持有周期(1/3/5)
        返回 dict，含总体指标、净值曲线、按参数分组表。
        """
        ledger = self.load()
        df = ledger[ledger["status"] == "done"].copy()
        ret_col = f"ret_t{hold}"
        if df.empty or ret_col not in df.columns:
            return {"empty": True}

        rets = pd.to_numeric(df[ret_col], errors="coerce").dropna()
        # 按选股日聚合为等权组合收益（一个选股日算一期）
        daily = df.groupby("select_date")[ret_col].mean().sort_index().dropna()
        eq = equity_curve(daily)

        overall = {
            "hold_days": hold,
            "total_picks": int(len(df)),
            "evaluated": int(len(rets)),
            "select_days": int(len(daily)),
            "win_rate": win_rate(rets),
            "avg_return": float(rets.mean()) if len(rets) else 0.0,
            "median_return": float(rets.median()) if len(rets) else 0.0,
            "avg_win": float(rets[rets > 0].mean()) if (rets > 0).any() else 0.0,
            "avg_loss": float(rets[rets < 0].mean()) if (rets < 0).any() else 0.0,
            "profit_factor": profit_factor(rets),
            "stock_avg_mdd": float(pd.to_numeric(df["mdd"], errors="coerce").mean()),
            "strategy_max_dd": max_drawdown(eq),
            "equity_final": float(eq.iloc[-1]) if len(eq) else 1.0,
        }

        # 各周期胜率
        by_horizon = {}
        for n in DEFAULT_HOLD_DAYS:
            col = f"ret_t{n}"
            if col in df.columns:
                r = pd.to_numeric(df[col], errors="coerce").dropna()
                by_horizon[n] = {
                    "win_rate": win_rate(r),
                    "avg_return": float(r.mean()) if len(r) else 0.0,
                    "samples": int(len(r)),
                }
        overall["by_horizon"] = by_horizon

        # 按参数组合分组
        grouped = None
        if group_by_params and "params" in df.columns:
            rows = []
            for params, g in df.groupby("params"):
                r = pd.to_numeric(g[ret_col], errors="coerce").dropna()
                gd = g.groupby("select_date")[ret_col].mean().sort_index().dropna()
                ge = equity_curve(gd)
                rows.append({
                    "params": params,
                    "样本数": int(len(r)),
                    "胜率(%)": round(win_rate(r) * 100, 1),
                    "平均收益(%)": round(float(r.mean()), 2) if len(r) else 0.0,
                    "盈亏比": round(profit_factor(r), 2),
                    "策略最大回撤(%)": round(max_drawdown(ge), 2),
                    "期末净值": round(float(ge.iloc[-1]), 4) if len(ge) else 1.0,
                })
            grouped = pd.DataFrame(rows).sort_values("胜率(%)", ascending=False).reset_index(drop=True)

        return {
            "empty": False,
            "overall": overall,
            "equity_curve": eq,
            "grouped": grouped,
            "ledger": df,
        }


# ---------------------------------------------------------------------------
# 模拟数据（用于无实盘数据时验证报告逻辑）
# ---------------------------------------------------------------------------
def demo_ledger(days=20, seed=42):
    """
    生成模拟的已评价台账，覆盖多个选股日、多组参数、不同胜率水平，
    用于离线验证胜率/回撤/分组统计逻辑。返回 DataFrame。
    """
    rng = np.random.RandomState(seed)
    rows = []
    params_sets = [
        "MA(all)_GAP(on)_MACRO(on)_CAP(1000)",
        "MA(any)_GAP(off)_MACRO(on)_CAP(1000)",
        "MA(all)_GAP(on)_MACRO(off)_CAP(500)",
    ]
    # 各组真实胜率差异，便于观察分组对比效果
    p_up = [0.62, 0.48, 0.55]
    base_date = pd.Timestamp("2024-06-03")
    for d in range(days):
        date = (base_date + pd.Timedelta(days=d)).strftime("%Y%m%d")
        for pi, params in enumerate(params_sets):
            n = rng.randint(3, 7)  # 每个选股日每组 3~6 只
            for _ in range(n):
                up = rng.rand() < p_up[pi]
                r = rng.uniform(0.3, 6.0) if up else -rng.uniform(0.3, 4.5)
                rows.append({
                    "select_date": date,
                    "code": f"{rng.randint(1, 60):06d}",
                    "name": f"模拟{pi}",
                    "entry_price": round(rng.uniform(5, 80), 2),
                    "score": round(rng.uniform(50, 90), 1),
                    "params": params,
                    "ret_t1": round(r * 0.4 + rng.normal(0, 0.5), 2),
                    "ret_t3": round(r * 0.7 + rng.normal(0, 0.6), 2),
                    "ret_t5": round(r, 2),
                    "mdd": round(abs(min(r, 0)) + rng.uniform(0.5, 3.0), 2),
                    "status": "done",
                })
    return pd.DataFrame(rows)[LEDGER_COLUMNS]
