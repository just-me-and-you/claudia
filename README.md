<div align="center">
  <img src="./icons/owl_book.png" width="96" height="96" alt="Claudia Icon" />
  <h1>Claudia</h1>
  <p><strong>专为 Windows 官方 Claude Desktop 打造的 Apple HIG / Liquid Glass 风格中英自动双语伴侣</strong></p>
  <p>
    <em>说中文 → 自动译成自然英文发给 Claude → 自动抓取英文回复并双语对照展示</em>
  </p>
  <p>
    <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square" alt="Windows" />
    <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square" alt="Python" />
    <img src="https://img.shields.io/badge/UI-Apple%20HIG%20%2F%20Liquid%20Glass-1D1D1F?style=flat-square" alt="Apple HIG" />
    <img src="https://img.shields.io/badge/License-MIT-34C759?style=flat-square" alt="MIT License" />
  </p>
</div>

---

## 界面预览

| 浅色模式 · 双栏同步（Light） | 深色模式 · 双栏同步（Dark） |
| :---: | :---: |
| ![Claudia Light Mode](./docs/preview-light.png) | ![Claudia Dark Mode](./docs/preview-dark.png) |

---

## 核心特性

- **原生配合官方 Claude Desktop（含微软商店 MSIX 版）**
  - 基于 Windows UI Automation 与低级键盘钩子工作，**零修改、零注入官方程序文件**，100% 保留本地 MCP、Cowork、Claude Code 标签页与原有登录态。
- **全场景回车自动中译英**
  - 在官方 **主聊天框**、**侧边栏聊天**、以及 **划词注释浮层** 中输入中文，按 `Enter` 自动翻译为英文并提交（`Shift+Enter` 正常换行，自动识别中文输入法候选框避免误触，纯英文直发）。
  - 精准锁定焦点所在面板，绝不串发；完整保留 `Excerpt` 引用卡片、`@` 芯片、代码块与行内代码。
- **侧边栏自动联动双栏模式**
  - 当你在官方 Claude 打开「侧边栏聊天」时，Claudia 会自动展开独立的 **「侧边栏翻译」** 分栏（支持拖拽调整左右宽度）；关闭官方侧边栏时自动收起回到紧凑单栏。
- **回复自动抓取 + 剪贴板 Markdown 双重捕获**
  - Claude 输出结束后自动抓取对应分栏的新回复并呈现在伴侣中；点击官方回复自带的 **「复制」** 按钮还能立刻以完整 Markdown 与 macOS 暗色代码卡片渲染。
- **默认免费 + 多翻译引擎自由切换**
  - 默认内置免配置 **Google 免费翻译**，开箱即用；
  - 设置面板支持一键切换 **DeepSeek / OpenAI / Google Gemini / DeepL / 自定义 OpenAI 兼容 API**（硅基流动、OpenRouter、本地 Ollama 等），自动识别 Windows 系统代理（Clash / v2rayN 等）。
- **Apple HIG / Liquid Glass 视觉打磨**
  - 参考 [dickwu/apple-design-skill](https://github.com/dickwu/apple-design-skill) 设计规范，采用毛玻璃悬浮工具栏、Apple 语义色系、Win11 原生圆角与深浅色标题栏同步、SF 风格矢量图标与 iOS/macOS 分组设置抽屉。
  - **每日轮换猫头鹰图标**：启动与每日零点自动在「看书猫头鹰」与「敲电脑猫头鹰」之间轮换，同步更新任务栏与桌面快捷方式图标。

---

## 快速开始

### 方式一：下载免安装便携版（推荐普通用户）
1. 前往本仓库右侧 **Releases** 页面下载最新的 `Claudia-vX.Y.Z-win-x64.zip`；
2. 解压到任意文件夹，直接双击 **`Claudia.exe`** 即可运行（无需安装 Python）。

### 方式二：从源码运行（推荐开发者）
需要 **Windows 10/11** 与 **Python 3.10+**（Anaconda / 官方 Python 均可）：

```bash
git clone <你的仓库地址>
cd claudia-apple-ui
pip install -r requirements.txt
```

然后双击根目录的 **`启动Claudia.bat`**（无黑框启动），或命令行运行：

```bash
python app/main.py
```

> 可选：右键用 PowerShell 运行 `创建桌面快捷方式.ps1`，即可在桌面生成带每日轮换猫头鹰图标的 `Claudia (Apple版)` 快捷方式。

---

## 快捷键一览

| 快捷键 | 说明 |
| --- | --- |
| `Enter` | 在官方 Claude 主栏 / 侧栏 / 划词注释框内输入中文后自动译英提交（`Shift+Enter` 换行） |
| `Alt + Enter` | 强制将当前焦点输入框中文译英发送 |
| `Alt + T` | 仅将当前焦点输入框中文译为英文预览（不发送，检查后再按 `Enter` 发送） |
| `Alt + Shift + T` | 全局一键开启 / 暂停 Claudia |
| `Alt + Shift + C` | 立即翻译当前系统剪贴板文本 |

---

## 支持的翻译引擎

| 引擎 | 说明 | 是否需要 API Key |
| --- | --- | :---: |
| **Google 免费翻译** | 默认内置，开箱即用 | 否 |
| **DeepSeek API** | `deepseek-chat`，技术语境极佳、性价比高 | 是 |
| **OpenAI API** | 默认 `gpt-4o-mini`，可自定义模型 | 是 |
| **Google Gemini API** | 默认 `gemini-2.5-flash` | 是 |
| **DeepL API** | 自动识别 Free (`:fx`) 与 Pro 端点 | 是 |
| **自定义 OpenAI 兼容** | 支持硅基流动、OpenRouter、智谱、Ollama 等 | 可选 |

---

## 隐私与缓存说明

- 翻译结果与对话卡片**仅缓存在内存中**，关闭软件即清空，不会把聊天记录写入磁盘；
- 仅在本地保存 `config.json`（已列入 `.gitignore`，不会随代码上传）。

---

## 本地构建 EXE / 自动发布到 GitHub Releases

### 使用 GitHub Actions 自动构建发布（推荐）
本仓库已内置 [`.github/workflows/release.yml`](./.github/workflows/release.yml)。推送版本标签即可自动在云端 Windows 环境编译 `Claudia.exe` 并发布到 **Releases**：

```bash
git tag v1.0.0
git push origin v1.0.0
```

### 本地手动打包 EXE
```bash
pip install pyinstaller
python scripts/build-exe.py
```
打包产物将输出至 `release/Claudia-v1.0.0-win-x64.zip`。

---

## 致谢与许可

- UI 设计参考了开源项目 [dickwu/apple-design-skill](https://github.com/dickwu/apple-design-skill) 的 Apple Human Interface Guidelines 规范。
- 本项目基于 [MIT License](./LICENSE) 开源。
