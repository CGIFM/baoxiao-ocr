"""提取引擎：扫描报销文件夹，把每页/每张图变成一个 Receipt。

- 电子发票 XML → 精确金额/发票号/行程
- PDF 文本层 → 行程单/发票结构化解析
- 纯图片页 / 截图 → 渲染后走百度 OCR
"""
import os
import re
import html
import hashlib
import unicodedata
import tempfile
import xml.etree.ElementTree as ET
from typing import Callable, Optional

import fitz  # PyMuPDF

from .models import Receipt
from . import baidu_ocr

IMG_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
RENDER_DPI = 150
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".baoxiao-ocr", "render")
os.makedirs(CACHE_DIR, exist_ok=True)

# —— 通用正则 ——
RE_AMOUNT = re.compile(r"[¥￥]?\s*(-?\d+(?:\.\d{1,2})?)\s*元?")
RE_DATE = re.compile(r"(\d{4})\s*[-年]\s*(\d{1,2})\s*[-月]\s*(\d{1,2})\s*日?(?:\s*(\d{1,2})[：:](\d{2}))?")
RE_INVOICE_NO = re.compile(r"发票号码[：:]\s*(\d{8,})")
RE_TRAVEL_AMT = re.compile(r"发票金额[：:]\s*(\d+(?:\.\d+)?)")
RE_HIGHWAY = re.compile(r"([一-龥A-Za-z]+高速[一-龥A-Za-z-]*?站[一-龥A-Za-z-]*)")
RE_COMPANY = re.compile(r"[一-龥]{2,}(?:有限公司|股份有限公司|集团)")


def scan_folder(folder: str, progress: Optional[Callable[[str], None]] = None) -> list:
    """递归扫描 folder，返回 Receipt 列表。progress 回调上报进度。"""
    def log(msg):
        if progress:
            progress(msg)

    files = []
    for root, _, fs in os.walk(folder):
        for fn in fs:
            if fn.startswith(".") or fn == ".DS_Store":
                continue
            files.append(os.path.join(root, fn))

    # ① 先解析所有 XML（电子发票原始数据，金额最权威）
    xml_index = {}  # invoice_no -> dict
    for f in files:
        if f.lower().endswith(".xml"):
            log(f"解析电子发票XML: {os.path.basename(f)}")
            xml_index.update(_parse_xml(f))

    # ② 处理 PDF 和图片
    receipts = []
    seq = 0
    for f in sorted(files):
        ext = os.path.splitext(f)[1].lower()
        if ext == ".pdf":
            log(f"处理PDF: {os.path.basename(f)}")
            got = _process_pdf(f, xml_index, log)
            for r in got:
                seq += 1
                r.id = r.id or f"R{seq:03d}"
            receipts.extend(got)
        elif ext in IMG_EXTS:
            log(f"OCR图片: {os.path.basename(f)}")
            r = _process_image(f)
            if r:
                seq += 1
                r.id = f"R{seq:03d}"
                receipts.append(r)
    log(f"扫描完成，共 {len(receipts)} 张票据")
    return receipts


def scan_path(path: str, progress: Optional[Callable[[str], None]] = None) -> list:
    """单文件或文件夹统一入口。文件夹走 scan_folder，单文件只处理它本身。"""
    if os.path.isdir(path):
        return scan_folder(path, progress)
    log = progress or (lambda m: None)
    ext = os.path.splitext(path)[1].lower()
    rs = []
    if ext == ".pdf":
        # 扫同目录 XML（电子发票配套，提升金额/行程精确度）
        xml_index = {}
        d = os.path.dirname(path)
        if d and os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower().endswith(".xml"):
                    try:
                        xml_index.update(_parse_xml(os.path.join(d, f)))
                    except Exception:
                        pass
        rs = _process_pdf(path, xml_index, log)
    elif ext in IMG_EXTS:
        r = _process_image(path)
        if r:
            rs = [r]
    for i, r in enumerate(rs, 1):
        r.id = r.id or f"R{i:03d}"
    return rs


def _localname(tag: str) -> str:
    """去掉 XML 命名空间和前缀的标签本地名。"""
    return tag.split("}")[-1].split(":")[-1]


def _parse_xml(path: str) -> dict:
    """解析电子发票 XML（dzfp 格式），返回 {发票号: {金额,日期,商家,行程}}。"""
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception:
        return {}
    fields = {}
    for el in root.iter():
        name = _localname(el.tag)
        txt = (el.text or "").strip()
        if not txt:
            continue
        if name == "EIid" and txt.isdigit():
            fields.setdefault("invoice_no", txt)
        elif name in ("TotalTax-includedAmount", "TotaltaxIncludedAmount"):
            fields.setdefault("amount", _to_float(txt))
        elif name == "RequestTime":
            fields.setdefault("date", txt)
        elif name == "SellerName":
            fields.setdefault("title", html.unescape(txt))
        elif name == "Remark":
            fields.setdefault("description", html.unescape(txt))
    if fields.get("invoice_no"):
        return {fields["invoice_no"]: fields}
    return {}


