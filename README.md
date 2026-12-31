<div align="center">

# 歪的高速神言

**CSP 流畅预览器** · 真实大型 CSP 动画工程的本地高速低画质预览

为什么是歪酱 · DeepSeek 与 Gemini

</div>

> **本仓库不包含任何 `.clip` 工程、测试文件、测试帧、截图或渲染缓存。**
> 请使用你自己的作品文件；源工程始终只读，不会被改写。

## 这是什么

「歪的高速神言」是一个面向 Windows 的本地 CSP 动画预览器。它读取 `.clip` 中的时间线、图层、Cel、关键帧、2D 摄像机和已支持的图层效果，以低画质代理快速渲染每一帧，并在独立应用窗口中播放。

名字致敬《Fate/Grand Order》的固有技能「高速神言」（High-Speed Divine Words）；“歪的”是这个项目自己加的前缀。

## 功能

- **只读打开 `.clip`**：渲染帧只写入工具自己的 `out/` 缓存目录。
- **快速低画质代理**：按输出档位读取降采样纹理；支持跨帧纹理缓存、重复 FrameState 去重。
- **多档真实清晰度**：默认「自动流畅」保持最快；可切「清晰 (2×)」或「高清」让后端真正以更高分辨率渲染。不同档位缓存隔离，切换时取消旧渲染；超大画布（≥4096px）的「高清」自动封顶为 1/2、并发降至 2，避免误开原画导致内存溢出。实际档位/比例/输出尺寸显示在 HUD。
- **四语言界面与教程**：**简体中文（默认）/ 日本語 / English / Français**；顶栏选择后写入 `localStorage` 记忆，首次始终默认中文。切换语言实时刷新界面、HUD、清晰度提示、教程与支持弹窗，不中断播放或渲染。
- **拖入 `.clip` 直接预览**：把 `.clip` 从资源管理器拖进预览窗口即可；先按文件名、大小、修改时间匹配播放器/CSP 历史中的原路径，命中就直接打开原文件（保留 Ctrl+S 自动刷新、不复制大文件）；没命中时通过本机回环流式导入工具自有 `out/preview-drops/` 只读副本，1 GiB 上限、自动清理且不污染最近历史。非 `.clip` 或空文件会拒绝并提示。
- **同步 CSP 最近打开**：只读 `%APPDATA%\CELSYSUserData\CELSYS\CLIPStudioPaint*\RecentFiles\recentfiles` SQLite 的 `recentfilescanvas`，不改数据库、不创建 WAL/SHM；按下拉「播放器最近打开 / CSP 最近打开」分组展示并去重，CSP 最近记录变化后自动刷新，不要求 CSP 正在运行。
- **内置使用教程**：点击顶栏「? 使用教程」查看 7 步图文指南（不自动弹窗）；完整文档：[简体中文](docs/TUTORIAL.md) · [日本語](docs/TUTORIAL.ja.md) · [English](docs/TUTORIAL.en.md) · [Français](docs/TUTORIAL.fr.md)。
- **保留动画正确性**：
  - 关键帧图层、文件夹关键帧变换、彩色图层；
  - 赛璐珞切换、隐藏层与退场时间边界；
  - 2D 摄影机、摄影机旋转与移动；
  - `EffectEdge` 描边等已支持的图层效果；
  - 摄影框白边处理（为源视口补齐被摄影机移动露出的边缘）。
