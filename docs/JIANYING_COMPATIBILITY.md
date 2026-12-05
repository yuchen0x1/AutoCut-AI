# 剪映兼容性与验证记录

检查日期：2026-11-27。以下记录区分实际观察、可选适配和未验证能力。

## 本机实际环境

- Windows 已安装剪映专业版，注册表版本和 `JianyingPro.exe` 文件版本均为 `11.8.6.14891`。
- 安装根目录为 `D:\JianyingPro`；版本目录为 `D:\JianyingPro\11.8.6.14891`。根目录和版本目录均有 `JianyingPro.exe`，适配器分别记录为 launcher 与 versioned executable。
- 当前注册表卸载项没有 `InstallLocation`，但 `DisplayIcon` 与 `UninstallString` 均指向 `D:\JianyingPro\uninst.exe`。适配器只从这些注册表声明解析安装根，不递归扫描磁盘。
- `%LOCALAPPDATA%\JianyingPro\User Data\Config\globalSetting` 的 `currentCustomDraftPath` 指向 `D:\JianyingPro Drafts`。默认 `Projects\com.lveditor.draft` 不是本机当前使用的草稿目录。
- 检查开始时两个草稿目录均没有用户草稿，只有隐藏缓存或回收站目录。没有读取账户令牌、私钥或登录数据库。
- 实际启动剪映后，通过 `HomeWindow` 焦点和 `Ctrl+N` 创建了独立空测试草稿，进入 `MainWindow`。测试草稿初始名称由剪映生成，未覆盖已有工程。
- 原生新建空草稿的 `draft_content.json` 为 1048 字节，`draft_meta_info.json` 为 2520 字节，均不能解析为 UTF-8 JSON。这里仅认定为不透明载荷，不推断具体加密算法，不尝试解密或绕过访问限制。

## 可靠接口边界

| 功能 | 当前状态 | 依据或限制 |
|---|---|---|
| 安装路径、文件版本和自定义草稿目录检测 | 已实测 | 注册表、文件版本和限定配置键 |
| 启动剪映、枚举顶层窗口 | 已实测 | Windows 进程和 UI Automation |
| 拒绝写入当前草稿根或安装目录 | 已实测 | `JIANYING_DRAFT_ROOT_PROTECTED` / `JIANYING_INSTALLATION_PROTECTED` 在创建目标前返回 |
| 通过首页创建新草稿 | 已实测 | `HomeWindow` 聚焦后 `Ctrl+N`，磁盘新草稿和 `MainWindow` 交叉验证 |
| 读取明文草稿 | 支持 | 有大小限制、结构验证；不透明格式返回明确错误 |
| 读取本机 11.8.6 原生草稿 | 不支持 | 实际生成文件不是明文 JSON；没有合法公开读取适配 |
| 使用 pyJianYingDraft 生成明文草稿 | 可选依赖 | Apache-2.0；生成成功不等于本机剪映能打开 |
| 11.8.6 打开生成草稿 | 正在验证 | 必须观察实际时间线，不能以 JSON 成功代替 |
| 原生导出与专有特效 | 未验证 | 没有对当前版本确认可用的控件契约 |
| 自动化控件定位 | 部分可用 | 顶层 UIA 窗口有稳定 AutomationId；Qt Quick 主工作区多数控件未暴露可访问子节点 |

## 原厂随附工具

`jianying-agent-cli.exe --help` 列出 `draft query-content`、`plan-patch`、`validate-patch`、`apply-patch` 等命令。只看到帮助信息不能证明能从第三方进程调用它们。空输入测试返回 `INVALID_ARGUMENT`。

`lyra-cli.exe --help` 的实际结果为 `unauthorized host process`。AutoCut 不重试伪造宿主、不提取内部令牌、不绕过此限制。

原厂 `Resources/agent_runtime_env/skills/_lib/host-capability-client.mjs` 的静态检查显示，该客户端依赖宿主注入的授权 token 和 transport，并有未配置时的阻断结果。REA 静态分析证据父记录为 `ev_96a4bacc78396469a26de2fcaa4d3af8fcea97478245369a433104ce2c918fc3`；只检查这个文件，语义覆盖不完整，不据此宣称所有内部接口能力。未复制专有实现到本项目。

## 工程安全约束

1. 既有草稿只读。任何新生成工程必须使用全新目标目录，目标存在即失败。
2. 不写剪映草稿根目录索引，不修改剪映安装文件，不覆盖原始素材。
3. 生成前校验媒体路径、片段时长与源范围；写入独立临时目录后再原子重命名。
4. 生成明文文件后创建独立备份；后续打开时允许剪映自行迁移其副本。
5. 当前版本无可靠控件或合法接口的操作返回 `MANUAL_TAKEOVER_REQUIRED`，不会冒充成功。
6. 只有在本机窗口、时间线和导出结果均有证据后，才提升对应能力的验证等级。

## 2026-11-27 适配器补丁验证

- 本机检测结果同时包含 `D:\JianyingPro\JianyingPro.exe` 与 `D:\JianyingPro\11.8.6.14891\JianyingPro.exe`，真实草稿根为 `D:\JianyingPro Drafts`。
- 只读 UIA 探测实际识别 `HomeWindow`、`AutomationId=HomeWindow`、进程路径 `D:\JianyingPro\11.8.6.14891\JianyingPro.exe`；首页没有暴露可依赖的子控件，因此未把坐标点击列为兼容能力。
- 使用真实 FFmpeg 生成的 2.5 秒视频，在独立目录 `C:\Users\18155\AppData\Local\AutoCutAI\test-evidence\jianying\20261127-140801\independent-draft` 生成明文草稿。结果包含 video 与 text 两条轨道；备份目录含 `manifest.json` 及 `draft_content.json`、`draft_meta_info.json` 的字节数与 SHA-256。
- 对 `D:\JianyingPro Drafts\autocut-forbidden-test` 的写入尝试在创建目录前以 `JIANYING_DRAFT_ROOT_PROTECTED` 拒绝，目标不存在。对现有草稿的 30 个文件逐个复核 SHA-256，调用前后全部相同。
- 该独立明文草稿尚未在剪映 11.8.6 中完成导入、播放、保存、重开和原生导出 round-trip，因此 `native_compatibility_verified` 仍为 false，版本门禁不会放行依赖原生语义的写操作。
