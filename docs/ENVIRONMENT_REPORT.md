# 环境审计报告

审计日期：2026-11-27，Asia/Shanghai。此报告记录开发开始时的实测基线，后续安装的项目 `.venv` 依赖应与全局 Python 基线分开核验。没有读取、输出或保存 API 密钥、GitHub 凭据、代理凭据或 Codex 配置内容。

## 1. 操作系统与硬件

| 项目 | 实际检测结果 | 判断 |
| --- | --- | --- |
| 系统 | Windows 11 专业版，64 位，10.0.26300 | 可开发和运行 Windows 桌面软件 |
| CPU | AMD Ryzen 9 8945HX，16 核、32 逻辑线程 | 适合素材预分析并行；不将 32 线程全部分配给视频解码 |
| 物理内存 | 79.22 GiB；审计时可用约 48.73 GiB | 可进行缓存和分段处理；可用量随前台软件变化 |
| NVIDIA GPU | GeForce RTX 5060 Laptop GPU，8151 MiB 显存 | 显存来自 `nvidia-smi`，不采用会截断容量的 Win32 AdapterRAM 字段 |
| AMD GPU | Radeon 610M | H.264 AMF 短编码测试成功 |
| NVIDIA 驱动 | 610.62，CUDA UMD 13.3 | 驱动可访问；不等于已安装 CUDA Toolkit 或 PyTorch CUDA |
| C: | NTFS，总 544.69 GiB，剩余约 261.57 GiB | 当前项目所在盘，余量可支持测试缓存 |
| D: | NTFS，总 208.84 GiB，剩余约 111.63 GiB | 剪映安装及草稿位于此盘 |
| E: | NTFS，总 199.15 GiB，剩余约 126.68 GiB | 可作为明确选择的导出盘 |

磁盘和空闲内存是瞬时值，导出前仍需重新检查。

## 2. 剪映基线

主线程实测发现剪映 11.8.6，安装目录 `D:\JianyingPro\11.8.6.14891`，草稿根目录 `D:\JianyingPro Drafts`。本报告不将“找到安装路径”视为草稿兼容验证；草稿字段、版本限制、UI 自动化及实际打开测试见 [剪映兼容性报告](JIANYING_COMPATIBILITY.md)。

现有工程及素材应保持只读。测试和适配必须使用独立工程，修改前保留可恢复备份。

## 3. 开发工具与视频能力

| 工具 | 实测版本/状态 |
| --- | --- |
| Python | 3.13.17，当前唯一由 `py -0p` 列出的解释器 |
| Node.js / npm | v22.23.5 / 10.9.9 |
| Git | 2.56.1.windows.1 |
| FFmpeg / ffprobe | 9.1 full build，均可执行 |
| uv | 0.13.9 |
| PowerShell | 7.6.9 Core |
| tkinter | 8.6 可导入；不作为最终专业 UI 技术选型 |
| WebView2 | 158.0.4370.33 已安装 |
| Windows UI Automation | `UIAutomationClient` 和 `UIAutomationTypes` 可加载，桌面根元素可访问 |

FFmpeg 编译包含 `libass`、`subtitles`、`whisper`、`blackdetect`、`silencedetect`、`scdet`、`loudnorm`、`chromakey`、`rubberband` 等，可承担本地字幕渲染、场景/黑场/静音预分析、响度和基础画面处理。编译包含 Whisper 滤镜不代表已有模型文件或语音识别完成。

### 编码实测

所有短测试使用 FFmpeg `testsrc2` 合成 320×180、24 fps、0.25 秒画面并输出到 `null`，不写原素材或用户工程。这仅证明编码器可初始化并处理短样本，不代表已经验证长视频、HDR、所有分辨率或成片播放。

| 编码器 | 实测退出码 | 结论 |
| --- | --- | --- |
| `libx264` | 0 | CPU H.264 回退可用 |
| `h264_nvenc` | 0 | NVIDIA H.264 硬编可用 |
| `hevc_nvenc` | 0 | NVIDIA HEVC 硬编可用 |
| `av1_nvenc` | 0 | NVIDIA AV1 硬编可用 |
| `h264_amf` | 0 | AMD H.264 硬编可用 |
| `h264_qsv` | 非零，MFX session 错误 -9 | 当前硬件/驱动不能初始化 QSV；不得默认选择 |

推荐优先 NVIDIA H.264 硬编，失败回退 CPU H.264，AMF 为可选后端。画质、色彩和实际输出有效性仍需每次导出后质检。

## 4. AI 与 Python 依赖

开发前全局 Python 仅发现 `build`、`colorama`、`packaging`、`pillow`、`pip`、`pyproject_hooks`、`setuptools`。以下包最初均不可导入：PySide6、mcp、pywinauto、psutil、pytest、PyInstaller、faster-whisper、Whisper、OpenCV、PySceneDetect、PyTorch、torch-directml、ONNX Runtime、pyannote、FastAPI、uvicorn、uiautomation。

这份初始基线不用于判断之后 `.venv` 的安装结果。项目开发采用隔离虚拟环境，并通过依赖锁定与真实导入测试更新测试报告。

### 项目虚拟环境复检

2026-11-27 01:28（Asia/Shanghai）主线程安装后，使用 `.venv\Scripts\python.exe` 实际逐个导入以下模块成功，版本读取自该解释器的包元数据：

