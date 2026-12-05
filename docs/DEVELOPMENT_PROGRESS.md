# AutoCut AI 开发进度

日期：2026-11-27（Asia/Shanghai）

## 已完成

- 环境审计和开源研究报告，包含本机 Windows、GPU、FFmpeg、Python 依赖和剪映 11.8.6 证据。
- 本地媒体索引：视频、音频、图片的 ffprobe 元数据读取和内容指纹缓存。
- FFmpeg 预分析：镜头候选、黑屏、静音、音量峰值和可取消子进程。
- 规则 Agent：自然语言中的时长、比例、平台、风格、节奏和字幕意图解析；计划带证据和限制说明。
- SQLite 项目、修订、任务、设置和事件存储；任务支持排队、进度、暂停、继续、取消、重试和进程中断恢复。
- FFmpeg 时间线导出：片段、速度、淡入淡出、字幕、配乐、基础调色、NVENC 自动探测和 CPU 回退。
- 独立质检：完整解码、尺寸、时长、黑屏、静音、音频峰值和字幕时间范围。
- 剪映检测：注册表、`D:\JianyingPro`、版本目录和自定义草稿目录；明文草稿生成/读取隔离于原生草稿。
- MCP stdio、CLI 和 PySide6 原生桌面入口共用同一个业务服务。
- GitHub Release 只读更新检查和 Codex Skill 安装脚本。

## 实测验证

- `.venv\Scripts\python.exe -m pytest -q`：63 passed（构建脚本的两项版本门禁用例需要 PowerShell 允许执行脚本）。
- FFmpeg 真实合成素材：场景、黑屏、静音、缓存、字幕、配乐、导出完整解码和取消测试通过。
- CLI `system-info` 实测返回 RTX/FFmpeg/剪映 11.8.6 运行时信息。
- MCP 官方 `ClientSession` stdio list/call 测试通过。
- 剪映官方 `jianying-agent-cli.exe` 帮助和权限边界已审计；外部 `lyra-cli.exe` 返回 `unauthorized host process`，未绕过宿主授权。
- 剪映适配器已验证安装根/版本目录双 exe、嵌套原生草稿只读索引、草稿根与安装目录写保护、版本门禁和带 SHA-256 的备份清单。

## 当前阶段

当前版本是可运行的本地闭环预览版 `0.1.0`。Windows 安装包、签名和本机剪映打开并保存 AutoCut 生成草稿仍需独立发布验收，不能以 JSON 生成成功代替原生兼容性。
