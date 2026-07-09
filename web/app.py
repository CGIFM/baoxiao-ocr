#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Flask 后端：扫描 → 归类 → 导出报销 PDF。单用户桌面应用。"""
import os
import sys
import uuid
import tempfile

from flask import Flask, request, jsonify, send_file, render_template

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import scan_path, classify, export_pdf
from core.models import Receipt

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["JSON_AS_ASCII"] = False

STATE = {"receipts": [], "orders": [], "source": "", "last_pdf": ""}


def receipt_dict(r: Receipt) -> dict:
    return {
        "id": r.id, "kind": r.kind, "amount": r.amount, "date": r.date,
        "invoice_no": r.invoice_no, "title": r.title, "description": r.description,
        "source_file": r.source_file, "source_page": r.source_page,
        "method": r.method, "note": r.note, "image_path": r.image_path,
    }


def order_dict(o) -> dict:
    return {
        "id": o.id, "title": o.title, "amount": o.amount, "date": o.date,
        "receipts": [receipt_dict(r) for r in o.receipts],
    }


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/scan", methods=["POST"])
def api_scan():
    path = os.path.expanduser((request.json or {}).get("path", "").strip())
    if not path or not os.path.exists(path):
        return jsonify({"error": f"路径不存在：{path}"}), 400
    try:
        receipts = scan_path(path, progress=lambda m: None)
    except Exception as e:
        return jsonify({"error": f"识别失败：{e}"}), 500
    STATE["receipts"] = receipts
    STATE["source"] = path
    STATE["orders"] = classify(receipts)
    return jsonify({
        "source": path,
        "receipts": [receipt_dict(r) for r in receipts],
        "orders": [order_dict(o) for o in STATE["orders"]],
    })


@app.route("/api/regroup", methods=["POST"])
def api_regroup():
    """前端改了票据金额/发票号后，从 STATE 取完整票据，应用改动，重新归类。"""
    edits = {r["id"]: r for r in (request.json or {}).get("receipts", [])}
    for r in STATE["receipts"]:
        e = edits.get(r.id)
        if not e:
            continue
        if e.get("amount") not in (None, ""):
            try:
                r.amount = float(e["amount"])
            except Exception:
                pass
        if e.get("title"):
            r.title = e["title"]
        if e.get("invoice_no") is not None:
            r.invoice_no = e["invoice_no"]
    STATE["orders"] = classify(STATE["receipts"])
    return jsonify({"orders": [order_dict(o) for o in STATE["orders"]]})


@app.route("/api/move", methods=["POST"])
def api_move():
    """把指定票据从原订单移动到目标订单；删空订单；refresh + 重新编号。"""
    data = request.json or {}
    ids = set(data.get("receipt_ids", []))
    target = data.get("target_order", "")
    if not ids or not target:
        return jsonify({"error": "缺少 receipt_ids 或 target_order"}), 400
    moved = []
    for o in STATE["orders"]:
        keep, cur = [], []
        for r in o.receipts:
            (cur if r.id in ids else keep).append(r)
        o.receipts = keep
        moved.extend(cur)
    if not moved:
        return jsonify({"error": "没找到要移动的票据"}), 400
    for o in STATE["orders"]:
        if o.id == target:
            o.receipts.extend(moved)
            break
    from core.classifier import _date_key
    STATE["orders"] = [o for o in STATE["orders"] if o.receipts]
    for o in STATE["orders"]:
        o.refresh()
    STATE["orders"].sort(key=lambda o: (_date_key(o.date), -o.amount))
    for i, o in enumerate(STATE["orders"], 1):
        o.id = f"订单{i}"
    STATE["receipts"] = [r for o in STATE["orders"] for r in o.receipts]
    return jsonify({"orders": [order_dict(o) for o in STATE["orders"]],
                    "moved": len(moved)})


@app.route("/api/export", methods=["POST"])
def api_export():
    orders = STATE.get("orders", [])
    if not orders:
        return jsonify({"error": "没有可导出的订单，请先识别"}), 400
    out_dir = os.path.join(os.path.expanduser("~/Desktop"))
    out = os.path.join(out_dir, f"报销汇总_{uuid.uuid4().hex[:6]}.pdf")
    try:
        export_pdf(orders, out)
    except Exception as e:
        return jsonify({"error": f"导出失败：{e}"}), 500
    STATE["last_pdf"] = out
    return jsonify({"ok": True, "pdf": out, "size_kb": os.path.getsize(out) // 1024})


@app.route("/api/download")
def api_download():
    p = STATE.get("last_pdf")
    if not p or not os.path.exists(p):
        return ("未导出", 404)
    return send_file(p, as_attachment=True, download_name=os.path.basename(p))


@app.route("/api/image")
def api_image():
    p = request.args.get("path", "")
    # 本地单用户应用，只要是已存在的本地文件就返回（渲染图在 /var/folders 或 /tmp）
    if p and os.path.isfile(p):
        return send_file(p)
    return ("", 404)


def _free_port(start=8766):
    """从 start 开始找一个空闲端口。"""
    import socket
    for p in range(start, start + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


if __name__ == "__main__":
    import webbrowser
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    print(f"报销归集工具运行在 {url}")
    webbrowser.open(url)
    app.run(host="127.0.0.1", port=port, debug=False)