| 依赖 | 已导入版本 |
| --- | --- |
| PySide6 | 6.12.0 |
| MCP SDK | 1.30.0 |
| pywinauto | 0.6.9 |
| psutil | 7.2.2 |
| pytest | 9.2.0 |
| PyInstaller | 6.22.3 |
| faster-whisper | 1.2.1 |
| ONNX Runtime | 1.32.0 |
| uiautomation | 2.0.29 |

此结果证明当前解释器可加载依赖，不代表模型已下载、ASR 已生成正确字幕、安装包已制作或剪映控件已成功操作。

| 能力 | 检测与限制 |
| --- | --- |
| CUDA | `nvidia-smi` 可访问驱动，`nvcc` 未在 PATH 检出；未运行 PyTorch CUDA 推理 |
| DirectML | 系统 `DirectML.dll` 存在，版本 1.15.6；无推理运行时包，未执行模型推理 |
| Ollama | 已安装启动器；配置指向的模型根目录存在，但 manifests 文件数为 0；审计时无 11434 监听服务 |
| 本地模型缓存 | 默认 Hugging Face hub 和 Whisper 缓存目录未发现；未扫描整盘，因此不能排除其他目录存在模型 |
| 云端模型 | 本进程未发现常见模型 API 密钥环境变量名；不读取其他应用配置或凭据库推断可用密钥 |
| 代理 | 代理环境变量名存在；值及凭据未读取、未记录 |

语音识别应作为可安装模型能力：优先测试支持本机 Python 的 `faster-whisper`/CTranslate2 CPU 路线，CUDA 依赖验证后启用 GPU；也可研究 FFmpeg Whisper 滤镜的独立模型方案。视觉语义、说话人分离、主体跟踪及高质量人声分离需要额外模型和真实质量评估，当前不能声称已具备。

## 5. Codex、MCP 与本地服务

- 当前会话可调用文件系统命令、补丁、并行子代理、浏览器和逆向工具。工具可用不等于 AutoCut MCP 已注册，需通过实际客户端调用单独验收。
- 检测到默认 Codex 根目录下的 `config.toml` 文件；只检查存在性，没有读取内容或更改配置。
- 当前可见本地 skills：`browser-skill`、`reverse-engineer-anything`。AutoCut Skill 必须另外开发与安装。
- Python 能绑定临时 `127.0.0.1` TCP 端口，验证后已关闭 socket。可实现本地服务；默认 MCP 使用 stdio 可减少网络暴露。
- 配置脚本必须优先探测 `CODEX_HOME`，再使用用户目录默认值，并在更改前备份，不假定固定路径。
- 仅本机访问、令牌/授权检查、路径边界、取消和超时需在业务服务层实施；环境可监听不代表这些机制已完成。

## 6. 网络与依赖来源

审计时 GitHub 网站、raw.githubusercontent.com 和 PyPI HEAD 请求返回 200。GitHub 公共 API 未认证请求返回 403 且限流剩余 0，因此不能把该响应误报为无网络连接。认证 API、Git 操作应独立检查，且不输出 Windows 凭据内容。

## 7. 最佳实现路线与依赖分级

1. 使用 Python 3.13 独立 `.venv`，FFmpeg/ffprobe 处理媒体，SQLite/JSON 原子保存项目和任务状态，避免先安装体积较大的整套深度学习环境。
2. PySide6 构建原生 Windows 桌面工作站。MCP 使用官方 Python SDK 与 stdio，核心业务保持独立，CLI、UI、MCP 共用同一服务。
3. 素材基础分析先使用 FFmpeg 场景、黑场、静音和元数据能力；按需启用语音识别和视觉模型，缓存键包含素材内容身份、算法版本与配置。
4. 剪映使用本机版本探测和安全适配，工程编辑与 FFmpeg 时间线分离。UIA 只补足必要原生操作；不能确认的控件或专有效果交给明确的人工接管。
5. 初始建议同时进行 2 个低成本分析任务，GPU 导出与大模型推理各最多 1 个；这是保守资源策略，不是性能基准结果。后续按显存、内存和实际测量调整。

最小开发依赖 PySide6、MCP SDK、pywinauto、psutil、pytest、PyInstaller 已在 `.venv` 安装并通过上表的真实导入检查。业务与打包能力仍以各自功能测试为准。

可选、按功能安装：faster-whisper/模型、OpenCV、PySceneDetect；PyTorch、pyannote、ONNX/DirectML 等只在功能需要且兼容性通过验证后启用。无需为了 CPU/FFmpeg 闭环强制安装 CUDA Toolkit 或其他无关软件。

## 8. 复检

只输出 JSON，不持久化凭据或系统配置：

```powershell
pwsh -File .\scripts\audit_environment.ps1 -TestEncoders -TestNetwork
pwsh -File .\scripts\audit_environment.ps1 -PythonExecutable .\.venv\Scripts\python.exe
```

脚本不会启动 Ollama，不读 Codex 配置内容，不遍历用户素材。编码测试仅写 `null` 输出；网络检测只对明确的公共依赖来源发送 HEAD 请求。DirectML 仍标记为未推理测试。

复检脚本已实际执行两次：全局解释器带 `-TestEncoders -TestNetwork`，项目 `.venv` 解释器不带可选测试；均正常退出并输出可解析 JSON。`python_capabilities.modules` 是模块可发现性探测，真实导入验证另见上表。
