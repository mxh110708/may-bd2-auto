"""Exercise the viewer's rotation and viewport policies without accessing the Windows desktop."""

import os
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main():
    source = (REPO / "tools/clone_desktop/CloneDesktop.cs").read_text(encoding="utf-8")
    # Test geometry, rotation and encoder tracking without shell, registry or COM calls.
    begin = source.index("internal sealed class RotationCheck")
    end = source.index("static bool LenovoRotation()", begin)
    guard = source[begin:end]
    begin = source.index("internal sealed class EncoderTrace")
    guard += source[begin:source.index("static readonly System.Diagnostics.Stopwatch", begin)]
    begin = source.index("public static Size FitDisplay")
    guard += source[begin:source.index("static string PolicyValue", begin)]
    compiler = (
        Path(os.environ.get("SystemRoot", "C:/Windows"))
        / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    if not compiler.exists():
        raise FileNotFoundError(compiler)
    program = """using System;
using System.Drawing;
class Check {
""" + guard + """
static int Main() {
    var trace = new EncoderTrace();
    Guid a = Guid.NewGuid(), b = Guid.NewGuid();
    if (trace.Observe(170, a, "1", "GPU") != null) return 16;
    trace.Observe(162, a, null, null);
    trace.Observe(162, b, null, null);
    if (trace.Observe(170, b, "0", "CPU") != null) return 17;
    if (trace.Observe(170, a, "1", "GPU") != "RDP AVC hardware=1, encoder=GPU") return 18;
    if (trace.Observe(170, a, "1", "GPU") != null) return 19;
    if (trace.Observe(170, a, "0", "CPU") == null) return 20;
    if (trace.Observe(170, a, "1", "GPU") == null) return 21;
    if (trace.Observe(170, null, "0", "CPU") != null) return 22;
    // Software-only startup and a brief fallback must not cause reconnection.
    var recovery = new EncoderTrace();
    recovery.Observe(162, a, null, null);
    recovery.Observe(170, a, "0", "CPU", 0);
    if (recovery.Due(180)) return 23;
    recovery.Observe(170, a, "1", "GPU", 181);
    recovery.Observe(170, a, "0", "CPU", 190);
    recovery.Observe(170, a, "1", "GPU", 191);
    if (recovery.Due(260)) return 24;
    recovery.Observe(170, a, "0", "CPU", 300);
    recovery.Observe(170, b, "1", "GPU", 350);
    if (recovery.Due(359.99) || !recovery.Due(360)) return 25;
    if (recovery.Due(599, 600) || !recovery.Due(600, 600)) return 26;
    long sec = TimeSpan.TicksPerSecond;
    if (recovery.TakeRecovery(600, sec) || recovery.TakeRecovery(602, sec)) return 27;
    if (recovery.TakeRecovery(604, 0) || recovery.TakeRecovery(606, 7*sec)) return 28;
    if (recovery.TakeRecovery(612, 13*sec) || !recovery.TakeRecovery(614, 15*sec)) return 29;
    if (recovery.TakeRecovery(616, 17*sec) || recovery.Due(1800)) return 30;
    var guard = new RotationCheck();
    DateTime t = new DateTime(2026, 12, 12, 12, 0, 0, DateTimeKind.Utc);
    if (guard.ShouldAdvance(t, t, true, true)) return 1;
    if (guard.ShouldAdvance(t, t, true, false)) return 2;
    if (guard.ShouldAdvance(t.AddSeconds(9), t, true, false)) return 3;
    var changed = t.AddSeconds(10);
    if (guard.ShouldAdvance(changed, changed, true, false)) return 4;
    if (guard.ShouldAdvance(t.AddSeconds(20), changed, false, false)) return 5;
    if (guard.ShouldAdvance(t.AddSeconds(30), changed, true, false)) return 6;
    if (!guard.ShouldAdvance(t.AddSeconds(40), changed, true, false)) return 7;
    if (guard.ShouldAdvance(t.AddMinutes(6), changed, true, false)) return 8;
    if (guard.ShouldAdvance(t.AddMinutes(7), changed, true, true)) return 9;
    if (guard.ShouldAdvance(t.AddMinutes(8), changed, true, false)) return 10;
    if (!guard.ShouldAdvance(t.AddMinutes(9), changed, true, false)) return 11;
    Size hd = new Size(1920, 1080), large = new Size(2560, 1440);
    Size screen = new Size(2560, 1600);
    if (FitDisplay(hd, screen, true) != hd) return 12;
    if (FitDisplay(hd, screen, false) != large) return 13;
    Size work = new Size(2524, 1420);
    if (FitDisplay(large, work, true) != work) return 14;
    if (FitDisplay(hd, new Size(1600, 720), true) != new Size(1280, 720)) return 15;
    return 0;
}
}
"""
    with tempfile.TemporaryDirectory(dir=REPO) as folder:
        path = Path(folder) / "Check.cs"
        path.write_text(program, encoding="utf-8")
        exe = path.with_suffix(".exe")
        subprocess.run(
            [compiler, "/nologo", "/r:System.Drawing.dll", f"/out:{exe}", path], check=True
        )
        subprocess.run([exe], check=True)


if __name__ == "__main__":
    main()
