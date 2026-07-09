#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行测试入口：扫描文件/夹 → 归类 → 导出 PDF。

用法：
    .venv/bin/python cli.py "/Users/cgifm/Desktop/报销/合并.pdf"
    .venv/bin/python cli.py "/Users/cgifm/Desktop/报销" 输出.pdf
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import scan_path, classify, export_pdf


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "/Users/cgifm/Desktop/报销/合并.pdf"
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.expanduser("~/Desktop/报销汇总_test.pdf")
    src = os.path.expanduser(src)

    print(f"🔍 扫描: {src}")
    receipts = scan_path(src, progress=lambda m: print(f"  {m}"))

    print(f"\n📊 提取到 {len(receipts)} 张票据：")
    for r in receipts:
        inv = f" 发票号{r.invoice_no}" if r.invoice_no else ""
        print(f"  [{r.kind:4s}] {r.source_file} p{r.source_page} | {r.display_amount:>8} | {r.date:16s} | {r.title}{inv} | {r.method}")

    print(f"\n🗂 归类为订单：")
    orders = classify(receipts)
    for o in orders:
        print(f"  {o.id}: ¥{o.amount:.2f} | {o.date} | {o.title} | {len(o.receipts)}张")

    print(f"\n📄 导出 PDF: {out}")
    export_pdf(orders, out, progress=lambda m: None)
    print(f"\n✅ 完成: {out}  ({os.path.getsize(out)//1024} KB)")


if __name__ == "__main__":
    main()
