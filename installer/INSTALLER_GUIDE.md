# 「歪的高速神言」Windows 安装包方案与构建指南

## 1. 为什么此前在沙箱里 `Access denied`（以及为什么普通用户双击不会受阻）

你们在交接里已经验证了一个关键现象：**同一台机器上直接 PowerShell 可以写桌面/开始菜单/HKCU，只有自动化 harness 子进程被拒**——这是受限令牌/AppContainer 沙箱（或 Windows Defender 受控文件夹访问）对子进程的限制，而不是安装器逻辑错误。

但原版 `Installer.cs` 在**真实普通用户 Windows 10/11 环境下**确实存在 5 个隐患，本次已全部修复：
1. **缺少 `app.manifest`（最容易踩的坑）**：凡是文件名含 `setup` 的 `.exe`，如果没有内嵌 `<requestedExecutionLevel level="asInvoker" />`，Windows 安装程序检测会自动弹窗索要管理员 UAC 权限！本次补齐 `app.manifest`，保证普通账户双击直接无 UAC 运行。
2. **快捷方式支持中文名且不依赖 `Microsoft.CSharp.dll`**：先在可写安装目录用 ASCII 临时名生成 `.lnk`，再复制为中文名 `歪的高速神言.lnk`（兼容清理旧版 `WaiHighSpeedDivineWords.lnk`），并用纯反射调 COM，减少编译依赖。
3. **非 ASCII 路径与 UTF-8 解压安全**：`ZipArchive` 显式指定 `Encoding.UTF8`；卸载自删改用 PowerShell UTF-16LE Base64 `-EncodedCommand`（彻底免疫中文路径、空格、`&`、单引号），失败时自动回退 `cmd.exe`。
4. **后台线程解压 + 真实进度条 + 占用检测**：不再卡死 WinForms 主界面；覆盖升级时如果旧预览器未关闭，会给出清晰的中文提示。
5. **交互式卸载与静默卸载分离**：从 Windows「已安装的应用」点卸载会弹出中文确认框与完成提示（并注明不删除 `.clip` 工程）；同时注册了 `QuietUninstallString`（`/UNINSTALL /S`），便于自动化测试。

## 2. 本机直接构建命令（零外部依赖，仅用 Windows 自带 `csc.exe`）

在 Windows PowerShell 中运行：

```powershell
.\build_installer.ps1 `
  -PortableZip "out\packaging\deliverables\wai-high-speed-divine-words-v1.1.2-windows-x64-portable.zip" `
  -OutputExe "out\packaging\deliverables\wai-high-speed-divine-words-v1.1.2-windows-x64-setup.exe" `
  -SmokeTest
```

该脚本会：
1. 自动调用系统自带的 `.NET Framework 4.x` `csc.exe`（`/platform:x64 /win32manifest:app.manifest`）将便携包内嵌为 `WaiPreview.payload.zip`；
2. 生成 `wai-high-speed-divine-words-v1.1.2-windows-x64-setup.exe` 与 `SHA256SUMS.txt`；
3. `-SmokeTest` 会自动测试**含中文的非 ASCII 路径**静默安装 → 验证内置 `python.exe csp_preview.py --help` → 静默卸载并确认目录已清除。

## 3. 真实用户桌面验收清单（在普通非沙箱会话中双击一次）

请在普通桌面资源管理器中直接双击 `wai-high-speed-divine-words-v1.1.2-windows-x64-setup.exe` 验证：
1. **无 UAC 管理员弹窗**（直接弹出深色中文安装窗口）；
2. 点击「立即安装」，进度条流畅走到 100%，无任何警告弹窗；
3. 桌面与开始菜单出现中文快捷方式 **「歪的高速神言」**，双击能直接拉起独立窗口；
4. Windows「设置 → 应用 → 已安装的应用」里能搜到 **「歪的高速神言 · CSP 流畅预览器」**，点击卸载可弹出确认框并干净移除快捷方式、注册表与安装目录。

## 4. 可选方案：Inno Setup 6 (`wai-installer.iss`)

压缩包内也附带了写好的 `wai-installer.iss`（已配置 `PrivilegesRequired=lowest`、中英双语、桌面/开始菜单快捷方式、x64 架构）。如果后续改用 GitHub Actions 自动发版，`windows-latest` Runner 预装了 `iscc`，一条命令即可产出官方 Inno Setup 安装包：

```powershell
iscc /DSourceDir="wai-high-speed-divine-words" wai-installer.iss
```

## 5. GitHub Release 命名、资产清单与 SmartScreen 建议文案

**建议随 v1.1.2 Release 一起上传 3 个文件**：
- `wai-high-speed-divine-words-v1.1.2-windows-x64-portable.zip`（免安装便携版）
- `wai-high-speed-divine-words-v1.1.2-windows-x64-setup.exe`（Windows 安装版，无需管理员权限）
- `SHA256SUMS.txt`（由 `build_installer.ps1` 自动生成，方便用户核对校验和）

**建议补充到 `README.md`「下载与使用」里的 SmartScreen 与快捷方式说明**：
> - **无签名提示说明**：本项目为个人开源免费工具，未购买商业代码签名证书。首次运行 `...-setup.exe` 时若 Windows Defender SmartScreen 弹出「Windows 已保护你的电脑」，点击 **「更多信息」→「仍要运行」** 即可（请仅从本仓库 Releases 下载，并可核对 `SHA256SUMS.txt`）。
> - 安装版无需管理员权限，默认安装到当前用户目录，桌面与开始菜单快捷方式名称为 **「歪的高速神言」**；卸载可在 Windows「已安装的应用」中一键完成，不会触碰任何 `.clip` 工程文件。