- **多时间轴与矢量层**：多时间轴工程的 CSP `main_id`（如 3、4）会正确映射为 cspf 的 1 起始顺序号；`--fast` 摄影框路径支持矢量图层，按画布尺寸绘制后放入视口，不再把矢量层误判为不支持。
- **性能**：单进程描边代理缓存；桌面服务最多将帧区间分片交给 6 个渲染进程再按顺序合并。
- **界面**：鼠标左键直接拖动画面即可平移（无需按空格，播放中也能拖动）；滚轮以鼠标位置为中心缩放；双击恢复 100%；空格播放/暂停（点过底部进度条后仍可直接按空格）；左右键逐帧；Home/End 首尾；帧号从 1 开始。关闭「循环」时播放到末帧自动暂停，再按播放会从第 1 帧重新开始。
- **监听保存**：在 CSP 中 Ctrl+S 保存后自动重新读取并刷新。
- **可选支持作者**：顶栏「♥ 支持作者」才会打开弹窗，含微信赞赏码、支付宝收款码、作者的 GitHub 主页与推荐工具「歪的魔幻轮盘」；不自动弹、不影响播放、不支持也不影响任何功能。
- **便携包文件选择框修复**：Windows 原生 `GetOpenFileNameW` 通过临时独立子进程调用，不依赖官方嵌入式 Python 缺少的 tkinter；Win32 失败时回退 PowerShell 系统文件框，仍可直接粘贴路径。
- **诊断日志与定位**：顶栏「导出日志」直接保存到 `Downloads\WaiGodspeedLogs\wai-preview-log-时间.txt`（不可写时回退工具 `out\logs\`），不重复触发浏览器下载；保存后自动在资源管理器打开所在文件夹并选中文件，Toast 显示完整保存路径并提供「打开日志位置」重试按钮。日志含系统/Python/cspf/浏览器和最近渲染事件，只写运行时诊断，不含 `.clip` 画作或图层像素；含本机路径与文件名，分享前请自行检查。
- **后台不会因窗口闲置/加载帧而误退出**：桌面窗口最小化、被 CSP 遮挡时 Chrome 会节流心跳定时器，加载大工程解码也可能延迟响应；只有窗口明确关闭才结束本地服务，不再出现窗口还开着但「打开 .clip」/拖入无响应的孤立页面。若后台真的被外部结束，点击或拖入会明确提示重新启动预览器，不再显示英文 `Failed to fetch`。

## 本机实测

以下是开发机上的实测数字，仅供性能量级参考，不代表所有工程或所有机器：

| 场景 | 结果 |
|---|---:|
| 真实大型 7546×11786、75 帧工程，低画质单进程（完整正确版 → Gemini 最终补丁） | 约 100.5 秒 → **8.13 秒** |
| 同一工程，桌面服务 6 进程 | **5.59 秒全部 75 帧就绪** |
| 全部动画图层/相机位置逐帧改变的 75 帧压力测试 | 单进程 27.06 秒（本地描边缓存版）；6 进程 8.62 秒 |
| 每帧绕输出框中心旋转 ±60° 的摄影机压力测试 | 75/75 帧唯一，无报错或空帧 |

最终渲染相对优化前正确基线：75 帧里有 55 帧出现重采样取整差异，合计 391 个像素、最大通道差 1/255；没有画面缺失或白边回退。性能数字来自优化期间的本地基准，硬件、缓存冷热和工程内容会影响复测结果。

## 下载与使用（Windows）

1. 到本仓库的 **[Releases](https://github.com/wsmswjy/wai-high-speed-divine-words/releases)** 二选一：
   - **便携压缩包** `...-portable.zip`：解压到任意文件夹，内含 Python 运行时、cspf 和预览器；不写系统注册表，不需要另装 Python。
   - **安装包** `...-setup.exe`：双击安装到当前用户目录，创建桌面/开始菜单快捷方式与卸载入口；不需要另装 Python。
2. 两种包都面向 Windows 10/11 x64，需要本机有 Chrome 或 Edge。本项目是个人开源免费工具、没有购买商业代码签名证书。首次运行时若 Windows Defender SmartScreen 弹出「Windows 已保护你的电脑」，可核对 Releases 的 `SHA256SUMS.txt` 后点击「更多信息」→「仍要运行」。请只从本仓库 Releases 下载。
3. 便携版解压后双击 `run_windows.bat`；安装版无需管理员权限，默认安装到当前用户目录，双击桌面或开始菜单的中文快捷方式「歪的高速神言」。也可在便携版目录运行：

   ```powershell
   python csp_preview.py --desktop
   ```

4. 打开自己的 `.clip`，选择时间线和帧区间；等待进度完成即可播放。
5. 关闭窗口后后台服务会自动退出。

手动打开 `http://127.0.0.1:8765` 也可以，但默认只监听本机回环地址。

## 从源码运行

公开源码只包含运行所需的 Python/HTML 和 Rust 上游修改文件；不包含二进制依赖。

1. 从本仓库 Releases 的便携包中取出 `tools/cspf-0.2.0/cspf-v0.2.1-x86_64-pc-windows-msvc/cspf.exe`（Windows x64）。
2. 放到：

   ```text
   tools/cspf-0.2.0/cspf-v0.2.1-x86_64-pc-windows-msvc/cspf.exe
   ```

3. 用 Python 3.12+ 运行：

   ```powershell
   python csp_preview.py --desktop
   ```

本项目 Python 端只用标准库，不需要 pip 安装额外包。Release 的便携包和安装包已内置官方 Python 3.12.10 嵌入运行时；从源码目录运行才需要自备 Python 3.12+。

## 从源码重建 cspf

