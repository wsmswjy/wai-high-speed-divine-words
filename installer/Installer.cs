using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("歪的高速神言 安装程序")]
[assembly: AssemblyDescription("CSP 流畅预览器安装程序 · 为什么是歪酱 · DeepSeek 与 Gemini")]
[assembly: AssemblyCompany("为什么是歪酱")]
[assembly: AssemblyProduct("歪的高速神言")]
[assembly: AssemblyVersion("1.1.3.0")]
[assembly: AssemblyFileVersion("1.1.3.0")]

namespace WaiHighSpeedInstaller
{
    static class InstallerEngine
    {
        public const string AppName = "歪的高速神言";
        public const string Version = "1.1.3";
        public const string ShortcutName = "歪的高速神言.lnk";
        public const string LegacyShortcutName = "WaiHighSpeedDivineWords.lnk";
        public const string RegistryKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\WaiHighSpeedDivineWords";
        private const string PayloadResource = "WaiPreview.payload.zip";
        private const string ArchivePrefix = "wai-high-speed-divine-words/";

        public static string DefaultInstallDir()
        {
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                @"Programs\WaiHighSpeedDivineWords");
        }

        public static string Install(
            string target,
            bool createDesktop,
            bool createStartMenu,
            bool writeRegistry,
            Action<int, string> onProgress)
        {
            var warnings = new StringBuilder();
            target = Path.GetFullPath(target).TrimEnd('\\', '/');
            Directory.CreateDirectory(target);

            Report(onProgress, 5, "正在读取内置安装包…");
            ExtractPayload(target, onProgress);

            string pythonw = Path.Combine(target, @"python\pythonw.exe");
            string script = Path.Combine(target, "csp_preview.py");
            if (!File.Exists(pythonw) || !File.Exists(script))
            {
                throw new InvalidOperationException("解压后缺少运行文件（python\\pythonw.exe 或 csp_preview.py）。");
            }

            Report(onProgress, 82, "正在写入卸载程序…");
            string uninstallerPath = Path.Combine(target, "uninstall.exe");
            if (!string.Equals(
                    Path.GetFullPath(Application.ExecutablePath),
                    Path.GetFullPath(uninstallerPath),
                    StringComparison.OrdinalIgnoreCase))
            {
                CopyWithLockHint(Application.ExecutablePath, uninstallerPath);
            }

            if (createDesktop)
            {
                Report(onProgress, 88, "正在创建桌面快捷方式…");
                try
                {
                    string desktopDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
                    CreateShortcut(desktopDir, pythonw, script, target);
                }
                catch (Exception ex)
                {
                    warnings.AppendLine("桌面快捷方式未能创建（可从开始菜单或安装目录 run_windows.bat 启动）：" + ex.Message);
                }
            }

            if (createStartMenu)
            {
                Report(onProgress, 93, "正在创建开始菜单快捷方式…");
                try
                {
                    string programsDir = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
                    CreateShortcut(programsDir, pythonw, script, target);
                }
                catch (Exception ex)
                {
                    warnings.AppendLine("开始菜单快捷方式未能创建（可运行安装目录 run_windows.bat）：" + ex.Message);
                }
            }

            if (writeRegistry)
            {
                Report(onProgress, 97, "正在注册系统卸载入口…");
                try
                {
                    WriteUninstallRegistry(target);
                }
                catch (Exception ex)
                {
                    warnings.AppendLine("系统卸载入口未能注册（仍可直接运行安装目录内 uninstall.exe 卸载）：" + ex.Message);
                }
            }

            Report(onProgress, 100, "安装完成");
            return warnings.ToString();
        }

