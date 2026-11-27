# AutoCut AI 开源项目研究

审计日期：2026-11-27（Asia/Shanghai）。研究基于官方仓库的 README、许可证、依赖清单和实际源码，不把社区报告或 JSON 单元测试等同于本机桌面兼容性。本文不包含第三方软件的授权令牌、账号配置或用户工程内容。

## 结论与实际选型

1. 核心采用 Python 3.13、独立时间线数据模型和 FFmpeg 子进程；桌面采用 PySide6 原生 Qt 控件；MCP 采用官方 Python SDK 的本地 stdio 服务。耗时处理与 UI 线程分离。
2. 素材扫描、镜头/黑场/静音检测和导出先依赖现有 FFmpeg/ffprobe。场景变化只是候选切点，不能冒充故事理解。ASR 使用可选 faster-whisper，本地小模型可在无云端 API 的情况下工作。
3. 剪映适配必须按本机 11.8.6 的实际读写与打开测试建立能力矩阵。`pyJianYingDraft` 可复用明文工程生成，但其 UI 导出控制器源码明确限定剪映 6 及以下。禁止直接套用旧版导出自动化。
4. CapCut 国际版和剪映国内版不是同一兼容目标。新版本存在加密、`draft_info.json` / `draft_content.json` 主副本差异和嵌套 `Timelines/`；必须逐文件检测，不得仅凭文件扩展名判断。
5. 本机不存在可直接使用的视频语义模型时，UI、MCP 和报告应明确区分规则规划与模型语义规划。Qwen3-VL 等作为后续可选插件；不自动下载大型模型，不宣称已具备人物身份/故事理解。
6. 首版不捆绑 FFmpeg：优先检测并调用系统已有可执行文件。打包 PySide6 时保留 LGPL 文本、版权信息和可替换动态库；发布前审计实际 wheel 与打包结果。

## 剪映 / CapCut 工具

