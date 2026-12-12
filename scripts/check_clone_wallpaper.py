"""Exercise the viewer's isolated rotation policy without accessing the Windows desktop."""

import os
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main():
    source = (REPO / "tools/clone_desktop/CloneDesktop.cs").read_text(encoding="utf-8")
    # Compile only the pure state machine. No shell, registry or COM calls in this test.
    begin = source.index("internal sealed class RotationCheck")
    end = source.index("static bool LenovoRotation()", begin)
    guard = source[begin:end]
    compiler = (
        Path(os.environ.get("SystemRoot", "C:/Windows"))
        / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    if not compiler.exists():
        raise FileNotFoundError(compiler)
    program = """using System;
class Check {
""" + guard + """
static int Main() {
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
    return 0;
}
}
"""
    with tempfile.TemporaryDirectory(dir=REPO) as folder:
        path = Path(folder) / "Check.cs"
        path.write_text(program, encoding="utf-8")
        exe = path.with_suffix(".exe")
        subprocess.run([compiler, "/nologo", "/codepage:65001", f"/out:{exe}", path], check=True)
        subprocess.run([exe], check=True)


if __name__ == "__main__":
    main()
