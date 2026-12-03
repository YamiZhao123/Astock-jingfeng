# -*- coding: utf-8 -*-
"""
宏观风控模块
============
  1) 大盘环境：上证指数跌破均线 -> 系统性风险，缩减推荐数量
  2) 商品预警：铜/铝/金/银/钢/铁矿/原油等大跌 -> 强周期板块风险预警
  3) 个股标注：候选股若属强周期板块且关联商品大跌 -> 打上宏观风险标签
"""
import akshare as ak

import config
from utils.helpers import safe_float, log


class MacroGuard:
    """宏观风险评估器"""

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.report = {}
        self._industry_cache = {}

    def assess(self):
        """评估当前宏观环境，返回报告并缓存"""
        log("宏观风险评估开始...")
        signals = []

        index_info = self._check_index()
        if index_info.get("risk"):
            signals.append(index_info["reason"])

        commodity_warnings = self._check_commodities()
        for w in commodity_warnings:
            signals.append(f"{w['name']}5日跌{w['drop_pct']:.1f}%")

        n = len(signals)
        if n >= config.MACRO_RISK_THRESHOLD["high"]:
            level = "高"
            advice = "建议大幅降低仓位或空仓观望，仅保留极强势个股"
        elif n >= config.MACRO_RISK_THRESHOLD["medium"]:
            level = "中"
            advice = "建议半仓以下，规避强周期板块，严格止损"
        else:
            level = "低"
            advice = "宏观环境平稳，可正常执行选股策略"

        self.report = {
            "level": level,
            "signals": signals,
            "index": index_info,
            "commodities": commodity_warnings,
            "advice": advice,
        }
        log(f"宏观风险等级: {level} | 信号: {signals or '无'} | {advice}")
        return self.report

    def check_stock(self, code: str):
        """对单只候选股做宏观风险标注"""
        if not config.MACRO_ENABLED:
            return {"macro_risk": "未启用", "industry": "", "reason": ""}
        industry = self.get_stock_industry(code)
        is_cyclical = any(kw in industry for kw in config.CYCLICAL_SECTORS)

        related = []
        for w in self.report.get("commodities", []):
            if any(kw in industry for kw in w["sectors"]):
                related.append(w["name"])

        if is_cyclical and related:
            return {
                "macro_risk": "高",
                "industry": industry,
                "reason": f"强周期板块({industry})，关联商品{','.join(related)}近期大跌",
            }
        if is_cyclical and self.report.get("level") in ("中", "高"):
            return {
                "macro_risk": "中",
                "industry": industry,
                "reason": f"强周期板块({industry})，宏观环境偏弱",
            }
        return {"macro_risk": "低", "industry": industry, "reason": ""}

    def get_stock_industry(self, code: str):
        """查询个股所属行业（带缓存），失败时返回空串"""
        code = str(code)
        if code not in self._industry_cache:
            industry = ""
            try:
                info = ak.stock_individual_info_em(symbol=code)
                if info is not None and not info.empty:
                    row = info[info["item"] == "行业"]
                    if not row.empty:
                        industry = str(row["value"].iloc[0])
            except Exception:  # noqa: BLE001 - 行业信息获取失败不影响主流程
                industry = ""
            self._industry_cache[code] = industry
        return self._industry_cache[code]

    # ---------------- 内部检查 ----------------
    def _check_index(self):
        try:
            idx = self.fetcher.get_index_history()
        except Exception:  # noqa: BLE001
            idx = None
        if idx is None or len(idx) < config.MACRO_INDEX_MA + 6:
            return {"risk": False, "reason": "", "value": None}

        close = idx["close"]
        ma = close.rolling(config.MACRO_INDEX_MA).mean()
        cur = safe_float(close.iloc[-1])
        ma_val = safe_float(ma.iloc[-1])
        chg5 = (cur / safe_float(close.iloc[-6]) - 1) * 100 if len(close) > 6 else 0.0

        risk, reason = False, ""
        if cur < ma_val:
            risk = True
            reason = f"上证指数({cur:.0f})跌破{config.MACRO_INDEX_MA}日均线({ma_val:.0f})"
        if chg5 <= config.COMMODITY_DROP_WARN_PCT:
            risk = True
            reason = f"上证指数5日跌{chg5:.1f}%，系统性走弱"
        return {
            "risk": risk, "reason": reason,
            "value": round(cur, 2), "ma": round(ma_val, 2),
            "chg5_pct": round(chg5, 2),
        }

    def _check_commodities(self):
        warnings = []
        for sym, (sectors, name) in config.COMMODITY_WATCH.items():
            try:
                df = self.fetcher.get_commodity_history(sym)
            except Exception:  # noqa: BLE001
                continue
            if df is None or len(df) < config.COMMODITY_LOOKBACK + 1:
                continue
            close = df["close"]
            cur = safe_float(close.iloc[-1])
            past = safe_float(close.iloc[-(config.COMMODITY_LOOKBACK + 1)])
            if past <= 0:
                continue
            drop = (cur / past - 1) * 100
            if drop <= config.COMMODITY_DROP_WARN_PCT:
                warnings.append({
                    "symbol": sym, "name": name,
                    "sectors": [s.strip() for s in sectors.replace("/", ",").split(",")],
                    "drop_pct": round(drop, 2),
                })
        return warnings
