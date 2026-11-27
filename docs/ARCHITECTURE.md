# AutoCut AI 架构

日期：2026-11-27。环境与开源审查先于业务实现；依据见 ENVIRONMENT_REPORT.md、OPEN_SOURCE_RESEARCH.md。首个里程碑是可验证的本地闭环，未通过桌面测试的剪映能力绝不标记为已兼容。

## 技术栈和模块

- `autocut/desktop.py`：PySide6 Widgets 原生窗口、Qt Multimedia 预览、真实项目与任务、可编辑时间线。
- `autocut/service.py`：UI、CLI、MCP 共用的业务门面；项目写入、模型、导出与适配边界在这里统一。
- `autocut/store.py`：SQLite WAL 保存项目、版本、设置和任务；乐观版本锁、事务和历史恢复。
- `autocut/tasks.py`：持久化队列、限流 worker、协作暂停/恢复、取消和中断恢复；不在 UI 线程执行视频任务。
- `autocut/agent.py`：离线意图解析、基于分析证据的时间线；可选择用户配置的 OpenAI-compatible 本地/远程语言模型。未配置模型时明确报告规则模式。
- `autocut/media.py`、`transcription.py`：ffprobe、FFmpeg 低成本分析、faster-whisper 时间戳和分析缓存；原始文件只读。
- `autocut/render.py`：统一时间线验证、分段标准化、音视频合成、字幕、配乐、基础调色、导出和独立质检。
- `autocut/jianying.py`：本机版本/目录检测、受限草稿读取、新工程生成、UI 状态和人工接管。与 FFmpeg 引擎隔离。
- `autocut/mcp_server.py`：官方 MCP SDK stdio 工具；没有默认监听端口，不将任意 shell 命令暴露为工具。
- `autocut/updates.py`：GitHub HTTPS 发布查询、版本比较与发行页；不静默执行下载文件。
- `plugins/*.json`：受 schema 约束的数据策略，不自动执行第三方 Python/JS。
- `skills/autocut-ai/`、`scripts/configure_codex.py`：Codex 工作流和检测实际配置路径的安装器。

## 数据模型与时间单位

所有内部时间为秒（有限数），只有剪映适配层转换成微秒。`duration` 是片段的**源素材时长**，输出时长是 `duration / speed`。片段显式保存目标 `start`；首版主视频轨道要求连续不重叠。多音轨/字幕独立于主视频轨道，未知轨道能力直接报错。

```json
{
  "id": "uuid",
  "name": "项目名称",
  "revision": 1,
  "media": [{"id": "fingerprint", "path": "absolute path", "kind": "video", "duration": 10, "width": 1920, "height": 1080, "has_audio": true}],
  "analysis": {},
  "timeline": {
    "width": 1920, "height": 1080, "fps": 30,
    "clips": [{"id": "uuid", "media_id": "fingerprint", "source_start": 0, "duration": 5, "start": 0, "speed": 1, "volume": 1}],
    "subtitles": [{"start": 0, "end": 2, "text": "来自真实转录或用户输入"}],
    "music": [], "effects": []
  },
  "plan": {"mode": "offline-rules", "summary": "依据", "warnings": []}
}
```

## 可恢复执行

任务保存输入、状态、进度、结果与错误。进程退出后遗留任务变为 interrupted，用户可重试；已完成分析由内容身份/算法版本缓存复用。导出失败或取消只清理任务自有临时文件，不能删除或覆盖源素材。首次启动不自动重复未完成的外部 UI 操作。不同进程通过 SQLite 状态交换取消请求，项目保存时检测 revision 冲突。

暂停是协作暂停：在引擎进度检查点等待；正在执行且未返回的系统调用不会被不安全地强行冻结。取消会终止本任务创建的 FFmpeg 子进程，既有剪映进程不终止。

## 安全与模型边界

- 默认 stdio MCP，只由启动它的本地进程访问。不会自动注册公网 HTTP 服务。
- 导出和新工程必须明确目的路径，拒绝覆盖、源文件覆盖、路径越界与不安全名称。项目修改自动产生历史版本。
- API key 只从用户指定的环境变量读取，不保存到项目/设置/日志，不扫描其他软件凭据。
- 远程 AI 仅在明确配置后发送结构化分析摘要；不默认上传原视频。图像理解需用户选择可用提供器并明确启用。
- 缺少模型、版本不兼容、加密草稿、UI 控件不可访问均返回明确错误/人工接管，不返回伪成功。
- 规则模式可解析时长/比例/节奏、使用场景/静音/黑场和真实语音索引；不能替代人物身份、情绪或故事语义模型。

## 验收界限

测试分为单元、合成真实媒体、MCP 协议、原生桌面和本机剪映 round-trip。每项独立记录证据；生成 JSON、FFmpeg 返回 0、窗口启动分别不等于工程兼容、成片合格和可用 UI。完整愿景中的说话人分离、智能主体跟踪、绿幕之外的人物抠像、剪映专有效果、任意长视频故事理解等仍需专门实现与素材验收。

