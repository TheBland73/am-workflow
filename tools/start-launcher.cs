using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class Program
{
    private static readonly object LogLock = new object();
    private static StreamWriter logWriter;
    private static string logPath;

    [STAThread]
    private static int Main()
    {
        string projectRoot = AppDomain.CurrentDomain.BaseDirectory;
        logPath = Path.Combine(projectRoot, ".se", "start.log");

        try
        {
            Directory.SetCurrentDirectory(projectRoot);
            string logDirectory = Path.Combine(projectRoot, ".se");
            Directory.CreateDirectory(logDirectory);
            logWriter = new StreamWriter(
                new FileStream(logPath, FileMode.Create, FileAccess.Write, FileShare.ReadWrite),
                new UTF8Encoding(false)
            );
            logWriter.AutoFlush = true;

            string commandInterpreter = Environment.GetEnvironmentVariable("ComSpec");
            if (string.IsNullOrEmpty(commandInterpreter))
            {
                commandInterpreter = "cmd.exe";
            }

            ProcessStartInfo startInfo = new ProcessStartInfo();
            startInfo.FileName = commandInterpreter;
            startInfo.Arguments = "/d /s /c \"npm --prefix src\\desktop run dev\"";
            startInfo.WorkingDirectory = projectRoot;
            startInfo.UseShellExecute = false;
            // CREATE_NO_WINDOW: the hidden cmd/npm tree keeps its pipes without creating a console window.
            startInfo.CreateNoWindow = true;
            startInfo.RedirectStandardOutput = true;
            startInfo.RedirectStandardError = true;
            startInfo.StandardOutputEncoding = Encoding.UTF8;
            startInfo.StandardErrorEncoding = Encoding.UTF8;

            WriteLine("[SE] Project: " + projectRoot);
            WriteLine("[SE] Log: " + logPath);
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
                if (child == null)
                {
                    throw new InvalidOperationException("The command process did not start.");
                }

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
            if (logWriter != null)
            {
                logWriter.Dispose();
                logWriter = null;
            }
        }
    }

    private static void WriteLine(string text)
    {
        lock (LogLock)
        {
            if (logWriter != null)
            {
                logWriter.WriteLine(text);
            }
        }
    }

    private static void ShowStartupError(string message)
    {
        try
        {
            MessageBox.Show(
                message,
                "SE 启动失败",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error,
                MessageBoxDefaultButton.Button1
            );
        }
        catch
        {
            // The log and process exit code remain available when no desktop is attached.
        }
    }
}
