# -*- coding: utf-8 -*-
"""通用工具函数"""
import time
import functools
from datetime import datetime


def log(msg: str, level: str = "INFO") -> None:
    """带时间戳的日志输出"""
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}][{level}] {msg}", flush=True)


def retry(times: int = 3, sleep: float = 0.5):
    """网络请求失败自动重试装饰器"""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_err = None
            for i in range(times):
                try:
                    return func(*args, **kwargs)
                except Exception as e:  # noqa: BLE001 - 网络接口异常多样，统一重试
                    last_err = e
                    if i < times - 1:
                        time.sleep(sleep * (i + 1))
            raise last_err
        return wrapper
    return decorator


def safe_float(x, default=0.0) -> float:
    """安全转成 float，处理 '-'、None、NaN 等异常值"""
    try:
        if x is None:
            return default
        v = float(x)
        # 过滤 NaN / inf
        if v != v or v in (float("inf"), float("-inf")):
            return default
        return v
    except (ValueError, TypeError):
        return default


def format_cap(cap_yuan: float) -> str:
    """把市值（元）格式化为「XX亿」字符串"""
    yi = safe_float(cap_yuan) / 1e8
    return f"{yi:.1f}亿"


def fmt_date(d) -> str:
    """日期格式化为 YYYYMMDD"""
    if hasattr(d, "strftime"):
        return d.strftime("%Y%m%d")
    return str(d).replace("-", "").replace("/", "")[:8]


def today_str() -> str:
    """今日日期 YYYYMMDD"""
    return datetime.now().strftime("%Y%m%d")
