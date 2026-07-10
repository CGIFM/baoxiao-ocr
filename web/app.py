#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Flask 后端：扫描 → 归类 → 导出报销 PDF。带历史记录持久化。"""
import os
import sys
import json
import time
import uuid

from flask import Flask, request, jsonify, send_file, render_template

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import scan_path, classify, export_pdf
from core.models import Receipt, Order
from core.classifier import _date_key

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["JSON_AS_ASCII"] = False

DATA_DIR = os.path.join(os.path.expanduser("~"), ".baoxiao-ocr")
os.makedirs(DATA_DIR, exist_ok=True)
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")


def _load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            return json.load(open(CONFIG_FILE, encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False)
    except Exception:
        pass


_cfg = _load_config()
STATE = {"receipts": [], "orders": [], "source": "", "last_pdf": "", "sid": "",
         "save_dir": _cfg.get("save_dir") or os.path.expanduser("~/Downloads")}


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


def _load_history() -> list:
    if os.path.exists(HISTORY_FILE):
        try:
            return json.load(open(HISTORY_FILE, encoding="utf-8")).get("sessions", [])
        except Exception:
            return []
    return []


def _save_history(sessions: list):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump({"sessions": sessions}, f, ensure_ascii=False, indent=2)


def _summary(orders) -> dict:
    return {
        "orders": len(orders),
        "receipts": sum(len(o.receipts) for o in orders),
        "total": round(sum(o.amount or 0 for o in orders), 2),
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
    # 存历史
    sid = uuid.uuid4().hex[:8]
    STATE["sid"] = sid
    session = {
        "id": sid,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": path,
        "source_name": os.path.basename(path),
        "summary": _summary(STATE["orders"]),
        "orders": [order_dict(o) for o in STATE["orders"]],
    }
    sessions = _load_history()
    sessions.insert(0, session)
    _save_history(sessions[:100])
    return jsonify({
        "source": path, "sid": sid,
        "receipts": [receipt_dict(r) for r in receipts],
        "orders": [order_dict(o) for o in STATE["orders"]],
    })


@app.route("/api/scan_files", methods=["POST"])
def api_scan_files():
    """多文件识别（Mac 文件选择器选的多个文件，各种格式混选）。"""
    paths = [os.path.expanduser(p) for p in (request.json or {}).get("paths", []) if p]
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return jsonify({"error": "未选择有效文件"}), 400
    receipts = []
    for p in paths:
        try:
            receipts.extend(scan_path(p, progress=lambda m: None))
        except Exception:
            pass
    STATE["receipts"] = receipts
    STATE["source"] = paths[0] if len(paths) == 1 else f"{len(paths)} 个文件"
    STATE["orders"] = classify(receipts)
    sid = uuid.uuid4().hex[:8]
    STATE["sid"] = sid
    names = [os.path.basename(p) for p in paths]
    name = names[0] if len(names) == 1 else ", ".join(names[:3]) + (f" 等{len(names)}个" if len(names) > 3 else "")
    session = {
        "id": sid, "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": STATE["source"], "source_name": name,
        "summary": _summary(STATE["orders"]),
        "orders": [order_dict(o) for o in STATE["orders"]],
    }
    sessions = _load_history()
    sessions.insert(0, session)
    _save_history(sessions[:100])
    return jsonify({"source": STATE["source"], "sid": sid,
                    "receipts": [receipt_dict(r) for r in receipts],
                    "orders": [order_dict(o) for o in STATE["orders"]]})


def _merge_receipts(new_receipts, target_oid=None, force_new=False):
    """合并新票据到 STATE：指定订单归入；否则按金额匹配归入（force_new 则直接新建）。"""
    existing = {r.id for r in STATE["receipts"]}
    seq = len(STATE["receipts"])
    for r in new_receipts:
        seq += 1
        nid = f"R{seq:03d}"
        while nid in existing:
            seq += 1; nid = f"R{seq:03d}"
        r.id = nid; existing.add(nid)
    if target_oid:
        for o in STATE["orders"]:
            if o.id == target_oid:
                o.receipts.extend(new_receipts); o.refresh()
    else:
        from core.models import Order
        for r in new_receipts:
            tgt = None
            if not force_new and r.amount is not None:
                for o in STATE["orders"]:
                    if o.amount is not None and abs(o.amount - r.amount) <= 0.05:
                        tgt = o; break
            if tgt:
                tgt.receipts.append(r); tgt.refresh()
            else:
                o = Order(); o.add(r); STATE["orders"].append(o)
    for i, o in enumerate(STATE["orders"], 1):
        o.id = f"订单{i}"
    STATE["receipts"] = [r for o in STATE["orders"] for r in o.receipts]


def _persist_session(source_name="工作状态"):
    """把当前 STATE.orders 写回历史，返回 (sid, now)。"""
    sessions = _load_history()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    sid = STATE.get("sid")
    if sid and any(s["id"] == sid for s in sessions):
        for s in sessions:
            if s["id"] == sid:
                s["orders"] = [order_dict(o) for o in STATE["orders"]]
                s["summary"] = _summary(STATE["orders"]); s["time"] = now
                break
    else:
        sid = uuid.uuid4().hex[:8]; STATE["sid"] = sid
        sessions.insert(0, {"id": sid, "time": now, "source": STATE.get("source", ""),
                            "source_name": source_name, "summary": _summary(STATE["orders"]),
                            "orders": [order_dict(o) for o in STATE["orders"]]})
    _save_history(sessions[:100])
    return sid, now


@app.route("/api/add_files", methods=["POST"])
def api_add_files():
    """加文件到当前记录（不清空）。order_id 指定则加到该订单，否则按金额自动归。"""
    data = request.json or {}
    paths = [os.path.expanduser(p) for p in data.get("paths", []) if p]
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return jsonify({"error": "未选择有效文件"}), 400
    target_oid = data.get("order_id") or None
    new_rs = []
    for p in paths:
        try:
            new_rs.extend(scan_path(p, progress=lambda m: None))
        except Exception:
            pass
    if not new_rs:
        return jsonify({"error": "未能从文件提取票据"}), 400
    _merge_receipts(new_rs, target_oid)
    sid, _ = _persist_session("添加文件")
    return jsonify({"sid": sid, "added": len(new_rs),
                    "receipts": [receipt_dict(r) for r in STATE["receipts"]],
                    "orders": [order_dict(o) for o in STATE["orders"]]})


@app.route("/api/paste_image", methods=["POST"])
def api_paste_image():
    """粘贴图片（剪切板/微信截图），加到指定订单或自动归。"""
    import tempfile
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "无图片"}), 400
    target_oid = request.form.get("order_id") or ""
    oid = target_oid if target_oid not in ("", "new") else None
    force_new = target_oid == "new"
    paste_dir = os.path.join(os.path.expanduser("~"), ".baoxiao-ocr", "paste")
    os.makedirs(paste_dir, exist_ok=True)
    tmp = os.path.join(paste_dir, f"paste_{uuid.uuid4().hex[:6]}.png")
    f.save(tmp)
    new_rs = scan_path(tmp, progress=lambda m: None)
    if not new_rs:
        return jsonify({"error": "图片识别失败"}), 400
    _merge_receipts(new_rs, oid, force_new=force_new)
    sid, _ = _persist_session("粘贴图片")
    return jsonify({"sid": sid, "added": len(new_rs),
                    "receipts": [receipt_dict(r) for r in STATE["receipts"]],
                    "orders": [order_dict(o) for o in STATE["orders"]]})