| 项目 | 许可证与审查版本 | 已检查源码及能力 | 采用方式与边界 |
| --- | --- | --- | --- |
| [GuanYixuan/pyJianYingDraft](https://github.com/GuanYixuan/pyJianYingDraft) | Apache-2.0；默认分支提交 `1e228479dda361e312e85f6037002346cf6dca9a`，2026-10-14 | `setup.py` 为 0.3.1，依赖 pymediainfo、imageio、Windows uiautomation；`draft_folder.py` 创建/复制模板；`script_file.py` 导出视频/音频/文本轨道；`video_segment.py`、`keyframe.py` 与 metadata 包提供关键帧及效果字段；`draft_content_loader.py` 支持显式后备读取器。 | 可选适配器依赖，保留 Apache 通知。仅支持可读明文或新生成工程；库内 `allow_replace=True` 会删除目录，AutoCut 不开放该选项。`jianying_controller.py:export_draft` 文档明确“目前仅支持剪映6及以下”，不作为 11.8.6 已支持证据。 |
| [pcwikiacademy/capcut-agent-skill](https://github.com/pcwikiacademy/capcut-agent-skill) | MIT；`4a2ee84c7ebbd494842a01399d7aed76a3cc0e6c`，2026-11-16 | 实际读取 `skills/capcut-timeline/scripts/lib/draft.ts`、`spec.ts`。TypeScript 工具通过 ffprobe 生成视频/音频轨道；备份 `draft_content.json.orig`，同步主文件及按 id 推导的嵌套副本；遇到非明文立即报错。 | 学习 Skill 的操作约束和可重复构建方式，不安装为本机剪映适配器。README 的 CapCut 9.4 经验不等于剪映 11.8.6。其 `writeFileSync` 直接写和只检查 CapCut 进程的方式需要更严格的原子写/进程检测。 |
| [renezander030/capcut-cli](https://github.com/renezander030/capcut-cli) | MIT；package 0.37.1；`cc6367d71132bbbe0b6c05d8a1407e88cef51419`，2026-11-24 | 实际检查 `package.json`、`docs/version-support.md`、`src/app-versions.ts` 及测试文件目录。Node >=18；无运行时 npm 依赖。具有版本漂移记录、原子写、并发修改检查、备份、语音/字幕/场景/FFmpeg 渲染和大量 fixture 测试。 | 优先借鉴版本门禁与诊断，不默认执行其修改命令。其文档明确区分 fixture、社区报告和桌面 round-trip；默认拒绝剪映 >=6 的写操作，不能用 `--force-write` 掩盖未知兼容性。 |
| [JmsLdrn/capcut-mcp](https://github.com/JmsLdrn/capcut-mcp) | MIT；0.1.0；`50beafd593694b99cb1f47110979ffa73b60a55f`，2026-08-06 | 实际检查 `src/server.js`、`src/core.js`、package 与 LICENSE。stdio MCP 支持草稿列表、轨道/素材增删移切、文本模板、验证与保存；保存前检查 `.locked`/CapCut 进程并写 `.mcpbak`。 | 证明 MCP 可包装真实草稿业务，但不是桌面导出接口。源码只解析 `draft_content.json`，默认路径指向 CapCut，probe 错误会使用假定时长/分辨率，`execSync` 拼接文件路径且清空 `local_material_id`。不直接复用该执行路径，AutoCut 使用参数数组、真实失败和路径校验。 |

### 当前草稿格式证据

- `capcut-cli/docs/version-support.md` 的剪映 9.0.0 Windows fixture 同时出现明文 `draft_info.json` 和被桌面改写的加密副本；这只是特定版本/储存形状证据。
- 同文档的剪映 11.4 macOS / 11.8 macOS 新建明文工程可打开记录属于社区报告，不能外推为本机 Windows 11.8.6 已验证。上游也没有声称可解密任意现有 11.x 草稿。
- `pyJianYingDraft` 的后备 loader 是调用接口，不是已实现的通用解密器。AutoCut 不绕过剪映内置接口的授权检查。
- 效果 metadata 的资源 ID、素材版权、会员权限与当前安装版本相关。只能标记“可写字段”“资源存在”“桌面实测”各自独立的状态，不能把枚举存在当作原生效果可用。

### 功能覆盖对照（上游代码能力，并非本机验收）

| 能力 | pyJianYingDraft | CapCut Agent Skill | CapCutCLI | CapCut MCP |
| --- | --- | --- | --- | --- |
| 读取/生成草稿 | 明文读取、模板复制、新建 JSON | 依赖真实空白模板 | 明文创建/模板/版本门禁 | 依赖真实模板 |
| 视频/音频/图片轨道、片段位置/时间 | 有 | 有 | 有 | 有 |
| 字幕/文字 | 有，含 SRT | 明确不支持 | 有，含字幕检查 | 有，要求文字模板 |
| 关键帧/转场/滤镜/特效 | 有字段与枚举，关键帧目前线性插值 | 明确不支持 | 有命令与 fixture 测试，版本敏感 | 无专门工具，raw patch 不作为支持 |
| 桌面导入/预览/保存 | 工程写入；专用导出 UIA | 文件写入，需关闭桌面 | 文件写入与部分平台导出 | 文件写入，需关闭桌面 |
| 原生剪映导出 | UIA 源码限定 <=6 | 无 | 不能据 CLI 存在声称本机支持 | 无 |
| Codex MCP | 库本身无 MCP | Skill/CLI，非 MCP | CLI 与服务接口，需客户端集成 | stdio MCP 实现 |
| 本机 Windows 剪映 11.8.6 | 未验证 | 不适用其 CapCut9.4 测试 | 默认版本门禁拒绝写 | 无版本兼容证据 |

## 分析、识别与模型

| 项目 | 许可证 / 活跃度（检查日） | 实际源码检查 | 采用与限制 |
| --- | --- | --- | --- |
| [FFmpeg](https://github.com/FFmpeg/FFmpeg) / [官方文档](https://ffmpeg.org/documentation.html) | LGPL-2.1-or-later 为基本配置；启用 GPL 组件后受 GPL 条款约束；必须看实际 `-buildconf` 与 `-L` | 官方滤镜文档及 `libavfilter` 的 blackdetect、silencedetect、scene 选择、loudnorm、subtitles 等实现路径；支持独立 ffprobe 元数据。 | 生产核心采用已安装版本，所有调用用参数数组，不用 shell 拼接。NVENC/QSV/AMF 是否能编码必须短片实测，不能只看 encoder 列表。滤镜不等于剪映专有特效。 |
| [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT；默认分支提交 `6cb639e70786aea42b9233006ae60eaf07190bdb`，2026-11-12；仓库 push 2026-11-25 | `faster_whisper/transcribe.py` 有 Segment/Word 时间戳、language、VAD；`audio.py` 通过 PyAV 解码；依赖 CTranslate2、tokenizers、numpy、av 等。 | 可选安装，默认 CPU int8 或经验证的 GPU 后端。模型首次下载显式提示，断网/缺模型报依赖错误。中文/英语及时间戳须用真实语音验收；ASR 不等于说话人分离或翻译。 |
| [Breakthrough/PySceneDetect](https://github.com/Breakthrough/PySceneDetect) | BSD-3-Clause；`facff3b7c4db4cd30ffcb7cd17a6d3262ebe2ec2`，2026-11-25 | `ContentDetector` 使用相邻帧 HSV 内容差异；`AdaptiveDetector` 以滚动均值降低摄像机运动误报。pyproject 要求 Python >=3.10、OpenCV、numpy、click、platformdirs、tqdm。 | 可选高质量镜头分割；首版 FFmpeg scene 检测可作为低依赖替代。两者都不理解重要对话、人物身份或剧情因果。 |
| [opencv/opencv](https://github.com/opencv/opencv) | 当前代码 Apache-2.0；旧版及第三方模块需逐项保留通知；仓库 push 2026-11-26 | 实际检查 LICENSE、CMake 构建依赖；Python 包用于帧采样、视觉质量、检测/追踪工具。 | 可选分析依赖。CPU OpenCV wheel 不自动获得 CUDA；安装成功不等于视频解码/GPU 可用。主体跟踪需检测器、时间一致性与失踪回退策略。 |
| [pytorch/pytorch](https://github.com/pytorch/pytorch) | 顶层为 BSD 风格多权利人许可证，GitHub SPDX 显示 NOASSERTION；仓库 push 2026-11-26 | 已阅读 LICENSE 的再分发条件、免责声明及多组件通知，不能把 API 的 NOASSERTION 当作无许可证。 | 大模型插件基础，不作为 FFmpeg/ASR 核心的强制依赖；CUDA wheel/显存需与实机匹配，保留完整第三方许可证。 |
| [pyannote/pyannote-audio](https://github.com/pyannote/pyannote-audio) | MIT 代码；仓库 push 2026-11-24；模型需单独核实许可和访问条款 | `speaker_diarization.py` 有说话人嵌入、聚类、普通/独占时间区间输出；pyproject >=3.11，torch/torchaudio >=2.8、torchcodec、lightning、pyannote 系列，依赖较重。 | 后续可选说话人分离，不默认为已启用。Hugging Face gated 模型可能需用户接受条款/登录；不读取用户 token，不把免费代码许可等同于模型许可。 |
| [QwenLM/Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) | 代码 Apache-2.0；`96588727e44c78b25ba03ea03b8e12f7e64fd0da`，2026-01-30；具体权重另审模型卡 | `qwen-vl-utils/.../vision_process.py` 使用 torch/torchvision、PIL；视频采样默认 2 fps，限制分辨率/token/帧数，并非逐帧送大模型。 | 可选视频理解候选。将采样帧/ASR/全局索引交给模型输出可验证结构；不能靠少量帧保证无遗漏，长视频需跨段实体与事件摘要。当前未下载、未实测模型效果。 |

## Windows 自动化、桌面与 MCP

| 项目 | 许可证 | 核实能力及决定 |
| --- | --- | --- |
| [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows) | Apache-2.0；仓库 push 2026-06-02 | `setup.py` 依赖 comtypes；提供 Windows UIA 控件树、Name/ClassName/属性与操作。适合版本化选择器和状态检测；Qt/QML 自绘界面未必暴露完整控件，必须实测。无法可靠定位时返回人工接管，不使用盲点固定坐标。 |
| [Microsoft UI Automation 文档](https://learn.microsoft.com/windows/win32/winauto/entry-uiauto-win32) | Microsoft 文档；Windows 系统 API | UIA 是辅助功能框架，不是任意应用的受支持编辑 API。线程 COM 初始化、完整性级别、DPI 与控件失效需单独处理；不默认提升管理员权限。 |
| [PySide6 / Qt for Python](https://code.qt.io/cgit/pyside/pyside-setup.git/) / [许可](https://doc.qt.io/qtforpython-6/licenses.html) | LGPLv3/GPLv3 或商业许可；模块各自审查 | 使用动态链接 PySide6 Widgets 构建真实桌面 UI，长任务置于 worker。首版避开 GPL-only Qt 模块；发布包保留 LGPL、Qt/PySide 版权与第三方清单，允许用户替换适用动态库，不使用限制该权利的包装条款。 |
| [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) | MIT；`77001c96f9507be0f4d009b83210a384a5e08bda`，2026-11-05 | 官方 Python SDK 支持工具 schema、stdio 和 HTTP transport。首版使用 stdio，避免开放监听端口；工具层调用同一业务服务与路径策略，错误结构明确。MCP 测试需真实 ClientSession 的 list_tools/call_tool，不以直接 Python 调用代替协议验收。 |

## 分发合规决定

- **不捆绑 FFmpeg 起步。** 本机现成 FFmpeg 可能是 `--enable-gpl` 构建，包含 libx264/libx265 等；不能仅凭“通过子进程调用”就承诺任何二进制分发都无需合规审查。安装器先检测系统 FFmpeg，显示依赖状态和官方项目地址；不得静默附带未知来源二进制。
- 如后续分发 FFmpeg，锁定具体构建、记录 `ffmpeg -version/-buildconf/-L`、校验下载哈希、保留 LICENSE 和源码获取/构建信息，并审查编解码专利及地区适用性。`--enable-nonfree` 构建不进入发布包。
- LGPL 的 Qt/PySide 动态库、Apache/MIT/BSD 依赖需要相应的许可证和第三方通知；代码许可证不自动覆盖字体、音乐、模型权重、剪映云端资源或测试视频。
- 不把依赖缓存、完整用户环境、模型鉴权文件或剪映资源缓存上传仓库。下载的模型单独位于用户数据目录，发布包包含清单而不是私有数据。

## 实际验证状态与未解决问题

本报告完成了源码/依赖/许可证的静态研究；未执行上述第三方剪映修改命令，也未把其 README 的兼容性声明作为本机验收。

| 项目 | 研究阶段结论 | 验收责任 |
| --- | --- | --- |
| FFmpeg 本机编解码 | 环境审计与核心测试记录实际版本、短片编码及输出解码结果 | `ENVIRONMENT_REPORT.md` / `TEST_REPORT.md` |
| 剪映 11.8.6 新工程 | 必须生成独立测试草稿，在真实剪映打开、播放、保存、重开；任一步失败不标兼容 | 剪映适配器和端到端测试 |
| 剪映已有加密工程 | 不宣称可读取/修改；只保留安全检测、备份、人工接管 | 版本适配矩阵 |
| 语义剪辑 | 无本地视觉/语言模型不能宣称完整语义理解；规则时间线应清楚标注策略与依据 | Agent 能力报告 |
| 云 API / 内置 agent CLI | 仅在公开受支持且已授权接口上调用；授权失败明确展示，不逆向获取令牌或绕过授权 | 可选提供器 |
| ASR/说话人/主体跟踪 | 源码存在不代表本机可用；需要各自真实素材、模型许可与性能测试 | 分析插件测试 |

## 可复查证据入口

以上仓库路径均通过 GitHub API 读取，API 匿名速率限制后使用本机已登录 `gh` 只读查询；未打印凭据。主要入口：

- `GuanYixuan/pyJianYingDraft`: `LICENSE`、`setup.py`、`requirements.txt`、`pyJianYingDraft/draft_folder.py`、`script_file.py`、`jianying_controller.py`。
- `pcwikiacademy/capcut-agent-skill`: `LICENSE`、`skills/capcut-timeline/scripts/lib/draft.ts`、`spec.ts`。
- `renezander030/capcut-cli`: `package.json`、`docs/version-support.md`、`src/app-versions.ts`、`test/fixtures/jianying-9-0-0-windows/` 目录。
- `JmsLdrn/capcut-mcp`: `LICENSE`、`package.json`、`src/core.js`、`src/server.js`。
- 模型/分析库：各上表中的源码路径、许可证及 pyproject/setup 清单。默认分支 HEAD 和仓库 push 日期不是同一概念，本文分别标明，且不承诺日后仍为最新。
- 官方文档实际 HTTP 读取：FFmpeg `legal.html`、`ffmpeg-filters.html`；Qt for Python `licenses.html`；Microsoft Learn `entry-uiauto-win32`，均在研究日返回 HTTP 200。FFmpeg 实际读取 `libavfilter/vf_blackdetect.c`、`af_silencedetect.c`、`af_loudnorm.c`、`vf_subtitles.c`；MCP 实际读取 `src/mcp/server/stdio.py`、`src/mcp/client/stdio.py`。