        private static void ExtractPayload(string target, Action<int, string> onProgress)
        {
            using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream(PayloadResource))
            {
                if (resource == null)
                {
                    throw new InvalidOperationException("安装程序内缺少嵌入资源 " + PayloadResource + "。");
                }

                // Explicitly use UTF-8 so non-ASCII filenames inside the ZIP
                // extract accurately on every Windows system locale.
                using (var archive = new ZipArchive(resource, ZipArchiveMode.Read, false, Encoding.UTF8))
                {
                    int total = Math.Max(archive.Entries.Count, 1);
                    int done = 0;
                    string targetPrefix = target + Path.DirectorySeparatorChar;

                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        done++;
                        int pct = 8 + (int)(70.0 * done / total);
                        string name = entry.FullName.Replace('\\', '/');
                        if (!name.StartsWith(ArchivePrefix, StringComparison.Ordinal))
                        {
                            continue;
                        }

                        string relative = name.Substring(ArchivePrefix.Length).Replace('/', Path.DirectorySeparatorChar);
                        if (relative.Length == 0)
                        {
                            continue;
                        }

                        string destination = Path.GetFullPath(Path.Combine(target, relative));
                        if (!destination.StartsWith(targetPrefix, StringComparison.OrdinalIgnoreCase))
                        {
                            throw new InvalidOperationException("安装包包含越界路径：" + name);
                        }

                        if (name.EndsWith("/", StringComparison.Ordinal))
                        {
                            Directory.CreateDirectory(destination);
                            continue;
                        }

                        Directory.CreateDirectory(Path.GetDirectoryName(destination));
                        Report(onProgress, pct, "正在解压：" + Path.GetFileName(destination));
                        try
                        {
                            using (Stream input = entry.Open())
                            using (FileStream output = new FileStream(destination, FileMode.Create, FileAccess.Write, FileShare.None))
                            {
                                input.CopyTo(output);
                            }
                        }
                        catch (IOException ex)
                        {
                            throw new IOException(
                                "无法写入文件（可能预览器正在运行，请先关闭「歪的高速神言」窗口后重试）：" + destination,
                                ex);
                        }
                    }
                }
            }
        }

        private static void CopyWithLockHint(string source, string destination)
        {
            try
            {
                File.Copy(source, destination, true);
            }
            catch (IOException ex)
            {
                throw new IOException(
                    "无法更新卸载程序（请先关闭正在运行的安装或卸载窗口后重试）：" + destination,
                    ex);
            }
        }

        private static void CreateShortcut(string directory, string pythonw, string script, string target)
        {
            if (string.IsNullOrEmpty(directory))
            {
                throw new InvalidOperationException("目标快捷方式目录不可用。");
            }
            Directory.CreateDirectory(directory);

            // Always stage with an ASCII filename inside the writable install
            // directory first, then copy to the Chinese .lnk destination so
            // WScript.Shell never chokes on non-ASCII filenames or restricted
            // Desktop/StartMenu COM save paths.
            string staged = Path.Combine(target, "_wai_shortcut_stage.lnk");
            string preferredLink = Path.Combine(directory, ShortcutName);
            string legacyLink = Path.Combine(directory, LegacyShortcutName);

            try
            {
                if (File.Exists(staged)) File.Delete(staged);
                BuildLnkFile(staged, pythonw, "\"" + script + "\" --desktop", target, "歪的高速神言 · CSP 流畅预览器");

                if (File.Exists(legacyLink))
                {
                    try { File.Delete(legacyLink); } catch { }
                }
                File.Copy(staged, preferredLink, true);
            }
            finally
            {
                if (File.Exists(staged))
                {
                    try { File.Delete(staged); } catch { }
                }
            }
        }

        private static void BuildLnkFile(string lnkPath, string targetPath, string arguments, string workingDir, string description)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null)
            {
                throw new InvalidOperationException("WScript.Shell 组件不可用。");
            }

            object shell = null;
            object shortcut = null;
            try
            {
                shell = Activator.CreateInstance(shellType);
                shortcut = shellType.InvokeMember(
                    "CreateShortcut",
                    BindingFlags.InvokeMethod,
                    null,
                    shell,
                    new object[] { lnkPath });

                Type scType = shortcut.GetType();
                SetComProp(scType, shortcut, "TargetPath", targetPath);
                SetComProp(scType, shortcut, "Arguments", arguments);
                SetComProp(scType, shortcut, "WorkingDirectory", workingDir);
                SetComProp(scType, shortcut, "Description", description);
                SetComProp(scType, shortcut, "IconLocation", targetPath + ",0");
                scType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
            }
            finally
            {
                if (shortcut != null && Marshal.IsComObject(shortcut)) Marshal.FinalReleaseComObject(shortcut);
                if (shell != null && Marshal.IsComObject(shell)) Marshal.FinalReleaseComObject(shell);
            }
        }

        private static void SetComProp(Type type, object instance, string name, object value)
        {
            type.InvokeMember(name, BindingFlags.SetProperty, null, instance, new object[] { value });
        }

        private static void WriteUninstallRegistry(string target)
        {
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RegistryKey))
            {
                if (key == null)
                {
                    throw new UnauthorizedAccessException("无法打开 HKCU 卸载注册表项。");
                }
                string uninstallExe = Path.Combine(target, "uninstall.exe");
                key.SetValue("DisplayName", AppName + " · CSP 流畅预览器");
                key.SetValue("DisplayVersion", Version);
                key.SetValue("Publisher", "为什么是歪酱");
                key.SetValue("DisplayIcon", Path.Combine(target, @"python\pythonw.exe") + ",0");
                key.SetValue("InstallLocation", target);
                key.SetValue("UninstallString", "\"" + uninstallExe + "\" /UNINSTALL");
                key.SetValue("QuietUninstallString", "\"" + uninstallExe + "\" /UNINSTALL /S");
                key.SetValue("URLInfoAbout", "https://github.com/wsmswjy/wai-high-speed-divine-words");
                key.SetValue("InstallDate", DateTime.Now.ToString("yyyyMMdd"));
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);

                long bytes = 0;
                foreach (string file in Directory.GetFiles(target, "*", SearchOption.AllDirectories))
                {
                    bytes += new FileInfo(file).Length;
                }
                key.SetValue("EstimatedSize", (int)Math.Min(bytes / 1024, int.MaxValue), RegistryValueKind.DWord);
            }
        }

        public static void Uninstall(bool silent)
        {
            string target = Path.GetDirectoryName(Application.ExecutablePath);
            if (!silent)
            {
                DialogResult confirm = MessageBox.Show(
                    "确定要卸载「歪的高速神言」吗？\n\n卸载目录：" + target + "\n（不会删除您的任何 .clip 工程文件）",
                    AppName + " · 卸载程序",
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Question);
                if (confirm != DialogResult.Yes)
                {
                    return;
                }
            }

            string[] dirs = new string[]
            {
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                Environment.GetFolderPath(Environment.SpecialFolder.Programs)
            };
            string[] names = new string[] { ShortcutName, LegacyShortcutName };
            foreach (string dir in dirs)
            {
                if (string.IsNullOrEmpty(dir)) continue;
                foreach (string name in names)
                {
                    string link = Path.Combine(dir, name);
                    if (File.Exists(link))
                    {
                        try { File.Delete(link); } catch { }
                    }
                }
            }

            try { Registry.CurrentUser.DeleteSubKeyTree(RegistryKey, false); } catch { }

            ScheduleSelfDelete(target);

            if (!silent)
            {
                MessageBox.Show(
                    "「歪的高速神言」已卸载完成。",
                    AppName + " · 卸载程序",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information);
            }
        }

        private static void ScheduleSelfDelete(string target)
        {
            // Use UTF-16LE Base64 -EncodedCommand in PowerShell so Chinese,
            // spaces, quotes, and '&' characters in target paths are 100% safe
            // on every Windows locale; fall back to cmd.exe if PowerShell fails.
            try
            {
                string escaped = target.Replace("'", "''");
                string ps = "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '" + escaped + "' -Recurse -Force -ErrorAction SilentlyContinue";
                string encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(ps));
                var psi = new ProcessStartInfo("powershell.exe", "-NoProfile -WindowStyle Hidden -EncodedCommand " + encoded)
                {
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    UseShellExecute = false,
                    WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.System)
                };
                Process.Start(psi);
                return;
            }
            catch
            {
            }

            try
            {
                var cmd = new ProcessStartInfo("cmd.exe", "/c ping -n 3 127.0.0.1 >nul & rmdir /s /q \"" + target + "\"")
                {
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    UseShellExecute = false,
                    WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.System)
                };
                Process.Start(cmd);
            }
            catch
            {
            }
        }

        private static void Report(Action<int, string> onProgress, int percent, string message)
        {
            if (onProgress != null)
            {
                onProgress(percent, message);
            }
        }
    }

    class InstallerForm : Form
    {
        private readonly TextBox pathBox;
        private readonly CheckBox desktopBox;
        private readonly CheckBox startMenuBox;
        private readonly Button installButton;
        private readonly Button browseButton;
        private readonly Label statusLabel;
        private readonly ProgressBar progress;

        public InstallerForm(string defaultPath)
        {
            Text = "歪的高速神言 · 安装程序 (v" + InstallerEngine.Version + ")";
            Font = new Font("Microsoft YaHei UI", 9.5F);
            BackColor = Color.FromArgb(24, 26, 32);
            ForeColor = Color.FromArgb(238, 240, 246);
            ClientSize = new Size(580, 368);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;

            var title = new Label
            {
                Text = "歪的高速神言",
                Font = new Font("Microsoft YaHei UI", 22F, FontStyle.Bold),
                ForeColor = Color.FromArgb(255, 213, 128),
                Location = new Point(30, 20),
                AutoSize = true
            };
            Controls.Add(title);

            var sub = new Label
            {
                Text = "CSP 流畅预览器 · 本地 · 只读 · 低画质高速预览",
                Location = new Point(34, 72),
                AutoSize = true
            };
            Controls.Add(sub);

            var credit = new Label
            {
                Text = "为什么是歪酱 · DeepSeek 与 Gemini",
                ForeColor = Color.FromArgb(160, 170, 188),
                Location = new Point(34, 98),
                AutoSize = true
            };
            Controls.Add(credit);

            var targetLabel = new Label
            {
                Text = "安装位置（当前用户，无需管理员权限）",
                Location = new Point(32, 136),
                AutoSize = true
            };
            Controls.Add(targetLabel);

            pathBox = new TextBox
            {
                Location = new Point(34, 162),
                Size = new Size(438, 28),
                Text = defaultPath,
                BackColor = Color.FromArgb(38, 42, 52),
                ForeColor = ForeColor
            };
            Controls.Add(pathBox);

            browseButton = new Button
            {
                Text = "浏览…",
                Location = new Point(480, 161),
                Size = new Size(68, 30)
            };
            browseButton.Click += delegate
            {
                using (var dialog = new FolderBrowserDialog())
                {
                    dialog.SelectedPath = pathBox.Text;
                    dialog.Description = "选择安装文件夹";
                    if (dialog.ShowDialog(this) == DialogResult.OK)
                    {
                        pathBox.Text = dialog.SelectedPath;
                    }
                }
            };
            Controls.Add(browseButton);

            desktopBox = new CheckBox
            {
                Text = "创建桌面快捷方式（歪的高速神言）",
                Checked = true,
                AutoSize = true,
                Location = new Point(34, 204)
            };
            Controls.Add(desktopBox);

            startMenuBox = new CheckBox
            {
                Text = "创建开始菜单快捷方式与系统卸载入口",
                Checked = true,
                AutoSize = true,
                Location = new Point(34, 232)
            };
            Controls.Add(startMenuBox);

            statusLabel = new Label
            {
                Text = "点击「立即安装」。包内已自带 Python 运行时与 cspf；需要 Chrome 或 Edge 显示窗口。",
                ForeColor = Color.FromArgb(170, 180, 198),
                Location = new Point(34, 268),
                Size = new Size(514, 24),
                AutoEllipsis = true
            };
            Controls.Add(statusLabel);

            progress = new ProgressBar
            {
                Location = new Point(34, 296),
                Size = new Size(514, 10),
                Style = ProgressBarStyle.Continuous,
                Minimum = 0,
                Maximum = 100,
                Value = 0
            };
            Controls.Add(progress);

            installButton = new Button
            {
                Text = "立即安装",
                Location = new Point(394, 318),
                Size = new Size(154, 34),
                BackColor = Color.FromArgb(197, 145, 56),
                ForeColor = Color.FromArgb(24, 24, 24),
                FlatStyle = FlatStyle.Flat
            };
            installButton.FlatAppearance.BorderSize = 0;
            installButton.Click += delegate { StartInstall(); };
            Controls.Add(installButton);
            AcceptButton = installButton;
        }

        private void SetControlsEnabled(bool enabled)
        {
            installButton.Enabled = enabled;
            browseButton.Enabled = enabled;
            pathBox.Enabled = enabled;
            desktopBox.Enabled = enabled;
            startMenuBox.Enabled = enabled;
        }

        private void StartInstall()
        {
            string target = pathBox.Text.Trim();
            if (target.Length == 0)
            {
                MessageBox.Show(this, "请填写安装位置。", InstallerEngine.AppName, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            bool wantDesktop = desktopBox.Checked;
            bool wantStartMenu = startMenuBox.Checked;
            SetControlsEnabled(false);
            progress.Value = 0;
            statusLabel.Text = "正在安装，请不要关闭窗口…";

            ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    string warnings = InstallerEngine.Install(
                        target,
                        wantDesktop,
                        wantStartMenu,
                        wantStartMenu,
                        delegate (int pct, string msg)
                        {
                            if (!IsDisposed)
                            {
                                BeginInvoke((Action)delegate
                                {
                                    progress.Value = Math.Max(0, Math.Min(100, pct));
                                    statusLabel.Text = msg;
                                });
                            }
                        });

                    if (!IsDisposed)
                    {
                        BeginInvoke((Action)delegate
                        {
                            progress.Value = 100;
                            statusLabel.Text = "安装完成！";
                            string detail = warnings.Length == 0
                                ? "已创建快捷方式与卸载入口。\n"
                                : warnings + "\n可随时运行安装目录中的 run_windows.bat 启动。\n";
                            DialogResult answer = MessageBox.Show(
                                this,
                                "安装完成！\n\n" + detail + "\n现在启动「歪的高速神言」吗？",
                                InstallerEngine.AppName,
                                MessageBoxButtons.YesNo,
                                MessageBoxIcon.Information);
                            if (answer == DialogResult.Yes)
                            {
                                Process.Start(new ProcessStartInfo(
                                    Path.Combine(target, @"python\pythonw.exe"),
                                    "\"" + Path.Combine(target, "csp_preview.py") + "\" --desktop")
                                {
                                    WorkingDirectory = target
                                });
                            }
                            Close();
                        });
                    }
                }
                catch (Exception ex)
                {
                    if (!IsDisposed)
                    {
                        BeginInvoke((Action)delegate
                        {
                            progress.Value = 0;
                            statusLabel.Text = "安装未完成，请检查路径或关闭正在运行的预览器后重试。";
                            SetControlsEnabled(true);
                            MessageBox.Show(this, "安装失败：\n" + ex.Message, InstallerEngine.AppName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                        });
                    }
                }
            });
        }
    }

    static class Program
    {
        private static bool HasFlag(string[] args, string flag)
        {
            foreach (string arg in args)
            {
                if (string.Equals(arg, flag, StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            return false;
        }

        [STAThread]
        static int Main(string[] args)
        {
            bool silent = HasFlag(args, "/S") || HasFlag(args, "/SILENT");
            if (HasFlag(args, "/UNINSTALL"))
            {
                InstallerEngine.Uninstall(silent);
                return 0;
            }

            string target = InstallerEngine.DefaultInstallDir();
            foreach (string arg in args)
            {
                if (arg.StartsWith("/DIR=", StringComparison.OrdinalIgnoreCase))
                {
                    target = arg.Substring(5).Trim('"');
                }
            }

            if (silent)
            {
                try
                {
                    string warnings = InstallerEngine.Install(
                        target,
                        !HasFlag(args, "/NODESKTOP"),
                        !HasFlag(args, "/NOSTARTMENU"),
                        !HasFlag(args, "/NOREG"),
                        null);
                    if (warnings.Length > 0)
                    {
                        try { File.WriteAllText(Path.Combine(target, "install-warning.txt"), warnings, Encoding.UTF8); } catch { }
                    }
                    return 0;
                }
                catch (Exception ex)
                {
                    try
                    {
                        Directory.CreateDirectory(target);
                        File.WriteAllText(Path.Combine(target, "setup-error.txt"), ex.ToString(), Encoding.UTF8);
                    }
                    catch { }
                    try { Console.Error.WriteLine(ex.ToString()); } catch { }
                    return 1;
                }
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new InstallerForm(target));
            return 0;
        }
    }
}