@app.route("/api/reidentify", methods=["POST"])
def api_reidentify():
    """重新识别某订单内所有票据的金额（图片重OCR绕过缓存，文本重新解析）。"""
    from core import extractor
    oid = (request.json or {}).get("order_id")
    target = next((o for o in STATE["orders"] if o.id == oid), None)
    if not target:
        return jsonify({"error": "订单不存在"}), 404
    for r in target.receipts:
        extractor.reparse_receipt(r)
    target.refresh()
    sid, _ = _persist_session("重新识别")
    return jsonify({"sid": sid, "orders": [order_dict(o) for o in STATE["orders"]]})


@app.route("/api/history")
def api_history_list():
    sessions = [{"id": s["id"], "time": s["time"], "source_name": s.get("source_name", ""),
                 "source": s.get("source", ""), "summary": s.get("summary", {})}
                for s in _load_history()]
    return jsonify({"sessions": sessions, "current": STATE.get("sid", "")})


@app.route("/api/history/load")
def api_history_load():
    sid = request.args.get("sid", "")
    s = next((x for x in _load_history() if x["id"] == sid), None)
    if not s:
        return jsonify({"error": "历史不存在"}), 404
    orders = []
    for od in s.get("orders", []):
        o = Order(id=od["id"], title=od.get("title", ""), amount=od.get("amount", 0), date=od.get("date", ""))
        for rd in od.get("receipts", []):
            o.receipts.append(Receipt(
                id=rd.get("id", ""), kind=rd.get("kind", ""), amount=rd.get("amount"),
                date=rd.get("date", ""), invoice_no=rd.get("invoice_no", ""),
                title=rd.get("title", ""), description=rd.get("description", ""),
                source_file=rd.get("source_file", ""), source_page=rd.get("source_page", 0),
                method=rd.get("method", ""), note=rd.get("note", ""),
                image_path=rd.get("image_path", ""), raw_text=rd.get("raw_text", "")))
        orders.append(o)
    STATE["orders"] = orders
    STATE["receipts"] = [r for o in orders for r in o.receipts]
    STATE["source"] = s.get("source", "")
    STATE["sid"] = sid
    return jsonify({"sid": sid, "source": s.get("source", ""),
                    "orders": [order_dict(o) for o in orders]})


