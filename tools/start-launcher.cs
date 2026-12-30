using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

internal static class Program
{
    private const string AppWindowClass = "Chrome_WidgetWin_1";
    private static readonly object LogLock = new object();
    private static StreamWriter latestLogWriter;
    private static StreamWriter runLogWriter;
    private static string logPath;
    private static string runLogPath;

    [STAThread]
    private static int Main()
    {
        string projectRoot = NormalizeDirectory(AppDomain.CurrentDomain.BaseDirectory);
        logPath = Path.Combine(projectRoot, ".se", "start.log");
        Mutex launchMutex = null;
        bool ownsMutex = false;

        try
        {
            Directory.SetCurrentDirectory(projectRoot);
            launchMutex = new Mutex(false, BuildMutexName(projectRoot));
            try
            {
                ownsMutex = launchMutex.WaitOne(0, false);
            }
            catch (AbandonedMutexException)
            {
                ownsMutex = true;
            }

            if (!ownsMutex)
            {
                // Another launcher owns this project's startup/runtime. Bring back its
                // window if it is ready; otherwise let that launcher finish starting.
                TryActivateExistingWindow(projectRoot);
                return 0;
            }

            // Handles an app started by the previous launcher generation (which had no mutex)
            // or by a developer running `npm run dev` directly.
            if (TryActivateExistingWindow(projectRoot)) return 0;

            OpenLogs(projectRoot);

            string commandInterpreter = Environment.GetEnvironmentVariable("ComSpec");
            if (string.IsNullOrEmpty(commandInterpreter)) commandInterpreter = "cmd.exe";

            ProcessStartInfo startInfo = new ProcessStartInfo
            {
                FileName = commandInterpreter,
                Arguments = "/d /s /c \"npm --prefix src\\desktop run dev\"",
                WorkingDirectory = projectRoot,
                UseShellExecute = false,
                // CREATE_NO_WINDOW: the hidden cmd/npm tree keeps its pipes without a console window.
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };

            WriteLine("[SE] Project: " + projectRoot);
            WriteLine("[SE] Log: " + logPath);
            WriteLine("[SE] Launcher PID: " + Process.GetCurrentProcess().Id);
            if (!string.IsNullOrEmpty(runLogPath)) WriteLine("[SE] Run log: " + runLogPath);
            WriteLine(
                "[SE] Environment: ELECTRON_RUN_AS_NODE=" +
                (Environment.GetEnvironmentVariable("ELECTRON_RUN_AS_NODE") ?? "<unset>") +
                ", SE_DESKTOP_NO_SANDBOX=" +
                (Environment.GetEnvironmentVariable("SE_DESKTOP_NO_SANDBOX") ?? "<unset>") +
                ", UserInteractive=" + Environment.UserInteractive
            );
            WriteLine("[SE] Starting desktop development app...");

            using (Process child = Process.Start(startInfo))
            {
                if (child == null) throw new InvalidOperationException("The command process did not start.");

                child.OutputDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
                {
                    if (eventArgs.Data != null) WriteLine(eventArgs.Data);
                };
                child.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
                {
                    if (eventArgs.Data != null) WriteLine(eventArgs.Data);
                };
                child.BeginOutputReadLine();
                child.BeginErrorReadLine();
                child.WaitForExit();
                int exitCode = child.ExitCode;
                if (exitCode != 0)
                {
                    WriteLine("[SE] Startup failed. Exit code: " + exitCode);
                    ShowStartupError(
                        "SE 开发版启动失败（退出码 " + exitCode + "）。\n\n请查看日志：\n" + logPath
                    );
                }
                return exitCode;
            }
        }
        catch (Exception error)
        {
            WriteLine("[SE] Startup failed: " + error.Message);
            ShowStartupError("SE 开发版启动失败。\n\n请查看日志：\n" + logPath);
            return 1;
        }
        finally
        {
            CloseLogs();
            if (launchMutex != null)
            {
                if (ownsMutex)
                {
                    try { launchMutex.ReleaseMutex(); }
                    catch { /* The OS releases the mutex when this process exits anyway. */ }
                }
                launchMutex.Dispose();
            }
        }
    }

