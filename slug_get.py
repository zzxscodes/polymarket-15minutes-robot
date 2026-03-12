# pm_hardcoded_slug.py
# 硬编码版：直接生成 Polymarket Hourly Up/Down slug
# 当前时间参考：2026-02-02 ET 约 03:30 AM → 3am-et
# 如果时间跨小时，脚本会自动用当前 ET 小时生成

from datetime import datetime
import zoneinfo  # Python 3.9+ 内置；如果 <3.9 需要 pip install backports.zoneinfo

# 时区定义（ET = America/New_York）
try:
    ET_TZ = zoneinfo.ZoneInfo("America/New_York")
except AttributeError:
    # 如果 Python 版本低，可手动处理或安装 backports.zoneinfo
    print("警告：zoneinfo 未找到，使用 UTC 作为 fallback（可能不准）")
    ET_TZ = None

# 币种 → 前缀 硬编码映射（根据 Polymarket 实际规则）
PREFIX_MAP = {
    "btc": "bitcoin-up-or-down",
    "bitcoin": "bitcoin-up-or-down",
    "eth": "ethereum-up-or-down",
    "ethereum": "ethereum-up-or-down",
    "sol": "solana-up-or-down",
    "solana": "solana-up-or-down",
    "xrp":     "xrp-up-or-down",
    # "doge":    "dogecoin-up-or-down",
}

def get_current_et_hour():
    """获取当前 ET 时间的整点小时信息"""
    now = datetime.now(ET_TZ) if ET_TZ else datetime.utcnow()
    # 向下取整到整点
    hour_et = now.replace(minute=0, second=0, microsecond=0)

    month_str = hour_et.strftime("%B").lower()  # january, february, ...
    day = hour_et.day
    hour_12 = hour_et.strftime("%I").lstrip("0") or "12"
    ampm = hour_et.strftime("%p").lower()  # am / pm

    return month_str, day, hour_12, ampm


def generate_1h_slug(coin: str) -> str:
    """为单个币生成当前小时的 slug"""
    coin_lower = coin.lower()
    if coin_lower not in PREFIX_MAP:
        return f"错误：不支持的币种 '{coin}'（已硬编码支持 btc/eth/sol）"

    prefix = PREFIX_MAP[coin_lower]
    month, day, hour12, ampm = get_current_et_hour()

    return f"{prefix}-{month}-{day}-{hour12}{ampm}-et"


def get_current_et_15min():
    """获取当前 ET 时间的 15 分钟时间戳信息
    返回值用于构建 15min slug，格式为 unix timestamp
    """
    now = datetime.now(ET_TZ) if ET_TZ else datetime.utcnow()
    # 向下取整到最近的 15 分钟
    minutes = (now.minute // 15) * 15
    current_15min = now.replace(minute=minutes, second=0, microsecond=0)
    # 返回 unix timestamp 和实际时间
    timestamp = int(current_15min.timestamp())
    return timestamp, current_15min


def generate_15min_slug(coin: str) -> str:
    """为单个币生成当前 15 分钟的 slug
    格式: {prefix}-15m-{unix_timestamp}
    """
    coin_lower = coin.lower()
    if coin_lower not in PREFIX_MAP:
        return f"错误：不支持的币种 '{coin}'（已硬编码支持 btc/eth/sol）"

    prefix = PREFIX_MAP[coin_lower]
    timestamp, _ = get_current_et_15min()

    return f"{prefix}-15m-{timestamp}"


if __name__ == "__main__":
    coins = ['btc','eth']
    print("=== 1H Slugs ===")
    for coin in coins:
        print(generate_1h_slug(coin))
    print("\n=== 15min Slugs ===")
    for coin in coins:
        print(generate_15min_slug(coin))