@app.route("/api/history/delete", methods=["POST"])
def api_history_delete():
    ids = set((request.json or {}).get("ids", []))
    sessions = [s for s in _load_history() if s["id"] not in ids]
    _save_history(sessions)
    return jsonify({"ok": True, "left": len(sessions)})


@app.route("/api/save", methods=["POST"])
def api_save():
    """把当前工作状态回写到历史（当前 session 存在则更新，否则新建）。"""
    sid = STATE.get("sid")
    sessions = _load_history()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    if sid:
        for s in sessions:
            if s["id"] == sid:
                s["orders"] = [order_dict(o) for o in STATE["orders"]]
                s["summary"] = _summary(STATE["orders"])
                s["time"] = now
                _save_history(sessions)
                return jsonify({"ok": True, "sid": sid, "time": now})
    sid = uuid.uuid4().hex[:8]
    STATE["sid"] = sid
    sessions.insert(0, {
        "id": sid, "time": now, "source": STATE.get("source", ""),
        "source_name": "工作状态", "summary": _summary(STATE["orders"]),
        "orders": [order_dict(o) for o in STATE["orders"]],
    })
    _save_history(sessions[:100])
    return jsonify({"ok": True, "sid": sid, "time": now})


@app.route("/api/regroup", methods=["POST"])
def api_regroup():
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
    data = request.json or {}
    ids = set(data.get("receipt_ids", []))
    target = data.get("target_order", "")
    if not ids or not target:
        return jsonify({"error": "缺少参数"}), 400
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
    STATE["orders"] = [o for o in STATE["orders"] if o.receipts]
    for o in STATE["orders"]:
        o.refresh()
    for i, o in enumerate(STATE["orders"], 1):
        o.id = f"订单{i}"
    STATE["receipts"] = [r for o in STATE["orders"] for r in o.receipts]
    return jsonify({"orders": [order_dict(o) for o in STATE["orders"]], "moved": len(moved)})


@app.route("/api/rename", methods=["POST"])
def api_rename():
    data = request.json or {}
    oid, title = data.get("order_id"), data.get("title", "")
    for o in STATE["orders"]:
        if o.id == oid:
            o.title = title
            return jsonify({"ok": True})
    return jsonify({"error": "订单不存在"}), 404


@app.route("/api/delete_receipts", methods=["POST"])
def api_delete_receipts():
    ids = set((request.json or {}).get("ids", []))
    for o in STATE["orders"]:
        o.receipts = [r for r in o.receipts if r.id not in ids]
    STATE["orders"] = [o for o in STATE["orders"] if o.receipts]
    for i, o in enumerate(STATE["orders"], 1):
        o.id = f"订单{i}"
    STATE["receipts"] = [r for o in STATE["orders"] for r in o.receipts]
    return jsonify({"orders": [order_dict(o) for o in STATE["orders"]]})


