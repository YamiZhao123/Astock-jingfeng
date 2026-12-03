# -*- coding: utf-8 -*-
"""资金面与板块筛选：主力资金净流入 + 所属行业涨幅居前"""
import config
from utils.helpers import safe_float, log


class CapitalFlowFilter:
    """
    来自「股神大会」的资金思路：
      当日资金流入大、涨幅居前列的板块中，按技术面思路选个股。
    实现上先计算热门板块成分股集合，避免逐只股票反查行业（提速）。
    """

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.top_sectors = []
        self.hot_codes = set()
        self.flow_map = {}

    def prepare(self):
        """一次性拉取全市场资金流，并计算热门板块及其成分股（避免逐只请求）"""
        if config.CAPITAL_FLOW_ENABLED:
            self.flow_map = self.fetcher.get_all_fund_flow()
            log(f"全市场资金流数据获取完成，覆盖 {len(self.flow_map)} 只股票")
        if not config.SECTOR_FILTER_ENABLED:
            return
        sectors = self.fetcher.get_sectors()
        n = max(1, int(len(sectors) * config.TOP_SECTOR_RATIO))
        self.top_sectors = sectors.nlargest(n, "change_pct")["sector"].tolist()
        log(f"热门行业板块(前{n}): {', '.join(self.top_sectors[:6])} ...")
        for sector in self.top_sectors:
            self.hot_codes |= self.fetcher.get_sector_stocks(sector)
        log(f"热门板块共覆盖 {len(self.hot_codes)} 只股票")

    def check(self, code: str, row):
        """校验个股涨幅、主力净流入、是否属于热门板块"""
        chg = safe_float(row.get("change_pct"))
        if chg < config.MIN_STOCK_CHG:
            return False, "个股未上涨"

        main_inflow = 0.0
        if config.CAPITAL_FLOW_ENABLED:
            if not self.flow_map:
                return False, "无资金流数据"
            main_inflow = self.flow_map.get(str(code))
            if main_inflow is None:
                return False, "个股资金流数据缺失"
            if main_inflow < config.MIN_MAIN_INFLOW:
                return False, "主力资金净流出"

        if config.SECTOR_FILTER_ENABLED and str(code) not in self.hot_codes:
            return False, "所属行业板块非热门"

        return True, {
            "change_pct": round(chg, 2),
            "main_inflow_yi": round(safe_float(main_inflow) / 1e8, 3),
        }
