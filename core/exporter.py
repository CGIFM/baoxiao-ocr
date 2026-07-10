"""PDF 导出：把订单导出成「目录 + 页眉 + 每张凭证」的报销汇总 PDF。

布局（A4）：
- 第 1 页：目录（订单号 / 标题 / 金额 / 日期 / 页码）
- 正文：每张票据占一页，页眉写所属订单信息（订单号·金额·日期·标题）

支持 max_size_mb：按目标大小自动压缩图片（PIL 缩放 + JPEG quality），取满足限制的最清晰档。
"""
import os
import hashlib
import tempfile

from PIL import Image

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .models import Order

_CN_FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
]
_FONT_NAME = None


def _ensure_font() -> str:
    global _FONT_NAME
    if _FONT_NAME:
        return _FONT_NAME
    for path in _CN_FONT_CANDIDATES:
        if not os.path.exists(path):
            continue
        for idx in range(6):
            try:
                name = f"BaoxCn{idx}"
                pdfmetrics.registerFont(TTFont(name, path, subfontIndex=idx))
                _FONT_NAME = name
                return name
            except Exception:
                continue
    _FONT_NAME = "Helvetica"
    return _FONT_NAME


def _fit_size(iw, ih, max_w, max_h):
    scale = min(max_w / iw, max_h / ih)
    return iw * scale, ih * scale


_COMPRESS_CACHE = os.path.join(tempfile.gettempdir(), "baoxiao_pdf_compress")
os.makedirs(_COMPRESS_CACHE, exist_ok=True)


def _build_compressed_map(orders, max_size_mb: float) -> dict:
    """按 max_size_mb 压缩图片，返回 {原路径: 压缩路径}。原总大小不超限则返回 {}。"""
    paths = []
    for o in orders:
        for r in o.receipts:
            if r.image_path and os.path.exists(r.image_path):
                paths.append(r.image_path)
    paths = list(dict.fromkeys(paths))
    if not paths:
        return {}
    target = max_size_mb * 1024 * 1024 * 0.8  # 留 PDF 容器开销
    total = sum(os.path.getsize(p) for p in paths)
    if total <= target:
        return {}
    # 按压缩比选 quality 和最大宽度（取满足限制的最清晰档）
    ratio = target / total
    q = max(40, min(88, int(88 * (ratio ** 0.6))))
    mw = max(800, min(2000, int(2000 * (ratio ** 0.5))))
    img_map = {}
    for p in paths:
        key = hashlib.md5(p.encode("utf-8")).hexdigest()[:10]
        out = os.path.join(_COMPRESS_CACHE, f"{key}_{mw}_{q}.jpg")
        if not os.path.exists(out):
            try:
                im = Image.open(p).convert("RGB")
                w, h = im.size
                if w > mw:
                    im = im.resize((mw, int(h * mw / w)), Image.LANCZOS)
                im.save(out, "JPEG", quality=q)
            except Exception:
                continue
        if os.path.exists(out):
            img_map[p] = out
    return img_map


def export_pdf(orders: list, out_path: str, title: str = "报销凭证汇总",
               progress=None, max_size_mb: float = 10) -> str:
    font = _ensure_font()
    W, Hh = A4
    M = 36
    header_h = 46
    gap = 10

    order_pages = []
    page = 2
    for o in orders:
        order_pages.append((o, page))
        page += max(1, len(o.receipts))
    total_pages = page - 1

    def render(img_map):
        c = canvas.Canvas(out_path, pagesize=A4)
        c.setTitle(title)
        _draw_toc(c, orders, order_pages, total_pages, title, font, W, Hh, M)
        c.showPage()
        cur = 2
        for o, start in order_pages:
            for ri, r in enumerate(o.receipts):
                _draw_header(c, o, cur, total_pages, font, W, Hh, M, header_h, f"{ri+1}/{len(o.receipts)}")
                _draw_receipt(c, r, o, font, W, Hh, M, header_h, gap, img_map)
                c.showPage(); cur += 1
                if progress:
                    progress(f"导出 {cur-1}/{total_pages}")
        c.save()

    img_map = _build_compressed_map(orders, max_size_mb) if max_size_mb else {}
    render(img_map)
    # 超限则更激进压缩重导一次
    if max_size_mb and os.path.getsize(out_path) > max_size_mb * 1024 * 1024:
        render(_build_compressed_map(orders, max_size_mb * 0.55))
    return out_path


