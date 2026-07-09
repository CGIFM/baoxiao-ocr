# 更新日志

## 2026-07-09

- **初版核心引擎完成**：models / extractor / classifier / exporter。
  - 电子发票 XML 精确解析 + PDF 文本层提取 + 图片百度 OCR，统一成 Receipt。
  - PDF 文本做 NFKC 归一化，修复「金」是 CJK 兼容字符 `⾦` 导致正则匹配不到发票金额的问题。
  - 金额提取：排除年份（2026→不当作金额）、优先负号扣款（-117.87 实付）。
  - 按发票号 + 金额（容差 0.05）归订单。
  - reportlab 导出 A4 PDF：目录页 + 每凭证一页 + 页眉（订单号·金额·日期）。
  - 百度 OCR 加结果缓存（按图片 md5），重复识别秒出。
- **FlClash 网络修复**：profile 的 `dns.fake-ip-filter` 加 `geosite:cn`，百度域名走真实 IP 直连，OCR 稳定 1.5s 返回（详见记忆 [[reference_flclash_cn_direct]]）。
- **合并.pdf（12 页）验证通过**：8 页 OCR + 4 页文本提取，正确归出 75 元 / 22 元通行费订单（发票+行程单+截图配对）。

## 2026-07-09（续）

- **HTML 界面 + Flask 后端完成**：扫描 / 重新归类 / 导出 / 图片预览 / 金额可编辑 / 拖拽路径；自动找空闲端口（避 8765/8766 被占）。
- **pywebview 桌面窗口封装**：原生窗口 1280×840，双击 `desktop.py` 即用。
- **PyInstaller 打包成 `dist/报销凭证归集.app`**（90 MB，arm64，双击运行）。
- 修复图片 404（macOS tmp 在 `/var/folders`，放宽 `/api/image` 校验）。
- **全部 5 任务完成**，端到端跑通。
