# 报销凭证归集（baoxiao-ocr）

自动识别一文件夹的报销凭证（发票 / 行程单 / 支付截图 / 扫描件），按订单归并，导出带目录和页眉的汇总 PDF。带 HTML 界面，可封装成 macOS 桌面应用。

> 适合出差/报销场景：把散落的电子发票、ETC 行程单、招行/微信支付截图、扫描件丢进来，自动按交易归到一起，一键导成财务能直接收的 PDF。

---

## ✨ 功能

### 🔍 三路识别
- **电子发票 XML/OFD**：直接解析原始数据，金额/发票号/行程最精确
- **行程单 / 发票 PDF**：文本层提取（NFKC 归一化修复 CJK 兼容字符 `⾦→金` 等导致正则失配的问题）
- **截图 / 扫描件**：百度智能云 OCR（高精度版）
- 金额优先取**价税合计（含税）**，排除年份（2026 不当金额）、优先实付（负号扣款 `-117.87`）

### 🗂 自动归并
- 按「发票号 + 金额」把同一笔交易的**发票 + 行程单 + 支付截图**归到同一订单
- 默认按 OCR 提取的日期排序

### 🖥 界面（HTML + 原生窗口，三栏布局）
- **左**：历史记录（多选删除、Shift 范围选、可折叠）
- **中**：订单区（票据卡片、金额可编辑、来源/发票号）
- **右**：目录导航（滚动高亮当前订单、点击跳转、**拖拽排序**）

交互：
- 票据**多选**：点选 / `Shift`+点 范围（既能选也能取消）/ `⌘A` 全选（toggle）
- **剪切粘贴**：`⌘X` 剪切 → 点目标订单「📋粘贴」
- **订单改名/改金额**：双击标题 / 双击红色金额
- **🔄 重新识别**：订单级，图片绕过 OCR 缓存重识别
- **➕ 添加文件**：加到当前记录（金额自动匹配归入）/ 每订单「＋」加到该订单
- **粘贴图片**（`⌘V`）：从微信/剪切板，按**鼠标 hover 的订单**投递；不在订单上则建新订单
- **自动保存**：状态栏 `已保存 / 未保存 / 自动保存中`，操作后 1.2s 自动回写历史
- 时间范围筛选、撤销（`⌘Z`）、`Esc` 清空选择

### 📄 导出 PDF
- 第 1 页**目录**（订单 / 金额 / 日期 / 页码 + 合计）
- 每张凭证一页，**页眉**写订单信息（订单号·金额·日期·标题）
- 导出后**自动用默认 PDF 软件打开** + **访达定位保存文件夹**
- 保存目录可选（Mac 原生目录选择器），**记住上次选择**

---

## 🚀 快速开始

### 1. 配置百度 OCR（免费额度够个人用）

领取：[百度智能云 OCR 控制台](https://console.bce.baidu.com/ai/index?fromai=1#/ai/ocr/overview/index) → 创建应用 → 拿 **API Key** 和 **Secret Key**。

填入 `~/.claude/config/baidu_ocr.json`（key 只存在本机，不进仓库）：

```json
{
  "api_key": "你的 API Key",
  "secret_key": "你的 Secret Key",
  "default": "accurate_basic"
}
```

> 免费额度：高精度版 500 次/天，标准版 5 万次/天。

### 2. 运行

```bash
git clone https://github.com/CGIFM/baoxiao-ocr.git
cd baoxiao-ocr
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 命令行（最快验证）
.venv/bin/python cli.py "你的报销文件.pdf"

# Web 界面（浏览器自动打开）
.venv/bin/python web/app.py

# 桌面应用（pywebview 原生窗口）
.venv/bin/python desktop.py
```

### 3. 打包成 macOS .app

```bash
.venv/bin/pip install pyinstaller
.venv/bin/pyinstaller 报销凭证归集.spec
# → dist/报销凭证归集.app，双击运行
```

---

## 🛠 技术栈

| 用途 | 技术 |
|---|---|
| PDF 渲染 + 文本提取 | PyMuPDF |
| 截图/扫描件 OCR | 百度智能云文字识别 |
| 生成 PDF | reportlab |
| Web 后端 | Flask |
| 前端 | 原生 HTML / CSS / JS（无框架） |
| 桌面窗口 | pywebview（macOS WebKit） |
| 打包 | PyInstaller |

零外部服务：除了百度 OCR（走你自己的 key），所有处理在本地完成。

---

## 📁 项目结构

```
baoxiao-ocr/
├── core/                # 核心引擎
│   ├── models.py        # Receipt / Order 数据模型
│   ├── extractor.py     # 扫描+提取（XML/PDF文本/百度OCR）+ reparse
│   ├── baidu_ocr.py     # 百度OCR封装（读 ~/.claude/config/baidu_ocr.json）
│   ├── classifier.py    # 按发票号+金额归订单
│   └── exporter.py      # reportlab 生成带目录页眉的PDF
├── web/
│   ├── app.py           # Flask后端（scan/add/move/reidentify/export/history...）
│   └── templates/index.html  # 单文件前端
├── desktop.py           # pywebview 桌面窗口
├── cli.py               # 命令行入口
├── build.sh             # PyInstaller 打包脚本
├── 报销凭证归集.spec     # PyInstaller 配置
└── requirements.txt
```

---

## 🔒 隐私

- 识别全程在本地，PDF/图片不上传到任何第三方（百度 OCR 只把图片发给百度，走你自己的 key）
- 历史记录、配置存在 `~/.baoxiao-ocr/` 和 `~/.claude/config/`，不进仓库

---

## 📄 许可证

MIT License — 可自由使用、修改、分发。
