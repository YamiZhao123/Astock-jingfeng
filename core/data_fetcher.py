# -*- coding: utf-8 -*-
"""数据获取层：封装 akshare 公开接口，统一异常重试与缓存"""
from datetime import datetime, timedelta

import akshare as ak

import config
from utils.helpers import retry, log, today_str, safe_float


class DataFetcher:
    """A股数据获取器：实时行情 / 历史K线 / 板块 / 资金流 / 指数 / 商品"""

    def __init__(self):
        self._spot_cache = None
        self._sector_cache = None
        self._cons_cache = {}

    # ---------- 全市场实时行情 ----------
    @retry(times=config.REQUEST_RETRIES)
    def get_spot(self, force: bool = False):
        """一次性拉取沪深京全市场实时行情（含涨跌幅、市值、PE、成交额）"""
        if self._spot_cache is None or force:
            log("拉取全市场实时行情...")
            df = ak.stock_zh_a_spot_em()
            if df is None or df.empty:
                raise RuntimeError("实时行情接口返回空数据")
            df = df.rename(columns={
                "代码": "code", "名称": "name", "最新价": "price",
                "涨跌幅": "change_pct", "成交额": "amount",
                "市盈率-动态": "pe", "市净率": "pb",
                "总市值": "market_cap", "流通市值": "float_cap",
                "换手率": "turnover", "量比": "volume_ratio",
            })
            df["code"] = df["code"].astype(str).str.zfill(6)
            self._spot_cache = df
            log(f"行情获取完成，共 {len(df)} 只股票")
        return self._spot_cache

    # ---------- 历史K线 ----------
    @retry(times=config.REQUEST_RETRIES)
    def get_history(self, code, days: int = None):
        """获取个股前复权日K线，用于均线与缺口计算"""
        days = days or config.HISTORY_DAYS
        end = today_str()
        start = (datetime.now() - timedelta(days=int(days * 1.6) + 40)).strftime("%Y%m%d")
        df = ak.stock_zh_a_hist(
            symbol=str(code), period="daily",
            start_date=start, end_date=end, adjust="qfq",
        )
        if df is None or df.empty:
            return None
        return df.rename(columns={
            "日期": "date", "开盘": "open", "收盘": "close",
            "最高": "high", "最低": "low", "成交量": "volume",
            "涨跌幅": "change_pct", "换手率": "turnover",
        })

    # ---------- 行业板块 ----------
    @retry(times=config.REQUEST_RETRIES)
    def get_sectors(self, force: bool = False):
        """获取行业板块实时涨跌幅排行"""
        if self._sector_cache is None or force:
            df = ak.stock_board_industry_name_em()
            if df is None or df.empty:
                raise RuntimeError("行业板块接口返回空数据")
            self._sector_cache = df.rename(columns={
                "板块名称": "sector", "涨跌幅": "change_pct",
            })
        return self._sector_cache

    @retry(times=2)
    def get_sector_stocks(self, sector: str):
        """获取某行业板块成分股代码集合（带缓存）"""
        if sector in self._cons_cache:
            return self._cons_cache[sector]
        df = ak.stock_board_industry_cons_em(symbol=sector)
        codes = set(df["代码"].astype(str).str.zfill(6)) if df is not None and not df.empty else set()
        self._cons_cache[sector] = codes
        return codes

    # ---------- 个股资金流 ----------
    @retry(times=2)
    def get_fund_flow(self, code):
        """获取个股资金流，取最新一日主力净流入"""
        market = "sh" if str(code).startswith("6") else "sz"
        df = ak.stock_individual_fund_flow(stock=str(code), market=market)
        return df if df is not None and not df.empty else None

    # ---------- 指数行情 ----------
    @retry(times=config.REQUEST_RETRIES)
    def get_index_history(self, symbol: str = None):
        """获取指数日线（东方财富源，失败降级新浪源）"""
        symbol = symbol or config.MACRO_INDEX
        try:
            df = ak.stock_zh_index_daily_em(symbol=symbol)
        except Exception:  # noqa: BLE001 - 接口降级
            df = None
        if df is None or df.empty:
            df = ak.stock_zh_index_daily(symbol=symbol)
        if df is None or df.empty:
            return None
        return df.rename(columns={"date": "date", "close": "close", "volume": "volume"})

    # ---------- 商品期货 ----------
    @retry(times=2)
    def get_commodity_history(self, symbol: str):
        """获取商品期货连续合约日线，用于强周期板块宏观预警"""
        df = ak.futures_zh_daily_sina(symbol=symbol)
        return df if df is None or df.empty else df

    @retry(times=config.REQUEST_RETRIES)
    def get_all_fund_flow(self):
        """一次性获取全市场个股资金流，返回 {code: 主力净流入(元)} 映射"""
        df = ak.stock_fund_flow_individual(symbol="即时")
        if df is None or df.empty:
            return {}
        col_code = next((c for c in df.columns if c in ("股票代码", "代码", "code")), None)
        # 兼容不同 akshare 版本：新版「即时」榜单字段为「净额」，旧版为「主力净流入-净额」
        col_main = next((c for c in df.columns if c in ("主力净流入-净额", "主力净流入净额", "净额")), None)
        if not col_code or not col_main:
            return {}
        return {
            str(r[col_code]).zfill(6): safe_float(r[col_main])
            for _, r in df.iterrows()
        }
