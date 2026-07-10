"""PDF 导出：把订单导出成「目录 + 页眉 + 每张凭证/拼图」的报销汇总 PDF。

- 拼图模式：一个订单的多张图拼到一页（横向左右排 / 竖向上下排）
- 大小控制：二分搜索最大 JPEG quality 满足 max_size_mb，尽量接近目标保证清晰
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
_COMPRESS_CACHE = os.path.join(tempfile.gettempdir(), "baoxiao_pdf_compress")
os.makedirs(_COMPRESS_CACHE, exist_ok=True)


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


def _compress_at(paths, quality, max_w=1800) -> dict:
    """把 paths 压缩到指定 quality/max_w（缓存），返回 {原路径: 压缩路径}。"""
    img_map = {}
    for p in paths:
        key = hashlib.md5(p.encode("utf-8")).hexdigest()[:10]
        out = os.path.join(_COMPRESS_CACHE, f"{key}_{max_w}_{quality}.jpg")
        if not os.path.exists(out):
            try:
                im = Image.open(p).convert("RGB")
                w, h = im.size
                if w > max_w:
                    im = im.resize((max_w, int(h * max_w / w)), Image.LANCZOS)
                im.save(out, "JPEG", quality=quality)
            except Exception:
                continue
        if os.path.exists(out):
            img_map[p] = out
    return img_map


def _all_image_paths(orders) -> list:
    paths = []
    for o in orders:
        for r in o.receipts:
            if r.image_path and os.path.exists(r.image_path):
                paths.append(r.image_path)
    return list(dict.fromkeys(paths))


def export_pdf(orders: list, out_path: str, title: str = "报销凭证汇总",
               progress=None, max_size_mb: float = 10, collage=None) -> str:
    """collage: {"enabled": bool, "direction": "h"/"v", "per_order": {order_id: bool}}。"""
    font = _ensure_font()
    W, Hh = A4
    M = 36
    header_h = 46
    gap = 10

    def use_collage(o):
        if not collage or not collage.get("enabled"):
            return False
        return collage.get("per_order", {}).get(o.id, True)

    # 算页码（拼图订单 1 页，普通订单 N 张 N 页）
    order_pages = []  # (order, start_page, use_collage)
    page = 2
    for o in orders:
        uc = use_collage(o)
        order_pages.append((o, page, uc))
        page += 1 if uc else max(1, len(o.receipts))
    total_pages = page - 1
    toc_pages = [(o, p) for o, p, _ in order_pages]

    def render(img_map):
        c = canvas.Canvas(out_path, pagesize=A4)
        c.setTitle(title)
        _draw_toc(c, orders, toc_pages, total_pages, title, font, W, Hh, M)
        c.showPage()
        cur = 2
        for o, start, uc in order_pages:
            if uc:
                _draw_collage_page(c, o, cur, total_pages, (collage or {}).get("direction", "auto"),
                                   font, W, Hh, M, header_h, gap, img_map)
                c.showPage()
                cur += 1
                if progress:
                    progress(f"拼图 {cur-1}/{total_pages}")
            else:
                for ri, r in enumerate(o.receipts):
                    _draw_header(c, o, cur, total_pages, font, W, Hh, M, header_h, f"{ri+1}/{len(o.receipts)}")
                    _draw_receipt(c, r, o, font, W, Hh, M, header_h, gap, img_map)
                    c.showPage()
                    cur += 1
                    if progress:
                        progress(f"导出 {cur-1}/{total_pages}")
        c.save()

    # 二分 max_w（分辨率），quality 固定 85 保证清晰，调分辨率逼近目标大小
    all_paths = _all_image_paths(orders)
    if not max_size_mb or not all_paths:
        render({})
        return out_path
    target = max_size_mb * 1024 * 1024
    render({})
    if os.path.getsize(out_path) <= target:
        return out_path
    # 从高清晰到低，第一个不超过目标的就是最接近目标的清晰档（档位加密减少跳跃）
    levels = [(95,2400),(93,2300),(91,2200),(89,2100),(88,2050),(87,2000),(86,1950),(85,1900),(84,1850),(83,1800),(82,1750),(81,1700),(80,1650),(78,1600),(76,1500),(73,1400),(68,1300),(62,1200),(55,1000),(48,850)]
    for q, mw in levels:
        img_map = _compress_at(all_paths, q, mw)
        render(img_map)
        if os.path.getsize(out_path) <= target:
            return out_path
    render(_compress_at(all_paths, 40, 600))
    return out_path


def _draw_toc(c, orders, order_pages, total_pages, title, font, W, H, M):
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont(font, 20)
    c.drawString(M, H - M - 18, title)
    c.setFont(font, 9)
    c.setFillColorRGB(0.4, 0.4, 0.4)
    c.drawString(M, H - M - 34, f"共 {len(orders)} 个订单 · {total_pages-1} 页")
    y = H - M - 60
    c.setFillColorRGB(0.2, 0.2, 0.2)
    c.setFont(font, 10)
    for name, x in [("订单", M), ("标题 / 说明", M + 60), ("金额", M + 360), ("页码", M + 450)]:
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
        end = start + (1 if (len(o.receipts) > 1 and start + 1 <= total_pages) else max(1, len(o.receipts)) - 1)
        end = start if start == end else end
        c.drawString(M + 450, y, str(start))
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


def _draw_header(c, order, page_no, total_pages, font, W, H, M, header_h, receipt_idx):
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
    c.drawString(M + 6, H - M - 32, ((order.date + " · ") if order.date else "") + f"凭证 {receipt_idx}")
    c.setFont(font, 13)
    c.setFillColorRGB(0.8, 0.2, 0.2)
    c.drawRightString(W - M - 6, H - M - 20, f"¥{order.amount:.2f}" if order.amount else "—")
    c.setFont(font, 8)
    c.setFillColorRGB(0.45, 0.45, 0.45)
    c.drawRightString(W - M - 6, H - M - 34, f"第 {page_no}/{total_pages} 页")


def _img_path_for(r, img_map):
    p = r.image_path
    if not p:
        return None
    return img_map.get(p, p) if img_map else p


def _draw_receipt(c, r, order, font, W, H, M, header_h, gap, img_map):
    top = H - M - header_h - gap
    avail_w = W - 2 * M - 8
    avail_h = top - M - 30
    img_path = _img_path_for(r, img_map)
    if img_path and os.path.exists(img_path):
        try:
            with Image.open(img_path) as im:
                iw, ih = im.size
            dw, dh = _fit_size(iw, ih, avail_w, avail_h)
            x = (W - dw) / 2
            y = top - dh
            c.drawImage(img_path, x, y, dw, dh, preserveAspectRatio=True, mask="auto")
            c.setStrokeColorRGB(0.85, 0.85, 0.85); c.setLineWidth(0.5)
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


def _draw_collage_page(c, order, page_no, total_pages, direction, font, W0, H0, M, header_h, gap, img_map):
    """拼图：按图片平均宽高比自动选 A4 方向——多竖图(高>宽)→横向A4左右排；多横图→竖向A4上下排。direction: 'auto'/'h'/'v'。"""
    from reportlab.lib.pagesizes import A4, landscape, portrait
    items = []
    for r in order.receipts:
        p = _img_path_for(r, img_map)
        if p and os.path.exists(p):
            try:
                with Image.open(p) as im:
                    items.append((im.size, p))
            except Exception:
                continue
    if not items:
        c.setPageSize(portrait(A4))
        return
    aspects = [iw / ih for (iw, ih), _ in items if ih > 0]
    avg = sum(aspects) / len(aspects) if aspects else 1
    landscape_mode = (avg < 1) if direction == "auto" else (direction == "h")
    pagesize = landscape(A4) if landscape_mode else portrait(A4)
    W, H = pagesize
    c.setPageSize(pagesize)

    _draw_header(c, order, page_no, total_pages, font, W, H, M, header_h, f"拼图 {len(order.receipts)}张")
    top = H - M - header_h - gap
    avail_w = W - 2 * M - 8
    avail_h = top - M - 26
    if landscape_mode:
        # 横向 A4：竖图左右排成一排
        n = len(items)
        each_w = (avail_w - gap * (n - 1)) / n
        scaled = [(each_w, ih * each_w / iw) for (iw, ih), _ in items]
        max_h = max(h for _, h in scaled)
        if max_h > avail_h:
            s = avail_h / max_h
            scaled = [(w * s, h * s) for w, h in scaled]
        x = M + 4
        for (_, p), (dw, dh) in zip(items, scaled):
            y = top - dh
            c.drawImage(p, x, y, dw, dh, preserveAspectRatio=True, mask="auto")
            c.setStrokeColorRGB(0.85, 0.85, 0.85); c.setLineWidth(0.5)
            c.rect(x, y, dw, dh, fill=0, stroke=1)
            x += dw + gap
    else:
        # 竖向 A4：横图上下排
        scaled = [(avail_w, ih * avail_w / iw) for (iw, ih), _ in items]
        total_h = sum(h for _, h in scaled) + gap * (len(scaled) - 1)
        if total_h > avail_h:
            s = avail_h / total_h
            scaled = [(w * s, h * s) for w, h in scaled]
        y = top
        for (_, p), (dw, dh) in zip(items, scaled):
            x = (W - dw) / 2
            c.drawImage(p, x, y - dh, dw, dh, preserveAspectRatio=True, mask="auto")
            c.setStrokeColorRGB(0.85, 0.85, 0.85); c.setLineWidth(0.5)
            c.rect(x, y - dh, dw, dh, fill=0, stroke=1)
            y -= dh + gap
    c.setFont(font, 8); c.setFillColorRGB(0.45, 0.45, 0.45)
    c.drawString(M, M + 8, f"拼图 {len(items)} 张  ·  订单金额：¥{order.amount:.2f}" if order.amount is not None else f"拼图 {len(items)} 张")