def _render_page(pdf_path: str, page_idx: int) -> str:
    """渲染 PDF 某页为 PNG（带缓存），返回图片路径。"""
    key = f"{hashlib.md5(pdf_path.encode('utf-8')).hexdigest()[:8]}_{os.path.basename(pdf_path)}_{page_idx + 1:02d}"
    # 用文件 mtime 让缓存失效
    out = os.path.join(CACHE_DIR, f"{key}.png")
    try:
        mtime = os.path.getmtime(pdf_path)
        cache_flag = out + ".mtime"
        if os.path.exists(out) and os.path.exists(cache_flag):
            if abs(float(open(cache_flag).read()) - mtime) < 1:
                return out
        doc = fitz.open(pdf_path)
        pix = doc[page_idx].get_pixmap(dpi=RENDER_DPI)
        pix.save(out)
        doc.close()
        with open(cache_flag, "w") as fh:
            fh.write(str(mtime))
    except Exception:
        pass
    return out


def _process_pdf(pdf_path: str, xml_index: dict, log) -> list:
    """处理一个 PDF，每页产出一个 Receipt。"""
    out = []
    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        log(f"  打开失败: {e}")
        return out
    base = os.path.basename(pdf_path)
    for i in range(doc.page_count):
        page = doc[i]
        text = unicodedata.normalize("NFKC", page.get_text()).strip()
        img = _render_page(pdf_path, i)
        r = Receipt(
            source_file=base,
            source_page=i + 1,
            image_path=img,
            raw_text=text,
        )
        if "行程单" in text or "通行费电子行程单" in text:
            r.kind = "行程单"
            _parse_travel(text, r)
            r.method = "text"
        elif "电子发票" in text or "发票代码" in text or "价税合计" in text:
            r.kind = "发票"
            _parse_invoice(text, r)
            r.method = "text"
        elif text:
            # 有文本但不像发票——当扫描件文本处理
            r.kind = "扫描件"
            r.method = "text"
            _parse_generic(text, r)
        else:
            # 无文本层 → OCR
            r.kind = "图片"
            r.method = "ocr"
            log(f"  OCR 第{i+1}页…")
            ocr_text = baidu_ocr.ocr(img)
            if isinstance(ocr_text, dict):
                r.note = ocr_text.get("error", "OCR失败")
                r.raw_text = ""
            else:
                ocr_text = unicodedata.normalize("NFKC", ocr_text)
                r.raw_text = ocr_text
                _parse_ocr(ocr_text, r)
        # 用 XML 数据补充/校验
        if r.invoice_no and r.invoice_no in xml_index:
            x = xml_index[r.invoice_no]
            if r.amount is None and "amount" in x:
                r.amount = x["amount"]
            if not r.date and "date" in x:
                r.date = x["date"]
            if not r.title and "title" in x:
                r.title = x["title"]
            if not r.description and "description" in x:
                r.description = x["description"]
            r.method = (r.method + "+xml").replace("text+xml", "xml")
        out.append(r)
    doc.close()
    return out


def _process_image(path: str) -> Optional[Receipt]:
    r = Receipt(
        source_file=os.path.basename(path),
        source_page=0,
        image_path=path,
        kind="图片",
        method="ocr",
    )
    text = baidu_ocr.ocr(path)
    if isinstance(text, dict):
        r.note = text.get("error", "OCR失败")
        return r
    text = unicodedata.normalize("NFKC", text)
    r.raw_text = text
    _parse_ocr(text, r)
    return r


# —— 文本解析子程序 ——
def _to_float(s: str) -> Optional[float]:
    try:
        return float(str(s).replace(",", "").replace("￥", "").replace("¥", "").strip())
    except Exception:
        return None


def _is_year(v) -> bool:
    """是否像年份（2000-2100 的整数），用于排除把年份当金额。"""
    return v is not None and 2000 <= v <= 2100 and abs(v - round(v)) < 1e-6


def _pick_amount(text: str) -> Optional[float]:
    """从文本里挑最可能的金额：带￥/元的数字，排除年份。"""
    cands = []
    for m in re.finditer(r"[¥￥]\s*(\d+(?:\.\d{1,2})?)", text):
        v = _to_float(m.group(1))
        if v is not None:
            cands.append(v)
    if not cands:
        for m in re.finditer(r"(\d+\.\d{2})\s*元", text):
            cands.append(_to_float(m.group(1)))
    cands = [c for c in cands if c is not None and 0 < c < 100000 and not _is_year(c)]
    return max(cands) if cands else None


