// Portable Windows launcher for May BD2 Auto.
// Compiled by csc.exe (.NET Framework 4, C# 5 compatible) with icon and UAC manifest.

using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

static class Program
{
    const string Title = "May BD2 Auto";

    static string QuoteArg(string arg)
    {
        if (string.IsNullOrEmpty(arg)) return "\"\"";
        bool needQuotes = false;
        for (int i = 0; i < arg.Length; i++)
        {
            char c = arg[i];
            if (c == ' ' || c == '\t' || c == '"') { needQuotes = true; break; }
        }
        if (!needQuotes) return arg;
        var sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        for (int i = 0; i < arg.Length; i++)
        {
            char c = arg[i];
            if (c == '\\')
            {
                backslashes++;
            }
            else if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0) { sb.Append('\\', backslashes); backslashes = 0; }
                sb.Append(c);
            }
        }
        if (backslashes > 0) sb.Append('\\', backslashes * 2);
        sb.Append('"');
        return sb.ToString();
    }

    static string FindPython(string appDir)
    {
        string[] candidates =
        {
            Path.Combine(appDir, "runtime", "pythonw.exe"),
            Path.Combine(appDir, ".venv", "Scripts", "pythonw.exe"),
            Path.Combine(appDir, "runtime", "python.exe"),
            Path.Combine(appDir, ".venv", "Scripts", "python.exe"),
        };
        for (int i = 0; i < candidates.Length; i++)
        {
            if (File.Exists(candidates[i])) return candidates[i];
        }
        return null;
    }

    [STAThread]
    static int Main(string[] args)
    {
        string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string mainPy = Path.Combine(appDir, "main.py");
        if (!File.Exists(mainPy))
        {
            MessageBox.Show(
                "未找到主程序入口 main.py，请确认便携版文件已完整解压。\n目录：" + appDir,
                Title,
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }

        string pythonExe = FindPython(appDir);
        if (pythonExe == null)
        {
            MessageBox.Show(
                "未找到内置 Python 运行时（runtime\\pythonw.exe 或 .venv\\Scripts\\pythonw.exe）。\n" +
                "请重新下载完整的便携版压缩包，或先运行 scripts\\build_portable.ps1 构建运行环境。",
                Title,
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }

        var argBuilder = new StringBuilder();
        argBuilder.Append(QuoteArg(mainPy));
        for (int i = 0; i < args.Length; i++)
        {
            argBuilder.Append(' ');
            argBuilder.Append(QuoteArg(args[i]));
        }

        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = argBuilder.ToString(),
                WorkingDirectory = appDir,
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            psi.EnvironmentVariables["MAY_BD2_PORTABLE"] = "1";
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            Process.Start(psi);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "启动 May BD2 Auto 失败：\n" + ex.Message,
                Title,
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }
}
