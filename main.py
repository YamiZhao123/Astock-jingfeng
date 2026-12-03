# -*- coding: utf-8 -*-
"""
A股「敬峰」选股系统 - 主入口
====================================
用法:
    python main.py                    # 默认参数选股
    python main.py --top 20           # 指定输出数量
    python main.py --ma-mode any      # 均线任一上穿即可（放宽）
    python main.py --no-gap           # 关闭跳空缺口过滤
    python main.py --no-macro         # 关闭宏观风控（用于对比）
    python main.py --max-cap 500      # 市值上限改为 500 亿

业绩追踪（胜率/回撤）:
    python track.py update            # 回填选股后的收益
    python track.py report            # 查看胜率与回撤报告
    python track.py report --hold 3   # 按 T+3 统计
    python track.py demo              # 生成模拟数据演示报告
"""
import argparse
import sys

import pandas as pd

import config
from core import (
    DataFetcher, FundamentalFilter, TechnicalFilter,
    CapitalFlowFilter, MacroGuard, StockScreener, PerformanceTracker,
)
from core.performance import make_params_tag
from utils.helpers import log, today_str


def build_parser():
    p = argparse.ArgumentParser(description="A股敬峰选股系统（技术面+资金面+宏观风控）")
    p.add_argument("--top", type=int, default=config.TOP_N, help="最终输出股票数量")
    p.add_argument("--no-macro", action="store_true", help="关闭宏观风控")
    p.add_argument("--ma-mode", choices=["all", "any"], default=config.MA_MODE,
                   help="均线判定：all=站上全部长均线，any=站上任一")
    p.add_argument("--no-gap", action="store_true", help="关闭跳空缺口过滤")
    p.add_argument("--max-cap", type=float, default=config.MAX_MARKET_CAP,
                   help="市值上限（亿元）")
    p.add_argument("--output", type=str, default=None, help="结果输出路径")
    return p


def main():
    args = build_parser().parse_args()

    # 命令行参数覆盖配置
    config.TOP_N = args.top
    config.MA_MODE = args.ma_mode
    config.MAX_MARKET_CAP = args.max_cap
    if args.no_macro:
        config.MACRO_ENABLED = False
    if args.no_gap:
        config.GAP_ENABLED = False

    print("=" * 66)
    print("  A股「敬峰」选股系统  (技术面 + 资金面 + 宏观风控)")
    print("=" * 66)

    fetcher = DataFetcher()
    screener = StockScreener(
        fetcher=fetcher,
        fundamental=FundamentalFilter(),
        technical=TechnicalFilter(fetcher),
        capital=CapitalFlowFilter(fetcher),
        macro=MacroGuard(fetcher),
    )

    try:
        df = screener.run(top_n=args.top)
    except Exception as e:  # noqa: BLE001 - 网络/接口异常统一给出友好提示
        log(f"选股过程出错：{type(e).__name__}: {e}", "ERROR")
        log("常见原因：网络无法访问东方财富/新浪财经接口，请检查网络后重试。", "ERROR")
        return 1
    if df is None or df.empty:
        log("未筛选出符合条件的股票，请放宽条件后重试（如 --ma-mode any --no-gap）", "WARN")
        return 0

    # 控制台输出
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 220)
    pd.set_option("display.max_colwidth", 36)
    print("\n" + "=" * 66)
    print(f"  选股结果（共 {len(df)} 只）")
    print("=" * 66)
    print(df.to_string(index=False))

    # 宏观报告
    if config.MACRO_ENABLED and screener.macro_report:
        r = screener.macro_report
        print(f"\n[宏观风控] 风险等级: {r['level']}")
        print(f"[宏观风控] 操作建议: {r['advice']}")
        if r["signals"]:
            print(f"[宏观风控] 风险信号: {'; '.join(r['signals'])}")
        else:
            print("[宏观风控] 风险信号: 无")

    path = screener.save(df, args.output)
    print(f"\n结果文件: {path}")

    # 自动记录到业绩台账（供后续统计胜率/回撤）
    if getattr(config, "AUTO_RECORD", True):
        try:
            tracker = PerformanceTracker()
            n = tracker.record(df, params=make_params_tag(), select_date=today_str())
            if n:
                print(f"已记录 {n} 条到业绩台账；后续运行 python track.py update 回填收益，")
                print("再用 python track.py report 查看胜率与回撤。")
        except Exception as e:  # noqa: BLE001 - 记账失败不影响选股主流程
            log(f"业绩台账记录失败（不影响选股）: {e}", "WARN")

    print("⚠️ 免责声明: 结果由公开数据量化筛选生成，仅供参考，不构成投资建议。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
