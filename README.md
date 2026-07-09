# 报销凭证归集工具（baoxiao-ocr）

把一文件夹的报销凭证（发票 / 行程单 / 支付截图 / 扫描件）自动识别金额、按订单归并，导出成带目录和页眉的汇总 PDF。带 HTML 界面，可封装成 macOS 桌面应用。

## 能干什么

- **识别**：电子发票走 XML/OFD 原始数据（金额精确），行程单/发票走 PDF 文本层提取，截图和扫描件走**百度智能云 OCR**。
- **归并**：按「发票号 + 金额」把同一笔交易的发票 + 行程单 + 支付截图归到同一订单。
- **导出**：一个 PDF，第 1 页目录（订单/金额/日期/页码），每张凭证一页，页眉写「订单号·金额·日期·标题」。
- **界面**：本地网页，可视化看所有票据、手动调整归类、一键导出。
- **封装**：pywebview 原生窗口 + PyInstaller 打包成双击运行的 `.app`。

## 目录结构

```
baoxiao-ocr/
├── core/                # 核心引擎
│   ├── models.py        # Receipt / Order 数据模型
│   ├── extractor.py     # 扫描+提取（PDF文本/XML/百度OCR）
│   ├── baidu_ocr.py     # 百度OCR封装（读 ~/.claude/config/baidu_ocr.json）
│   ├── classifier.py    # 按发票号+金额归订单
│   └── exporter.py      # reportlab 生成带目录页眉的PDF
├── web/                 # HTML界面 + Flask后端
│   ├── app.py
│   ├── templates/index.html
│   └── static/
├── desktop.py           # pywebview 桌面窗口
├── cli.py               # 命令行测试入口
├── build.sh             # PyInstaller 打包脚本
└── requirements.txt
```

## 依赖的百度 OCR 配置

读取全局配置 `~/.claude/config/baidu_ocr.json`（`api_key`/`secret_key`）。详见记忆 [[reference_baidu_ocr]]。
网络层带 FlClash fake-ip 兜底（DoH 解析真实 IP + SNI 直连），并缓存 access_token 与 OCR 结果。

## 运行

```bash
# 命令行（测试）
.venv/bin/python cli.py "/Users/cgifm/Desktop/报销/合并.pdf"

# Web 界面
.venv/bin/python web/app.py   # → http://127.0.0.1:8765

# 桌面应用（pywebview 原生窗口）
.venv/bin/python desktop.py
```

## 迭代历史

见 `PROJECT_UPDATES.md`。
