# -*- coding: utf-8 -*-
"""基本面过滤：ST / 板块 / 市值 / 财务风险"""
import pandas as pd

import config
from utils.helpers import log


class FundamentalFilter:
    """按基本面规则快速缩小股票池（纯向量化，速度快）"""

    def apply(self, spot_df: pd.DataFrame) -> pd.DataFrame:
        df = spot_df.copy()
        log(f"基本面过滤开始，原始 {len(df)} 只")

        # 1. 排除科创板 / 北交所 / B股
        df = df[~df["code"].str.startswith(tuple(config.EXCLUDE_CODE_PREFIX))]
        log(f"  排除科创板/北交所/B股后: {len(df)} 只")

        # 2. 排除 ST / *ST / 退市风险（名称关键词）
        mask = pd.Series(False, index=df.index)
        for kw in config.EXCLUDE_NAME_KEYWORDS:
            mask |= df["name"].astype(str).str.contains(kw, case=False, na=False, regex=False)
        df = df[~mask]
        log(f"  排除ST/退市风险后: {len(df)} 只")

        # 3. 市值上限（用户确认：1000亿以上算大盘子，排除）
        cap_limit = config.MAX_MARKET_CAP * 1e8
        df = df[df["market_cap"] <= cap_limit]
        log(f"  排除市值 > {config.MAX_MARKET_CAP:.0f}亿后: {len(df)} 只")

        # 4. 排除亏损股（动态市盈率 <= 0 视为净利润为负）
        if config.EXCLUDE_NEGATIVE_PROFIT and "pe" in df.columns:
            df = df[df["pe"] > 0]
            log(f"  排除亏损股后: {len(df)} 只")

        # 5. 剔除停牌 / 无成交
        if "amount" in df.columns:
            df = df[df["amount"] > 0]

        df = df.reset_index(drop=True)
        log(f"基本面过滤完成，剩余 {len(df)} 只")
        return df
