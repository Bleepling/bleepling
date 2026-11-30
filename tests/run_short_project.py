"""Run the synthetic two-day acceptance test with an enforced wall-clock limit."""

import os
import subprocess
import sys
from pathlib import Path


def private_desktop():
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes as w

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPVOID, w.DWORD, w.DWORD, w.LPVOID]
    user.CreateDesktopW.restype = w.HANDLE
    user.SetThreadDesktop.argtypes = [w.HANDLE]
    desktop = user.CreateDesktopW(f"BleeplingTests{os.getpid()}", None, None, 0, 0x1FF, None)
    if not desktop or not user.SetThreadDesktop(desktop):
        raise ctypes.WinError(ctypes.get_last_error())


if __name__ == "__main__":
    if "--worker" in sys.argv:
        # Die GUI-Tests erzeugen ihre Fenster auf einem eigenen Windows-Desktop. Der Wechsel muss vor dem Aufbau der Fenster erfolgen.
        private_desktop()
        import unittest

        suite = unittest.defaultTestLoader.discover(str(Path(__file__).parent))
        sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
    env = dict(os.environ, HF_HUB_OFFLINE="1", OMP_NUM_THREADS="2")
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    if "--screenshots" in sys.argv:
        env["BLEEPLING_TEST_IMAGES"] = "1"
    with subprocess.Popen(
        [sys.executable, __file__, "--worker"],
        env=env,
        creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
        start_new_session=os.name != "nt",
    ) as worker:
        try:
            sys.exit(worker.wait(timeout=150))
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(worker.pid)], capture_output=True)
            else:
                import signal

                os.killpg(worker.pid, signal.SIGKILL)
            sys.exit("Zeitlimit von 150 Sekunden überschritten.")
