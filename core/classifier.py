"""订单归类：把 Receipt 按「发票号 + 金额」归到 Order。

策略：
1. 发票号相同的票据（发票 + 对应行程单）→ 同一订单
2. 剩余票据（截图/扫描件）→ 按金额相等（容差内）匹配到已有订单
3. 匹配不上 → 独立成订单
最后按日期排序、重新编号。
"""
import re

from .models import Order, Receipt

AMOUNT_TOL = 0.05  # 金额匹配容差（元）：5分钱，覆盖OCR小误差但不把117.87并进118


def _date_key(s: str) -> int:
    """日期字符串 → yyyymmdd 整数，用于排序。无法解析返回大数排末尾。"""
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s or "")
    if not m:
        return 99999999
    return int(f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}")


def classify(receipts: list, amount_tol: float = AMOUNT_TOL) -> list:
    orders = []
    used = set()

    # ① 按发票号分组（发票+行程单配对）
    inv_groups = {}
    for r in receipts:
        if r.invoice_no:
            inv_groups.setdefault(r.invoice_no, []).append(r)

    for inv_no, rs in inv_groups.items():
        o = Order()
        for r in rs:
            o.add(r)
            used.add(r.id)
        orders.append(o)

    # ② 剩余按金额匹配
    for r in receipts:
        if r.id in used:
            continue
        target = None
        if r.amount is not None:
            # 先找金额完全相等（容差内）的订单
            for o in orders:
                if o.amount is not None and abs(o.amount - r.amount) <= amount_tol:
                    target = o
                    break
        if target:
            target.add(r)
            used.add(r.id)
        else:
            o = Order(title=r.title or r.kind)
            o.add(r)
            used.add(r.id)
            orders.append(o)

    # ③ 按日期排序，重新编号
    orders.sort(key=lambda o: (_date_key(o.date), -o.amount))
    for i, o in enumerate(orders, 1):
        o.id = f"订单{i}"
    return orders