@app.route("/api/replace", methods=["POST"])
def api_replace():
    """前端用完整 orders 覆盖后端 STATE（撤销/恢复用）。"""
    data = request.json or {}
    orders = []
    for od in data.get("orders", []):
        o = Order(id=od["id"], title=od.get("title", ""), amount=od.get("amount", 0), date=od.get("date", ""))
        for rd in od.get("receipts", []):
            o.receipts.append(Receipt(
                id=rd.get("id", ""), kind=rd.get("kind", ""), amount=rd.get("amount"),
                date=rd.get("date", ""), invoice_no=rd.get("invoice_no", ""),
                title=rd.get("title", ""), description=rd.get("description", ""),
                source_file=rd.get("source_file", ""), source_page=rd.get("source_page", 0),
                method=rd.get("method", ""), note=rd.get("note", ""),
                image_path=rd.get("image_path", ""), raw_text=rd.get("raw_text", "")))
        orders.append(o)
    STATE["orders"] = orders
    STATE["receipts"] = [r for o in orders for r in o.receipts]
    return jsonify({"ok": True})


@app.route("/api/export", methods=["POST"])
def api_export():
    import subprocess
    orders = STATE.get("orders", [])
    if not orders:
        return jsonify({"error": "没有可导出的订单"}), 400
    save_dir = os.path.expanduser(STATE.get("save_dir", "~/Downloads"))
    os.makedirs(save_dir, exist_ok=True)
    try:
        max_mb = float((request.json or {}).get("max_size_mb") or 10)
    except Exception:
        max_mb = 10
    collage = (request.json or {}).get("collage")
    out = os.path.join(save_dir, f"报销汇总_{time.strftime('%Y%m%d_%H%M')}_{uuid.uuid4().hex[:4]}.pdf")
    try:
        export_pdf(orders, out, max_size_mb=max_mb, collage=collage)
    except Exception as e:
        return jsonify({"error": f"导出失败：{e}"}), 500
    STATE["last_pdf"] = out
    subprocess.Popen(["open", out])        # 默认 PDF 软件打开
    subprocess.Popen(["open", save_dir])   # 访达打开保存文件夹
    return jsonify({"ok": True, "pdf": out, "folder": save_dir, "size_kb": os.path.getsize(out) // 1024})


@app.route("/api/pick_folder", methods=["POST"])
def api_pick_folder():
    """macOS 原生目录选择器（osascript）。"""
    import subprocess
    try:
        r = subprocess.run(["osascript", "-e", "POSIX path of (choose folder)"],
                           capture_output=True, text=True, timeout=120)
        folder = r.stdout.strip()
        if folder:
            STATE["save_dir"] = folder
            cfg = _load_config(); cfg["save_dir"] = folder; _save_config(cfg)
            return jsonify({"folder": folder})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify({"error": "未选择"}), 400


@app.route("/api/save_dir")
def api_save_dir():
    return jsonify({"folder": STATE.get("save_dir", os.path.expanduser("~/Downloads"))})


@app.route("/api/open_folder", methods=["POST"])
def api_open_folder():
    import subprocess
    folder = os.path.expanduser((request.json or {}).get("folder") or STATE.get("save_dir", "~/Downloads"))
    if os.path.isdir(folder):
        subprocess.Popen(["open", folder])
        return jsonify({"ok": True, "folder": folder})
    return jsonify({"error": "文件夹不存在"}), 404


@app.route("/api/download")
def api_download():
    p = STATE.get("last_pdf")
    if not p or not os.path.exists(p):
        return ("未导出", 404)
    return send_file(p, as_attachment=True, download_name=os.path.basename(p))


@app.route("/api/image")
def api_image():
    p = request.args.get("path", "")
    if p and os.path.isfile(p):
        return send_file(p)
    return ("", 404)


@app.route("/api/ocr_status")
def api_ocr_status():
    try:
        from core.baidu_ocr import load_config
        load_config()
        return jsonify({"configured": True})
    except Exception as e:
        return jsonify({"configured": False, "error": str(e)})


def _free_port(start=8766):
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
    app.run(host="127.0.0.1", port=port, debug=False, threaded=False)
