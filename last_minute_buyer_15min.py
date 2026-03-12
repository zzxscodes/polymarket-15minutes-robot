import logging
import threading
import time
import json
import math
import requests
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, List

from py_clob_client.client import ClobClient
from py_clob_client.order_builder.builder import OrderArgs

# 导入 slug 生成函数
from slug_get import generate_15min_slug

# ===== 配置部分 =====
PRIVATE_KEY = "0xc9c8269fb14299cd8f94834cf79a1014c9a4089a61ae59c2b98009e44b94526d"  # 替换为你的私钥
FUNDER = "0xCEBBF2929C0AD55Aa5f134D3c95BFcd205d41fBb"  # 替换为你的钱包地址

HOST = "https://clob.polymarket.com"
POLYGON = 137  # Polygon chain ID

N_MINUTES_BEFORE_END = 3  # 最后 3 分钟触发下单
MAX_POSITION_RATIO = 0.20  # 单次下单不超过总余额的 20% (1/5)

# 安全开关：启用 DRY_RUN 会模拟下单而不发送真实交易（部署前请关闭）
DRY_RUN = True

# 如果有 Polymarket 测试网/沙盒的 host，可以在这里替换
# TESTNET_HOST = "https://testnet-clob.polymarket.com"

# 生成 15min slug
coins = ["btc", "eth", "sol", "xrp"]
MARKET_SLUGS = []
for coin in coins:
    MARKET_SLUGS.append(generate_15min_slug(coin))

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger(__name__)


@dataclass
class ContractState:
    slug: str
    token_yes: str
    token_no: str
    end_time: datetime
    triggered: bool = False