核心渲染器是 [nanikasheila/csp-format](https://github.com/nanikasheila/csp-format) v0.2.1（MIT）的修改版本。本仓库不重复打包上游含测试素材的完整树，而提供：

- `patches/csp-format-0.2.1-wai.patch`：相对上游的累计补丁，已用 `git apply --check -p1` 验证干净应用；
- `upstream-overrides/`：五个修改后的 Rust 源文件，可直接查看与对照。

大致步骤：

```powershell
git clone https://github.com/nanikasheila/csp-format.git upstream
cd upstream
git checkout v0.2.1
git apply ..\patches\csp-format-0.2.1-wai.patch
cargo build --release -p cspf
```

如果上游不存在该标签或构建环境不同，请以对应版本的 `crates/csp-format/src` 和 `crates/cspf/src/main.rs` 为基础应用补丁。Rust 侧需要可用的 Windows 构建工具链；本项目开发机上的专用交叉构建环境没有随仓库发布。

修改摘要：

- `csp-format/src/animation.rs`：修复真实 CSP 4.2 动画轨道、文件夹关键帧、赛璐珞和摄影机时间边界。
- `csp-format/src/model.rs`：关键帧原像素层的分类修复。
- `csp-format/src/render.rs`：关键帧图层回退原像素、文件夹变换、摄影机源视口与白边修复、描边/色调效果、低清纹理与特效缓存、透明裁边与快速合成。
- `csp-format/src/cmt.rs`、`cspf/src/main.rs`：解析兼容、代理帧渲染、分片/状态与诊断选项。

## 重建 Windows 安装程序

`installer/` 包含 Gemini 更新的 C# 安装器源码、`asInvoker` 清单、可选 Inno Setup 6 `.iss` 和构建脚本。它用 Windows 自带 .NET Framework 的 `csc.exe`，不需要额外安装打包工具：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1 `
  -PortableZip "wai-high-speed-divine-words-v1.1.9-windows-x64-portable.zip" `
  -OutputExe "wai-high-speed-divine-words-v1.1.9-windows-x64-setup.exe"
```

构建脚本会同时写出 `SHA256SUMS.txt`。详细说明见 [installer/INSTALLER_GUIDE.md](installer/INSTALLER_GUIDE.md)。

## 已知限制

- 目前只提供 **Windows x64** 预编译 `cspf`；其它平台需要自行移植/构建。
- 低画质代理是速度与细节的折中，不等同于 CSP 或全分辨率渲染；很小的描边、部分复杂效果或极细文字可能与 CSP 有差异。
- 只覆盖已验证的真实 4.2 工程与测试用合成工程；未遇到或不支持的格式节点可能报错。请先备份工程再用公开版本试。
- 项目是 AI 协作开发的实用工具，不是 Clip Studio Paint 官方产品，也不隶属于 FGO / TYPE-MOON。
- 公开仓库排除真实作品、测试文件与缓存；本项目不能用于批量复制或传播他人的画作。

## 目录

```text
csp_preview.py             启动本地预览服务
run_windows.bat            Windows 无黑框启动器
work/preview/              HTTP 服务、帧调度与独立界面
work/cspae/                调用 cspf 的适配层
patches/                   对上游 csp-format 的源码补丁
upstream-overrides/        修改后的上游 Rust 文件
installer/                 Windows 安装器 C# 源码、清单、构建脚本与可选 .iss
docs/assets/support/       经作者提供并同意公开的打赏码
docs/TUTORIAL.md           使用教程（简体中文，默认）
docs/TUTORIAL.ja.md        使い方ガイド（日本語）
docs/TUTORIAL.en.md        User Guide (English)
docs/TUTORIAL.fr.md        Guide d'utilisation (Français)
scripts/check_i18n.py      四语言字典键与占位符一致性校验脚本
SUPPORT.md                 自愿支持作者说明
```

## 署名

- **作者 / 项目发起与需求验收**：为什么是歪酱
- **协作实现、调试与性能优化**：DeepSeek 与 Gemini
- **上游 csp-format**：nanikasheila 与贡献者（MIT）

开发过程中由 AI 参与了大量代码、补丁和验证；最终公开内容由作者决定并对发布负责。

## 许可

本项目自有代码与文档使用 MIT License，见 [LICENSE](LICENSE)。上游 `csp-format` 及其修改文件保留 MIT 版权声明，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 支持作者（完全自愿）

如果为您节省了时间，带来了便利，恰好您手头宽裕，可以为贫穷的新人原画师打赏点生活费吗？

**金额随意，完全自愿；不支持也完全不影响任何功能。**

<p>
  <img src="docs/assets/support/wechat-reward.png" width="220" alt="微信赞赏码">
  &nbsp;&nbsp;&nbsp;
  <img src="docs/assets/support/alipay-reward.jpg" width="220" alt="支付宝自愿支持收款码">
</p>

也可以在预览器顶栏点击「♥ 支持作者」放大查看；详见 [SUPPORT.md](SUPPORT.md)。

### 我的其他作品

- **GitHub 主页**：<https://github.com/wsmswjy> —— 更多开源项目与后续更新。
- **推荐工具：歪的魔幻轮盘**：<https://github.com/wsmswjy/waijiang-magic-wheel> —— 和 CLIP STUDIO PAINT 联动的 Windows 圆盘快捷键工具。

感谢每一份支持，也感谢每一个 Star、Issue 和反馈。
