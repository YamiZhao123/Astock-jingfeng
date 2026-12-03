# -*- coding: utf-8 -*-
"""技术面筛选：均线金叉/多头排列 + 向上跳空缺口（未回补）"""
import config
from utils.helpers import safe_float


class TechnicalFilter:
    """
    来自「股神大会」张敬峰的选股思路：
      1) 5日均线上穿 30/60/89 日均线（任一或全部）
      2) 强势股追加条件：存在向上跳空缺口且未回补
    """

    def __init__(self, fetcher):
        self.fetcher = fetcher

    def check(self, code: str):
        hist = self.fetcher.get_history(code)
        if hist is None or len(hist) < max(config.MA_LONG) + 5:
            return False, {"reason": "历史数据不足"}

        close = hist["close"]
        ma_short = close.rolling(config.MA_SHORT).mean()

        # ---- 均线判定 ----
        ma_detail = {}
        for m in config.MA_LONG:
            ma_long = close.rolling(m).mean()
            if config.MA_CROSS_STRICT:
                # 严格金叉：昨日短均线在长均线下方，今日上穿
                ok = bool(ma_short.iloc[-2] <= ma_long.iloc[-2]
                          and ma_short.iloc[-1] > ma_long.iloc[-1])
            else:
                # 多头排列站稳：短均线在长均线上方且短均线仍上行
                ok = bool(ma_short.iloc[-1] > ma_long.iloc[-1]
                          and ma_short.iloc[-1] > ma_short.iloc[-2])
            ma_detail[f"MA{m}"] = ok

        ma_ok = all(ma_detail.values()) if config.MA_MODE == "all" else any(ma_detail.values())
        if not ma_ok:
            return False, {"reason": "均线未站上", "ma": ma_detail}

        # ---- 跳空缺口判定 ----
        gap = self._check_gap(hist)
        if config.GAP_ENABLED and not gap["ok"]:
            return False, {"reason": "无有效向上缺口", "ma": ma_detail, "gap": gap}

        return True, {
            "ma": ma_detail,
            "gap": gap,
            "ma5": round(safe_float(ma_short.iloc[-1]), 2),
        }

    def _check_gap(self, df):
        """向上跳空缺口：当日最低价 > 前一日最高价，且可选要求未回补"""
        highs = df["high"].values
        lows = df["low"].values
        dates = df["date"].astype(str).values
        n = len(df)
        start = max(1, n - 1 - config.GAP_LOOKBACK)

        for i in range(n - 1, start - 1, -1):
            prev_high = safe_float(highs[i - 1])
            cur_low = safe_float(lows[i])
            if prev_high <= 0 or cur_low <= prev_high:
                continue
            gap_pct = (cur_low - prev_high) / prev_high * 100
            if gap_pct < config.GAP_MIN_PCT:
                continue
            # 缺口形成后最低价跌破缺口下沿 => 已回补
            if config.GAP_REQUIRE_UNFILLED:
                if safe_float(lows[i:].min()) < prev_high * 0.998:
                    continue
            return {"ok": True, "date": str(dates[i]), "gap_pct": round(gap_pct, 2)}
        return {"ok": False, "date": "", "gap_pct": 0.0}