    private static string NormalizeDirectory(string path)
    {
        string fullPath = Path.GetFullPath(path);
        string root = Path.GetPathRoot(fullPath);
        if (!string.Equals(fullPath, root, StringComparison.OrdinalIgnoreCase))
        {
            fullPath = fullPath.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        }
        return fullPath;
    }

    private static string BuildMutexName(string projectRoot)
    {
        string normalized = projectRoot.ToLowerInvariant();
        using (SHA256 sha256 = SHA256.Create())
        {
            byte[] hash = sha256.ComputeHash(Encoding.UTF8.GetBytes(normalized));
            StringBuilder suffix = new StringBuilder(16);
            for (int index = 0; index < 8; index++) suffix.Append(hash[index].ToString("x2"));
            return "Local\\SE.StartLauncher." + suffix.ToString();
        }
    }

    private static bool TryActivateExistingWindow(string projectRoot)
    {
        try { return TryActivateExistingWindowCore(projectRoot); }
        catch { return false; }
    }

    private static bool TryActivateExistingWindowCore(string projectRoot)
    {
        string expectedElectronPath = Path.GetFullPath(
            Path.Combine(projectRoot, "src", "desktop", "node_modules", "electron", "dist", "electron.exe")
        );
        IntPtr matchingWindow = IntPtr.Zero;

        NativeMethods.EnumWindows(
            delegate(IntPtr window, IntPtr state)
            {
                try
                {
                    int titleLength = NativeMethods.GetWindowTextLength(window);
                    if (titleLength <= 0) return true;

                    StringBuilder title = new StringBuilder(titleLength + 1);
                    NativeMethods.GetWindowText(window, title, title.Capacity);
                    string titleText = title.ToString();
                    if (titleText.StartsWith("Developer Tools", StringComparison.OrdinalIgnoreCase)) return true;
                    if (titleText.StartsWith("DevTools", StringComparison.OrdinalIgnoreCase)) return true;

                    StringBuilder className = new StringBuilder(64);
                    if (NativeMethods.GetClassName(window, className, className.Capacity) <= 0) return true;
                    if (!string.Equals(className.ToString(), AppWindowClass, StringComparison.Ordinal)) return true;

                    uint processId;
                    NativeMethods.GetWindowThreadProcessId(window, out processId);
                    if (processId == 0) return true;
                    string processPath = GetProcessImagePath(processId);
                    if (string.IsNullOrEmpty(processPath)) return true;

                    if (!string.Equals(
                        Path.GetFullPath(processPath), expectedElectronPath, StringComparison.OrdinalIgnoreCase
                    )) return true;

                    matchingWindow = window;
                    return false;
                }
                catch
                {
                    return true;
                }
            },
            IntPtr.Zero
        );

        if (matchingWindow == IntPtr.Zero) return false;

        if (NativeMethods.IsIconic(matchingWindow))
        {
            NativeMethods.ShowWindow(matchingWindow, NativeMethods.SwRestore);
        }
        else
        {
            NativeMethods.ShowWindow(matchingWindow, NativeMethods.SwShow);
        }
        NativeMethods.BringWindowToTop(matchingWindow);
        NativeMethods.SetForegroundWindow(matchingWindow);
        return true;
    }

    private static string GetProcessImagePath(uint processId)
    {
        const uint ProcessQueryLimitedInformation = 0x1000;
        IntPtr processHandle = NativeMethods.OpenProcess(ProcessQueryLimitedInformation, false, processId);
        if (processHandle == IntPtr.Zero) return null;

        try
        {
            StringBuilder imagePath = new StringBuilder(32768);
            uint capacity = (uint)imagePath.Capacity;
            if (!NativeMethods.QueryFullProcessImageName(processHandle, 0, imagePath, ref capacity)) return null;
            return imagePath.ToString();
        }
        finally
        {
            NativeMethods.CloseHandle(processHandle);
        }
    }