def _parse_travel(text: str, r: Receipt):
    m = RE_TRAVEL_AMT.search(text)
    if m:
        r.amount = _to_float(m.group(1))
    m = RE_INVOICE_NO.search(text)
    if m:
        r.invoice_no = m.group(1)
    stations = RE_HIGHWAY.findall(text)
    if stations:
        r.title = "通行费行程单"
        r.description = " → ".join(dict.fromkeys(stations))
    dm = RE_DATE.search(text)
    if dm:
        r.date = _fmt_date(dm)


def _parse_invoice(text: str, r: Receipt):
    # 发票号：长数字串（20位左右）
    m = re.search(r"\b(\d{20})\b", text) or RE_INVOICE_NO.search(text)
    if m:
        r.invoice_no = m.group(1)
    # 金额：小写栏的 ¥75.00 或 75.00元
    for pat in [r"（小写）\D*?(\d+\.\d{2})", r"价税合计.{0,20}?(\d+\.\d{2})", r"[¥￥]\s*(\d+\.\d{2})"]:
        mm = re.search(pat, text)
        if mm:
            r.amount = _to_float(mm.group(1))
            break
    dm = RE_DATE.search(text)
    if dm:
        r.date = _fmt_date(dm)
    if "通行费" in text or "高速" in text:
        r.title = "通行费发票"
    elif "行程信息" in text:
        r.title = "电子发票"
    mrem = re.search(r"行程信息[：:](.+?)(?:\n\d|$)", text, re.S)
    if mrem:
        r.description = mrem.group(1).strip()[:120]
    # 商家：销方名称
    cm = RE_COMPANY.search(text)
    if cm and not r.title:
        r.title = cm.group(0)


def _parse_ocr(text: str, r: Receipt):
    """截图/扫描件 OCR 文本的启发式解析。"""
    # 商家：公司名
    cm = RE_COMPANY.search(text)
    if cm:
        r.title = cm.group(0)
    # 日期
    dm = RE_DATE.search(text)
    if dm:
        r.date = _fmt_date(dm)
    # 金额优先级：① 价税合计/小写(发票含税总额) ② 负号扣款(支付) ③ 实付/支付/合计 ④ ￥最大兜底
    amt = None
    for kw in ["价税合计", "（小写）", "小写", "总额", "实付", "支付金额", "交易金额", "合计", "金额"]:
        m = re.search(kw + r"[^\d¥￥\-]{0,10}([¥￥]?\s*\d+(?:\.\d{1,2})?)", text)
        if m:
            v = _to_float(m.group(1))
            if v is not None and not _is_year(v):
                amt = abs(v); break
    if amt is None:
        negs = [_to_float(x) for x in re.findall(r"-\s*(\d+\.\d{2})", text)]
        negs = [v for v in negs if v and not _is_year(v)]
        if negs:
            amt = max(negs)
    if amt is None:
        amt = _pick_amount(text)
    r.amount = amt
    # 类型线索
    if "通行费" in text or "高速" in text:
        r.description = "通行费"
    elif "餐饮" in text or "餐厅" in text:
        r.description = "餐饮"
    elif "出租" in text or "打车" in text or "网约车" in text:
        r.description = "交通"


def _parse_generic(text: str, r: Receipt):
    dm = RE_DATE.search(text)
    if dm:
        r.date = _fmt_date(dm)
    r.amount = _pick_amount(text)
    cm = RE_COMPANY.search(text)
    if cm:
        r.title = cm.group(0)


def _fmt_date(m: re.Match) -> str:
    y, mo, d = m.group(1), m.group(2), m.group(3)
    base = f"{y}-{int(mo):02d}-{int(d):02d}"
    if m.group(4):
        base += f" {m.group(4)}:{m.group(5)}"
    return base


def reparse_receipt(r: Receipt) -> bool:
    """重新提取某票据的金额等（图片重 OCR 绕过缓存；文本票据重新解析）。成功返回 True。"""
    if r.method and "ocr" in r.method and r.image_path and os.path.exists(r.image_path):
        text = baidu_ocr.ocr(r.image_path, use_cache=False)
        if isinstance(text, dict):
            return False
        text = unicodedata.normalize("NFKC", text)
        r.raw_text = text
        r.amount = None
        _parse_ocr(text, r)
        return True
    if r.raw_text:
        r.amount = None
        if r.kind == "行程单":
            _parse_travel(r.raw_text, r)
        elif r.kind == "发票":
            _parse_invoice(r.raw_text, r)
        else:
            _parse_generic(r.raw_text, r)
        return True
    return False