def _draw_toc(c, orders, order_pages, total_pages, title, font, W, H, M):
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont(font, 20)
    c.drawString(M, H - M - 18, title)
    c.setFont(font, 9)
    c.setFillColorRGB(0.4, 0.4, 0.4)
    c.drawString(M, H - M - 34, f"共 {len(orders)} 个订单 · {total_pages-1} 张凭证")

    y = H - M - 60
    c.setFillColorRGB(0.2, 0.2, 0.2)
    c.setFont(font, 10)
    for name, x, _w in [("订单", M, 60), ("标题 / 说明", M + 60, 250), ("金额", M + 360, 70), ("页码", M + 450, 50)]:
        c.drawString(x, y, name)
    c.setStrokeColorRGB(0.8, 0.8, 0.8)
    c.line(M, y - 6, W - M, y - 6)

    y -= 24
    total_amount = 0.0
    for o, start in order_pages:
        if y < M + 40:
            c.showPage(); y = H - M
        c.setFont(font, 10)
        c.setFillColorRGB(0.1, 0.1, 0.1)
        c.drawString(M, y, o.id)
        c.drawString(M + 60, y, (o.title or "—")[:24])
        if o.date:
            c.setFont(font, 8); c.setFillColorRGB(0.45, 0.45, 0.45)
            c.drawString(M + 60, y - 12, o.date)
            c.setFont(font, 10); c.setFillColorRGB(0.1, 0.1, 0.1)
        amt = f"¥{o.amount:.2f}" if o.amount else "—"
        c.drawString(M + 360, y, amt)
        if o.amount:
            total_amount += o.amount
        end = start + max(1, len(o.receipts)) - 1
        c.drawString(M + 450, y, f"{start}" if start == end else f"{start}-{end}")
        y -= 30

    y -= 6
    c.setStrokeColorRGB(0.8, 0.8, 0.8)
    c.line(M, y, W - M, y)
    y -= 18
    c.setFont(font, 11); c.setFillColorRGB(0.8, 0.2, 0.2)
    c.drawString(M + 60, y, "合计")
    c.drawString(M + 360, y, f"¥{total_amount:.2f}")
    c.setFont(font, 8); c.setFillColorRGB(0.5, 0.5, 0.5)
    c.drawCentredString(W / 2, M / 2, f"第 1 页 / 共 {total_pages} 页（目录）")


def _draw_header(c, order: Order, page_no, total_pages, font, W, H, M, header_h, receipt_idx):
    c.setFillColorRGB(0.95, 0.96, 0.98)
    c.rect(M, H - M - header_h, W - 2 * M, header_h, fill=1, stroke=0)
    c.setStrokeColorRGB(0.3, 0.5, 0.85)
    c.setLineWidth(1.5)
    c.line(M, H - M - header_h, W - M, H - M - header_h)

    c.setFillColorRGB(0.2, 0.2, 0.2)
    c.setFont(font, 11)
    c.drawString(M + 6, H - M - 18, f"{order.id} · {order.title or ''}")
    c.setFont(font, 8)
    c.setFillColorRGB(0.4, 0.4, 0.4)
    info = (order.date + " · ") if order.date else ""
    c.drawString(M + 6, H - M - 32, info + f"凭证 {receipt_idx}")

    c.setFont(font, 13)
    c.setFillColorRGB(0.8, 0.2, 0.2)
    amt = f"¥{order.amount:.2f}" if order.amount else "—"
    c.drawRightString(W - M - 6, H - M - 20, amt)
    c.setFont(font, 8)
    c.setFillColorRGB(0.45, 0.45, 0.45)
    c.drawRightString(W - M - 6, H - M - 34, f"第 {page_no}/{total_pages} 页")


def _draw_receipt(c, r, order, font, W, H, M, header_h, gap, img_map):
    top = H - M - header_h - gap
    avail_w = W - 2 * M - 8
    avail_h = top - M - 30
    # 用压缩后的图（若有）
    img_path = img_map.get(r.image_path, r.image_path) if r.image_path else r.image_path
    if img_path and os.path.exists(img_path):
        try:
            with Image.open(img_path) as im:
                iw, ih = im.size
            dw, dh = _fit_size(iw, ih, avail_w, avail_h)
            x = (W - dw) / 2
            y = top - dh
            c.drawImage(img_path, x, y, dw, dh, preserveAspectRatio=True, mask="auto")
            c.setStrokeColorRGB(0.85, 0.85, 0.85)
            c.setLineWidth(0.5)
            c.rect(x, y, dw, dh, fill=0, stroke=1)
        except Exception as e:
            c.setFont(font, 10); c.setFillColorRGB(0.6, 0.2, 0.2)
            c.drawString(M, top - 20, f"[图片读取失败: {e}]")
    else:
        c.setFont(font, 10); c.setFillColorRGB(0.5, 0.5, 0.5)
        c.drawString(M, top - 20, "[无图片]")

    c.setFont(font, 8); c.setFillColorRGB(0.45, 0.45, 0.45)
    src = f"{r.source_file}" + (f" 第{r.source_page}页" if r.source_page else "")
    line1 = f"来源：{src}  ·  类型：{r.kind}  ·  提取：{r.method or '—'}"
    if r.invoice_no:
        line1 += f"  ·  发票号：{r.invoice_no}"
    c.drawString(M, M + 16, line1[:110])
    if order.amount is not None or r.description:
        extra = (f"订单金额：¥{order.amount:.2f}  " if order.amount is not None else "") + (r.description or "")
        c.drawString(M, M + 6, extra[:110])