    private static void OpenLogs(string projectRoot)
    {
        string seDirectory = Path.Combine(projectRoot, ".se");
        Directory.CreateDirectory(seDirectory);
        logPath = Path.Combine(seDirectory, "start.log");
        latestLogWriter = CreateLogWriter(logPath, FileMode.Create, FileShare.ReadWrite);

        try
        {
            string runsDirectory = Path.Combine(seDirectory, "logs");
            Directory.CreateDirectory(runsDirectory);
            string baseName =
                "start-" + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff") + "-" + Process.GetCurrentProcess().Id;
            string candidatePath = Path.Combine(runsDirectory, baseName + ".log");
            int suffix = 2;
            while (File.Exists(candidatePath))
            {
                candidatePath = Path.Combine(runsDirectory, baseName + "-" + suffix + ".log");
                suffix++;
            }
            runLogWriter = CreateLogWriter(candidatePath, FileMode.CreateNew, FileShare.Read);
            runLogPath = candidatePath;
            PruneOldRunLogs(runsDirectory);
        }
        catch
        {
            DisposeWriter(ref runLogWriter);
            runLogPath = null;
        }
    }

    private static StreamWriter CreateLogWriter(string path, FileMode mode, FileShare share)
    {
        StreamWriter writer = new StreamWriter(
            new FileStream(path, mode, FileAccess.Write, share), new UTF8Encoding(false)
        );
        writer.AutoFlush = true;
        return writer;
    }

    private static void PruneOldRunLogs(string runsDirectory)
    {
        try
        {
            FileInfo[] files = new DirectoryInfo(runsDirectory).GetFiles("start-*.log");
            Array.Sort(files, delegate(FileInfo left, FileInfo right)
            {
                return right.LastWriteTimeUtc.CompareTo(left.LastWriteTimeUtc);
            });
            for (int index = 20; index < files.Length; index++)
            {
                if (string.Equals(files[index].FullName, runLogPath, StringComparison.OrdinalIgnoreCase)) continue;
                try { files[index].Delete(); }
                catch { /* Best-effort retention; the current startup log remains usable. */ }
            }
        }
        catch { /* Log cleanup must never prevent the app from starting. */ }
    }

    private static void CloseLogs()
    {
        lock (LogLock)
        {
            DisposeWriter(ref latestLogWriter);
            DisposeWriter(ref runLogWriter);
        }
    }

    private static void DisposeWriter(ref StreamWriter writer)
    {
        if (writer == null) return;
        try { writer.Dispose(); }
        catch { }
        writer = null;
    }

    private static void WriteLine(string text)
    {
        lock (LogLock)
        {
            WriteLineTo(latestLogWriter, text);
            WriteLineTo(runLogWriter, text);
        }
    }

    private static void WriteLineTo(StreamWriter writer, string text)
    {
        if (writer == null) return;
        try { writer.WriteLine(text); }
        catch { /* Keep the child processes and their output flowing if a log handle fails. */ }
    }

    private static void ShowStartupError(string message)
    {
        if (string.Equals(Environment.GetEnvironmentVariable("SE_LAUNCHER_NO_DIALOG"), "1", StringComparison.Ordinal))
        {
            return;
        }

        try
        {
            MessageBox.Show(
                message, "SE 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error, MessageBoxDefaultButton.Button1
            );
        }
        catch
        {
            // The log and process exit code remain available when no desktop is attached.
        }
    }

    private static class NativeMethods
    {
        internal const int SwShow = 5, SwRestore = 9;

        internal delegate bool EnumWindowsProc(IntPtr window, IntPtr state);

        [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool EnumWindows(EnumWindowsProc callback, IntPtr state);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        internal static extern int GetWindowTextLength(IntPtr window);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        internal static extern int GetWindowText(IntPtr window, StringBuilder text, int maxCount);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        internal static extern int GetClassName(IntPtr window, StringBuilder className, int maxCount);

        [DllImport("user32.dll")]
        internal static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);

        [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool IsIconic(IntPtr window);

        [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool ShowWindow(IntPtr window, int command);

        [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool BringWindowToTop(IntPtr window);

        [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool SetForegroundWindow(IntPtr window);

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern IntPtr OpenProcess(uint access, bool inheritHandle, uint processId);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool QueryFullProcessImageName(
            IntPtr process, uint flags, StringBuilder imagePath, ref uint size
        );

        [DllImport("kernel32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool CloseHandle(IntPtr handle);
    }
}
