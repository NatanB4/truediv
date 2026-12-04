// Stand-in processes with no visible windows. The executable name determines the role: TrueDiv.exe (app) or truediv-engine.exe (engine).
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

static class Dummy
{
    delegate IntPtr WndProc(IntPtr h, uint m, IntPtr w, IntPtr l);
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WNDCLASS { public uint style; public WndProc proc; public int a, b; public IntPtr inst, icon, cursor, brush; public string menu, name; }
    [StructLayout(LayoutKind.Sequential)] struct MSG { public IntPtr h; public uint m; public IntPtr w, l; public uint t; public int x, y; }
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern ushort RegisterClassW(ref WNDCLASS c);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr CreateWindowExW(int ex, string c, string n, int s, int x, int y, int w, int h, IntPtr p, IntPtr m, IntPtr i, IntPtr v);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr DefWindowProcW(IntPtr h, uint m, IntPtr w, IntPtr l);
    [DllImport("user32")] static extern int GetMessageW(out MSG m, IntPtr h, uint a, uint b);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr DispatchMessageW(ref MSG m);
    static bool stubborn, slow;
    static WndProc keep = Proc;

    static IntPtr Proc(IntPtr h, uint m, IntPtr w, IntPtr l)
    {
        if (m == 0x10 && slow) { new Thread(() => { Thread.Sleep(8000); Environment.Exit(0); }).Start(); return IntPtr.Zero; } // o app espera até 8 s o motor
        if (m == 0x10) { if (!stubborn) Environment.Exit(0); return IntPtr.Zero; }
        return DefWindowProcW(h, m, w, l);
    }

    static int Main(string[] args)
    {
        string exe = Process.GetCurrentProcess().MainModule.FileName;
        string dir = Path.GetDirectoryName(exe);
        if (Path.GetFileName(exe).ToLower() == "truediv-engine.exe")
        {
            if (Array.IndexOf(args, "preso") >= 0) { Thread.Sleep(120000); return 9; }
            Console.OpenStandardInput().CopyTo(Stream.Null);
            Thread.Sleep(1500); // gravando o mapa em andamento
            File.WriteAllText(Path.Combine(dir, "limpo.txt"), "gravou");
            return 0;
        }
        stubborn = Array.IndexOf(args, "teimoso") >= 0;
        slow = Array.IndexOf(args, "lento") >= 0;
        if (Array.IndexOf(args, "so") < 0)
        {
            var info = new ProcessStartInfo(Path.Combine(dir, @"resources\engine\truediv-engine.exe"), Array.IndexOf(args, "preso") >= 0 ? "preso" : "");
            info.UseShellExecute = false; info.RedirectStandardInput = true; info.CreateNoWindow = true;
            Process.Start(info);
        }
        var c = new WNDCLASS { proc = keep, name = "Chrome_WidgetWin_1" };
        RegisterClassW(ref c);
        CreateWindowExW(0, "Chrome_WidgetWin_1", "x", 0, 0, 0, 10, 10, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero); // sem WS_VISIBLE
        MSG msg;
        while (GetMessageW(out msg, IntPtr.Zero, 0, 0) > 0) DispatchMessageW(ref msg);
        return 0;
    }
}
