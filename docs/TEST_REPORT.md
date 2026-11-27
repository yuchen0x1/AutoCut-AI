# AutoCut AI 测试报告

## 自动化测试

运行命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`35 passed`。

覆盖范围包括：剪映边界安全、更新解析、插件 schema、MCP 工具表面和真实 stdio 客户端、FFmpeg 素材扫描、场景/黑屏/静音分析、分析缓存、字幕/配乐导出、完整解码、质量检查、任务取消和转录模型错误分类。

## 环境实测

- Windows 11 10.0.26300，Python 3.13.17，FFmpeg 9.1。
- NVIDIA GeForce RTX 5060 Laptop GPU；`h264_nvenc` 短样本初始化通过，渲染失败时自动回退 `libx264`。
- 剪映专业版 11.8.6.14891，安装于 `D:\JianyingPro\11.8.6.14891`，草稿根目录为 `D:\JianyingPro Drafts`。
- `lyra-cli.exe` 从外部启动返回未授权宿主错误；没有读取或复制令牌。

## 未完成验收

- 未将明文 AutoCut 草稿导入本机剪映后完成播放、保存、关闭、重开和原生导出 round-trip。
- 未验证剪映专有效果、转场、关键帧、主体跟踪、绿幕和说话人分离。
- 未下载大型视觉模型；规则 Agent 不宣称人物身份、情绪和剧情理解。
- 当前只验证源码入口和 PySide6 导入，正式安装包和真实桌面截图需在打包阶段重新验收。
