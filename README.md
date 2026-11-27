# AutoCut AI

AutoCut AI 是一个本地优先的 AI 辅助视频剪辑工作站。它使用 FFmpeg/ffprobe 执行真实媒体处理，使用可恢复的 SQLite 任务队列保存项目，并通过 MCP、CLI 和 PySide6 桌面界面提供统一入口。

## 快速开始

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,speech,jianying]"
.\.venv\Scripts\python.exe -m autocut.desktop
```

命令行示例：

```powershell
.\.venv\Scripts\autocut.exe system-info
.\.venv\Scripts\autocut.exe create-project "我的短片"
.\.venv\Scripts\autocut.exe check-jianying
```

## MCP / Codex

```powershell
.\.venv\Scripts\python.exe scripts\configure_codex.py
```

脚本会检测实际 Codex 根目录、备份既有 Skill 并注册本地 stdio MCP。服务默认不监听公网端口。API key 使用环境变量，不写入配置文件。

## 能力边界

当前已实测：素材扫描、FFmpeg 场景/黑屏/静音分析、规则剪辑计划、可取消任务、字幕/配乐/基础调色、硬件编码探测、成片完整解码和独立质检。剪映 11.8.6 的检测和独立明文草稿生成已实现，但原生草稿打开、保存和导出仍需本机人工 round-trip 验证；不会伪称全部剪映功能兼容。

详细证据见 [环境审计](docs/ENVIRONMENT_REPORT.md)、[开源研究](docs/OPEN_SOURCE_RESEARCH.md)、[架构](docs/ARCHITECTURE.md)、[测试报告](docs/TEST_REPORT.md) 和 [已知限制](docs/KNOWN_LIMITATIONS.md)。

## 许可证

Apache-2.0。FFmpeg、Qt/PySide6、Whisper 模型和剪映资源遵循各自许可与分发条款。
