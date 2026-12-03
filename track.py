# -*- coding: utf-8 -*-
"""
业绩追踪命令行入口
==================
用法:
    python track.py report              # 查看胜率与回撤报告（默认 T+5）
    python track.py report --hold 3     # 按 T+3 统计
    python track.py update              # 回填待评价选股的后续收益
    python track.py demo                # 生成模拟台账并演示报告（验证用）
    python track.py show                # 查看原始台账
    python track.py clear               # 清空台账（需 --yes 确认）
"""
import argparse
import os
import sys

import pandas as pd

import config
from core import DataFetcher, PerformanceTracker
from core.performance import LEDGER_COLUMNS, make_params_tag
from utils.helpers import log, today_str


def build_parser():
    p = argparse.ArgumentParser(description="A股敬峰选股系统 - 业绩追踪（胜率/回撤）")
    sub = p.add_subparsers(dest="cmd")

    pr = sub.add_parser("report", help="生成胜率与回撤报告")
    pr.add_argument("--hold", type=int, default=5, choices=[1, 3, 5], help="统计主持有周期")
    pr.add_argument("--no-group", action="store_true", help="不按参数组合分组")

    sub.add_parser("update", help="回填待评价选股的后续收益")
    sub.add_parser("show", help="查看原始台账")

    pdemo = sub.add_parser("demo", help="生成模拟台账并演示报告")
    pdemo.add_argument("--days", type=int, default=20, help="模拟多少个选股日")

    pc = sub.add_parser("clear", help="清空台账")
    pc.add_argument("--yes", action="store_true", help="确认清空")

    return p


def print_report(result, hold):
    """格式化打印业绩报告"""
    if result.get("empty"):
        log("台账中还没有已评价(状态=done)的记录。", "WARN")
        log("请先运行选股(main.py)积累记录，再运行 python track.py update 回填收益。")
        return
    o = result["overall"]
    print("\n" + "=" * 66)
    print(f"  业绩报告  (主持有周期 T+{hold})")
    print("=" * 66)
    print(f"  已评价选股 : {o['evaluated']} 条 / {o['select_days']} 个选股日")
    drop = "∞" if o["profit_factor"] == float("inf") else f"{o['profit_factor']:.2f}"
    print(f"  胜率       : {o['win_rate']*100:.1f}%   "
          f"(收益>0 的选股占比)")
    print(f"  平均收益   : {o['avg_return']:+.2f}%   "
          f"中位数 {o['median_return']:+.2f}%")
    print(f"  平均盈亏   : 盈利 {o['avg_win']:+.2f}% / 亏损 {o['avg_loss']:+.2f}%   "
          f"盈亏比 {drop}")
    print(f"  个股平均浮亏: {o['stock_avg_mdd']:.2f}%")
    print(f"  策略最大回撤: {o['strategy_max_dd']:.2f}%   "
          f"(净值曲线峰值->谷值)")
    print(f"  期末净值   : {o['equity_final']:.4f}   "
          f"(期初 1.0)")

    print("\n  --- 各持有周期对比 ---")
    print(f"  {'周期':<8}{'胜率':>10}{'平均收益':>12}{'样本':>8}")
    for n, v in o["by_horizon"].items():
        print(f"  T+{n:<6}{v['win_rate']*100:>9.1f}%{v['avg_return']:>11.2f}%{v['samples']:>8}")

    g = result.get("grouped")
    if g is not None and not g.empty:
        print("\n  --- 按参数组合对比（用于针对性调整）---")
        print(g.to_string(index=False))

    print("\n  ⚠️ 基于历史数据的统计，不代表未来表现，不构成投资建议。")


def main():
    args = build_parser().parse_args()
    cmd = args.cmd
    if not cmd:
        build_parser().print_help()
        return 0

    tracker = PerformanceTracker()

    if cmd == "report":
        result = tracker.report(hold=args.hold, group_by_params=not args.no_group)
        print_report(result, args.hold)
        # 保存报告 CSV
        if not result.get("empty") and result.get("grouped") is not None:
            path = os.path.join(config.OUTPUT_DIR, "performance_report.csv")
            os.makedirs(config.OUTPUT_DIR, exist_ok=True)
            result["grouped"].to_csv(path, index=False, encoding="utf-8-sig")
            print(f"\n  分组报告已保存: {path}")

    elif cmd == "update":
        tracker.update(DataFetcher(), hold_days=tuple(config.PERF_HOLD_DAYS))

    elif cmd == "show":
        df = tracker.load()
        if df.empty:
            log("台账为空")
        else:
            pd.set_option("display.max_columns", None)
            pd.set_option("display.width", 240)
            print(df.to_string(index=False))

    elif cmd == "clear":
        if not args.yes:
            log("清空台账需加 --yes 确认：python track.py clear --yes", "WARN")
            return 1
        tracker.save(pd.DataFrame(columns=LEDGER_COLUMNS))
        log("台账已清空")

    elif cmd == "demo":
        from core.performance import demo_ledger
        df = demo_ledger(days=args.days)
        path = os.path.join(config.OUTPUT_DIR, "demo_ledger.csv")
        os.makedirs(config.OUTPUT_DIR, exist_ok=True)
        df.to_csv(path, index=False, encoding="utf-8-sig")
        log(f"已生成模拟台账: {path} ({len(df)} 条)")
        demo_tracker = PerformanceTracker(ledger_path=path)
        result = demo_tracker.report(hold=5)
        print_report(result, 5)

    return 0


if __name__ == "__main__":
    sys.exit(main())
