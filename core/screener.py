# -*- coding: utf-8 -*-
"""选股总调度：串联 基本面 -> 资金面 -> 技术面 -> 宏观风控 -> 结果输出"""
import os

import pandas as pd
from tqdm import tqdm

import config
from utils.helpers import log, safe_float, format_cap


class StockScreener:
    """把各筛选模块串联成完整选股流程"""

    def __init__(self, fetcher, fundamental, technical, capital, macro):
        self.fetcher = fetcher
        self.fundamental = fundamental
        self.technical = technical
        self.capital = capital
        self.macro = macro
        self.macro_report = {}

    def run(self, top_n: int = None) -> pd.DataFrame:
        top_n = top_n or config.TOP_N

        # 1) 宏观评估（先做，供后续风控使用）
        if config.MACRO_ENABLED:
            self.macro_report = self.macro.assess()

        # 2) 全市场行情 + 基本面过滤
        spot = self.fetcher.get_spot()
        pool = self.fundamental.apply(spot)
        if pool.empty:
            log("基本面过滤后无股票，终止", "WARN")
            return pd.DataFrame()

        # 3) 资金面 / 板块准备
        self.capital.prepare()

        # 4) 资金面 + 板块快速过滤
        candidates = []
        for _, row in pool.iterrows():
            code = str(row["code"])
            ok, info = self.capital.check(code, row)
            if ok:
                item = row.to_dict()
                item.update(info)
                candidates.append(item)
        log(f"资金面/板块过滤后候选 {len(candidates)} 只")
        if not candidates:
            return pd.DataFrame()

        # 5) 控制技术面检查数量：按资金流+涨幅预排序，取前 N 倍
        cand_df = pd.DataFrame(candidates)
        max_inflow = max(1.0, cand_df["main_inflow_yi"].abs().max())
        max_chg = max(1.0, cand_df["change_pct"].abs().max())
        cand_df["pre_score"] = (
            0.6 * cand_df["main_inflow_yi"] / max_inflow
            + 0.4 * cand_df["change_pct"] / max_chg
        )
        check_n = min(len(cand_df), top_n * 6)
        cand_df = cand_df.nlargest(check_n, "pre_score")
        log(f"进入技术面检查 {len(cand_df)} 只")

        # 6) 技术面逐只检查（均线 + 跳空缺口）
        passed = []
        for _, row in tqdm(cand_df.iterrows(), total=len(cand_df), desc="技术面筛选"):
            ok, tech = self.technical.check(str(row["code"]))
            if ok:
                item = row.to_dict()
                item.update(tech)
                passed.append(item)
        log(f"技术面通过 {len(passed)} 只")
        if not passed:
            return pd.DataFrame()

        # 7) 宏观标注 + 综合评分
        scored = []
        for _, row in pd.DataFrame(passed).iterrows():
            m = (self.macro.check_stock(str(row["code"])) if config.MACRO_ENABLED
                 else {"macro_risk": "未启用", "industry": "", "reason": ""})
            ma_count = sum(row.get("ma", {}).values()) if isinstance(row.get("ma"), dict) else 0
            gap = row.get("gap", {})
            gap_pct = safe_float(gap.get("gap_pct", 0)) if isinstance(gap, dict) else 0.0

            score = (row.get("pre_score", 0) * 40
                     + ma_count * 5
                     + gap_pct * 0.5)
            if m["macro_risk"] == "高":
                score -= 12
            elif m["macro_risk"] == "中":
                score -= 5

            item = row.to_dict()
            item.update({
                "macro_risk": m["macro_risk"],
                "industry": m.get("industry", ""),
                "macro_reason": m.get("reason", ""),
                "score": round(score, 2),
            })
            scored.append(item)

        final = pd.DataFrame(scored).sort_values("score", ascending=False).reset_index(drop=True)

        # 8) 宏观高风险时缩减推荐数量
        if config.MACRO_ENABLED and self.macro_report.get("level") == "高":
            limit = max(1, int(top_n * config.MACRO_BEAR_REDUCE_RATIO))
            final = final.head(limit)
            log(f"宏观高风险，推荐数量缩减至 {limit} 只")
        else:
            final = final.head(top_n)

        return self._format_output(final)

    def _format_output(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.rename(columns={
            "code": "代码", "name": "名称", "price": "最新价",
            "change_pct": "涨跌幅(%)", "market_cap": "总市值(元)",
            "pe": "市盈率", "turnover": "换手率(%)",
            "main_inflow_yi": "主力净流入(亿)",
            "ma5": "MA5", "score": "综合评分",
            "macro_risk": "宏观风险", "industry": "所属行业",
            "macro_reason": "宏观提示",
        })
        cols = ["代码", "名称", "最新价", "涨跌幅(%)", "主力净流入(亿)",
                "总市值(元)", "所属行业", "宏观风险", "综合评分",
                "MA5", "市盈率", "换手率(%)", "宏观提示"]
        cols = [c for c in cols if c in df.columns]
        df = df[cols]
        if "总市值(元)" in df.columns:
            df["总市值"] = df["总市值(元)"].apply(format_cap)
            df = df.drop(columns=["总市值(元)"])
            cols = [c for c in cols if c != "总市值(元)"] + ["总市值"]
            df = df[cols]
        df.insert(0, "序号", range(1, len(df) + 1))
        return df

    def save(self, df: pd.DataFrame, path: str = None) -> str:
        path = path or os.path.join(config.OUTPUT_DIR, config.OUTPUT_FILENAME)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        df.to_csv(path, index=False, encoding="utf-8-sig")
        log(f"选股结果已保存: {path}")
        return path