class LastMinuteBuyer15min:
    def __init__(self):
        self.client: Optional[ClobClient] = None
        self.contracts: List[ContractState] = []
        # 始终初始化真实客户端以获取真实市场数据；DRY_RUN 仅影响是否发送订单
        self._setup_client()
        self._fetch_all_contracts()

        # 启动监控线程
        self.monitor = threading.Thread(target=self.monitor_loop, daemon=True)
        self.monitor.start()

    def _setup_client(self):
        """先用私钥创建一个临时 client 来 derive creds"""
        temp_client = ClobClient(
            host=HOST,
            key=PRIVATE_KEY,
            chain_id=POLYGON,
            funder=FUNDER,
            signature_type=1,
        )

        try:
            # 动态生成/derive API creds（最关键一步，解决 401）
            creds = temp_client.create_or_derive_api_creds()
            logger.info("成功动态 derive API credentials")
            logger.info(f"  api_key       : {creds.api_key}")
            logger.info(f"  api_secret    : {creds.api_secret[:8]}... (隐藏)")
            logger.info(f"  api_passphrase: {creds.api_passphrase[:8]}... (隐藏)")

            # 用新 creds 创建正式 client
            self.client = ClobClient(
                host=HOST,
                key=PRIVATE_KEY,
                chain_id=POLYGON,
                creds=creds,
                funder=FUNDER,
                signature_type=2,
            )
            logger.info("ClobClient 初始化成功（使用动态 creds）")

        except Exception as e:
            logger.error(f"derive API creds 失败: {str(e)}")
            logger.error(
                "常见原因：1. PRIVATE_KEY 无效/无 gas 2. 钱包未在 Polymarket 授权 3. 网络问题"
            )
            raise

    def _fetch_all_contracts(self):
        """获取所有 15min 合约的信息"""
        for slug in MARKET_SLUGS:
            try:
                url = f"https://gamma-api.polymarket.com/markets?slug={slug}"
                r = requests.get(url, timeout=10)
                r.raise_for_status()
                j = r.json()
                if not isinstance(j, list) or len(j) == 0:
                    # 尝试一些常见的替代 slug 格式（兼容 up-or-down vs updown，完整名称 vs 简写）
                    alternates = []
                    alternates.append(slug.replace("-up-or-down-", "-updown-"))
                    alternates.append(slug.replace("solana", "sol").replace("-up-or-down-", "-updown-"))
                    alternates.append(slug.replace("bitcoin", "btc").replace("-up-or-down-", "-updown-"))
                    alternates.append(slug.replace("ethereum", "eth").replace("-up-or-down-", "-updown-"))
                    found = False
                    for alt in alternates:
                        try:
                            r2 = requests.get(f"https://gamma-api.polymarket.com/markets?slug={alt}", timeout=6)
                            r2.raise_for_status()
                            j2 = r2.json()
                            if isinstance(j2, list) and len(j2) > 0:
                                data = j2[0]
                                found = True
                                logger.info(f"使用替代 slug 成功: {alt}")
                                break
                        except Exception:
                            continue
                    if not found:
                        raise ValueError("market not found or empty response")
                else:
                    data = j[0]

                clob_ids = data.get("clobTokenIds", [])
                if isinstance(clob_ids, str):
                    clob_ids = json.loads(clob_ids)

                end_dt = datetime.fromisoformat(data["endDate"].replace("Z", "+00:00"))

                self.contracts.append(
                    ContractState(
                        slug=slug,
                        token_yes=clob_ids[0],
                        token_no=clob_ids[1],
                        end_time=end_dt,
                    )
                )
                logger.info(f"已加载合约: {slug} | 结束时间: {end_dt}")
            except Exception as e:
                logger.error(f"加载 {slug} 失败: {e}")

    def get_balance(self) -> float:
        """获取账户余额（USDC）"""
        try:
            # 使用 py-clob-client 的 get_balance_allowance 接口
            from py_clob_client import clob_types
            params = clob_types.BalanceAllowanceParams()
            params.asset_type = clob_types.AssetType.COLLATERAL
            resp = self.client.get_balance_allowance(params)
            # resp 可能是 requests.Response 或已经解析的 dict
            data = None
            try:
                data = resp.json()
            except Exception:
                data = resp

            if isinstance(data, dict):
                # 常见字段名尝试
                for key in ("collateral", "collateralBalance", "balance", "availableCollateral"):
                    if key in data:
                        return float(data.get(key) or 0)
            # 无法解析，返回 0
            return 0.0
        except Exception as e:
            logger.error(f"获取余额失败: {e}")
            return 0.0

    def get_yes_price(self, token_id: str) -> float:
        """获取 YES token 的当前最优价格（ask price - 最低卖价）"""
        try:
            ob = self.client.get_order_book(token_id)
            if ob.asks:
                return float(ob.asks[0].price)
        except Exception as e:
            logger.debug(f"获取 YES 订单簿失败: {e}")
        # 默认返回 0.5（中性价格）
        return 0.5

    def get_no_price(self, token_id: str) -> float:
        """获取 NO token 的当前最优价格（bid price - 最高买价）"""
        try:
            ob = self.client.get_order_book(token_id)
            if ob.bids:
                return float(ob.bids[0].price)
        except Exception as e:
            logger.debug(f"获取 NO 订单簿失败: {e}")
        # 默认返回 0.5（中性价格）
        return 0.5

    def place_market_order(
        self, token_id: str, side: str, amount_usd: float, price: float
    ):
        """执行市价单
        
        Args:
            token_id: YES 或 NO token 的 ID
            side: "BUY" 或 "SELL"
            amount_usd: 下单金额(USD)
            price: 当前价格（用于计算 size)
        """
        try:
            # 防护：如果价格 <= 0 避免除以 0
            if price <= 0:
                logger.error("下单失败:price <= 0, 跳过下单")
                return None

            # 根据价格计算 size
            size = amount_usd / price
            # 向下取整到 4 位小数
            size = math.floor(size * 10000) / 10000

            # 模拟下单（安全模式）
            if DRY_RUN:
                logger.info(
                    f"[DRY_RUN] 模拟市价单: {side.upper()} {size:.4f} @ {price:.4f} | token: {token_id} | amount_usd: {amount_usd:.2f}"
                )
                # 返回一个模拟的响应结构，方便后续逻辑测试
                return {"simulated": True, "token_id": token_id, "side": side.upper(), "size": size, "price": price}

            order = OrderArgs(
                token_id=token_id, price=price, size=size, side=side.upper()
            )
            resp = self.client.create_and_post_order(order)
            logger.info(f"✅ 市价单执行: {side} {size:.4f} @ {price:.4f} | 响应: {resp}")
            return resp
        except Exception as e:
            logger.error(f"下单失败: {e}")
            return None

    def monitor_loop(self):
        """监控循环：每 15 秒检查一次是否需要下单"""
        while True:
            try:
                now = datetime.now(timezone.utc)
                balance = self.get_balance()
                max_order_usd = balance * MAX_POSITION_RATIO

                logger.info(f"当前余额: {balance:.2f} USDC | 最大单次: {max_order_usd:.2f} USDC")

                for contract in self.contracts:
                    if contract.triggered:
                        continue

                    remaining = (contract.end_time - now).total_seconds()
                    minutes_left = remaining / 60

                    # 判断是否进入最后 N 分钟
                    if 0 < minutes_left <= N_MINUTES_BEFORE_END:
                        yes_price = self.get_yes_price(contract.token_yes)
                        no_price = self.get_no_price(contract.token_no)
                        
                        logger.info(
                            f"⚠️ 进入最后 {N_MINUTES_BEFORE_END} 分钟 → {contract.slug}"
                        )
                        logger.info(f"   YES price: {yes_price:.4f} | NO price: {no_price:.4f}")

                        # 判断赢面：YES > 0.5 看好上涨，否则看好下跌
                        if yes_price > 0.5:
                            # YES 赢面更大，买 YES
                            logger.info(f"   → 赢面分析：YES {yes_price:.4f} > 0.5，买入 YES")
                            self.place_market_order(
                                contract.token_yes, "BUY", max_order_usd, yes_price
                            )
                        else:
                            # NO 赢面更大，买 NO
                            logger.info(f"   → 赢面分析：NO {no_price:.4f} > 0.5，买入 NO")
                            self.place_market_order(
                                contract.token_no, "BUY", max_order_usd, no_price
                            )

                        contract.triggered = True

                time.sleep(15)

            except Exception as e:
                logger.error(f"监控循环错误: {e}")
                time.sleep(15)

    def run(self):
        """启动机器人"""
        logger.info(
            f"15分钟合约 最后 {N_MINUTES_BEFORE_END} 分钟自动下单策略已启动"
        )
        logger.info(f"监控合约数: {len(self.contracts)}")
        logger.info(f"最大单次占比: {MAX_POSITION_RATIO:.0%}")
        logger.info(f"监控的 Slugs: {MARKET_SLUGS}")
        
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            logger.info("🛑 手动停止")


if __name__ == "__main__":
    if not DRY_RUN:
        if not PRIVATE_KEY.startswith("0x"):
            raise ValueError("❌ 请替换 PRIVATE_KEY 为有效私钥（以 0x 开头）")
        if FUNDER == "0x..." or not FUNDER.startswith("0x"):
            raise ValueError("❌ 请替换 FUNDER 为有效钱包地址")

    buyer = LastMinuteBuyer15min()
    buyer.run()
