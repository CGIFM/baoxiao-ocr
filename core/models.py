"""数据模型：票据 Receipt 与 订单 Order。

一张 Receipt = 一页/一张可报销凭证（发票、行程单、支付截图、扫描件页…）。
一个 Order  = 按「金额+发票号」归到一起的一组 Receipt（同一笔交易的全部凭证）。
"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Receipt:
    id: str = ""
    source_file: str = ""          # 源文件名
    source_page: int = 0           # PDF 页码（从 1），单图=0
    kind: str = "未知"             # 发票/行程单/支付截图/扫描件/未知
    amount: Optional[float] = None # 金额（元）
    date: str = ""                 # 日期或时间
    invoice_no: str = ""           # 发票号码
    title: str = ""                # 商家/标题
    description: str = ""          # 行程/商品说明
    raw_text: str = ""             # 原始提取文本
    image_path: str = ""           # 对应图片（渲染页/原图），导出 PDF 用
    method: str = ""               # 提取方式：text/xml/ocr
    note: str = ""                 # 异常/备注

    @property
    def display_amount(self) -> str:
        return f"¥{self.amount:.2f}" if self.amount is not None else "—"

    def header_line(self) -> str:
        """页眉/列表用的一句话摘要。"""
        parts = [self.kind]
        if self.date:
            parts.append(self.date)
        if self.title:
            parts.append(self.title)
        if self.amount is not None:
            parts.append(self.display_amount)
        return " · ".join(parts)


@dataclass
class Order:
    id: str = ""
    title: str = "未分类订单"
    date: str = ""
    amount: float = 0.0
    receipts: list = field(default_factory=list)

    def add(self, r: "Receipt"):
        self.receipts.append(r)
        self.refresh()

    def refresh(self):
        """刷新日期/金额；标题只在为空时设（不覆盖用户手动重命名）。"""
        if not self.receipts:
            return
        dates = [r.date for r in self.receipts if r.date]
        if dates:
            self.date = sorted(dates)[0]
        if not self.title:
            for r in self.receipts:
                if r.title and r.kind in ("发票", "行程单"):
                    self.title = r.title
                    break
            else:
                titled = [r for r in self.receipts if r.title]
                if titled:
                    self.title = titled[0].title
        inv = [r.amount for r in self.receipts if r.amount is not None and r.kind == "发票"]
        all_amt = [r.amount for r in self.receipts if r.amount is not None]
        if inv:
            self.amount = max(inv)
        elif all_amt:
            self.amount = max(all_amt)
