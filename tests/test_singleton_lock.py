"""
Task 1.2 QA: RPA 进程单例锁功能测试

直接测试 fcntl.flock 在锁文件上的行为，不依赖数据库或 RPA 完整初始化。
"""

import fcntl
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LOCK_DIR = Path(tempfile.mkdtemp(prefix="rpa_lock_test_"))
LOCK_FILE = LOCK_DIR / "test_rpa.lock"

results = []


def report(scenario: str, passed: bool, detail: str = ""):
    status = "PASS" if passed else "FAIL"
    results.append((scenario, passed, detail))
    print(f"[{status}] {scenario}")
    if detail:
        print(f"       {detail}")


def acquire_lock(lock_path: Path):
    """Mimic BaseRPABridge._acquire_singleton_lock logic."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = open(lock_path, "w")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fd.write(str(time.time()))
    fd.flush()
    return fd


# ── Scenario A: Single instance acquires lock successfully ──


def test_scenario_a():
    print("\n=== Scenario A: Single instance acquires lock ===")
    try:
        fd = acquire_lock(LOCK_FILE)
        # Verify lock file exists
        assert LOCK_FILE.exists(), "Lock file should exist"
        # Verify file is locked by trying from same process (non-blocking)
        # Note: flock is per-fd, same process can re-lock on a new fd
        # We just verify the fd is valid and file has content
        assert not fd.closed, "File descriptor should be open"
        content = LOCK_FILE.read_text()
        assert len(content) > 0, "Lock file should contain timestamp"
        report("A: Single instance acquires lock", True)
    except Exception as e:
        report("A: Single instance acquires lock", False, str(e))
    finally:
        if "fd" in dir() and fd and not fd.closed:
            fcntl.flock(fd, fcntl.LOCK_UN)
            fd.close()
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()


# ── Scenario B: Second instance fails to acquire lock ──

CHILD_SCRIPT_B = """
import fcntl
import sys
import time

lock_path = sys.argv[1]
fd = open(lock_path, "w")
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # If we get here, lock was acquired (unexpected in second process)
    print("ACQUIRED")
    fd.write(str(time.time()))
    fd.flush()
    fcntl.flock(fd, fcntl.LOCK_UN)
    fd.close()
    sys.exit(0)
except OSError:
    print("BLOCKED")
    fd.close()
    sys.exit(1)
"""


def test_scenario_b():
    print("\n=== Scenario B: Second instance fails to acquire lock ===")
    fd = None
    try:
        fd = acquire_lock(LOCK_FILE)

        # Launch child process that tries to acquire the same lock
        proc = subprocess.run(
            [sys.executable, "-c", CHILD_SCRIPT_B, str(LOCK_FILE)],
            capture_output=True,
            text=True,
            timeout=10,
        )

        child_output = proc.stdout.strip()
        if proc.returncode == 1 and child_output == "BLOCKED":
            report("B: Second instance blocked", True)
        else:
            report(
                "B: Second instance blocked",
                False,
                f"returncode={proc.returncode}, stdout={child_output}, stderr={proc.stderr.strip()}",
            )
    except Exception as e:
        report("B: Second instance blocked", False, str(e))
    finally:
        if fd and not fd.closed:
            fcntl.flock(fd, fcntl.LOCK_UN)
            fd.close()
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()


# ── Scenario C: Lock released after normal process exit ──

CHILD_SCRIPT_C_HOLDER = """
import fcntl
import sys
import time

lock_path = sys.argv[1]
fd = open(lock_path, "w")
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
fd.write(str(time.time()))
fd.flush()
print("HOLDING")
# Exit normally — fd closes, lock releases
sys.exit(0)
"""


def test_scenario_c():
    print("\n=== Scenario C: Lock released after normal exit ===")
    try:
        # First process acquires and exits
        proc1 = subprocess.run(
            [sys.executable, "-c", CHILD_SCRIPT_C_HOLDER, str(LOCK_FILE)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert proc1.returncode == 0, f"Holder process failed: {proc1.stderr}"

        # Second process should now acquire successfully
        proc2 = subprocess.run(
            [sys.executable, "-c", CHILD_SCRIPT_B, str(LOCK_FILE)],
            capture_output=True,
            text=True,
            timeout=10,
        )

        child_output = proc2.stdout.strip()
        if proc2.returncode == 0 and child_output == "ACQUIRED":
            report("C: Lock released after normal exit", True)
        else:
            report(
                "C: Lock released after normal exit",
                False,
                f"returncode={proc2.returncode}, stdout={child_output}, stderr={proc2.stderr.strip()}",
            )
    except Exception as e:
        report("C: Lock released after normal exit", False, str(e))
    finally:
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()


# ── Scenario D: Lock released after kill -9 ──

CHILD_SCRIPT_D_HOLDER = """
import fcntl
import os
import sys
import time

lock_path = sys.argv[1]
fd = open(lock_path, "w")
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
fd.write(str(os.getpid()))
fd.flush()
print(os.getpid(), flush=True)
# Sleep long enough to be killed
time.sleep(60)
"""


def test_scenario_d():
    print("\n=== Scenario D: Lock released after kill -9 ===")
    proc = None
    try:
        # Start holder process
        proc = subprocess.Popen(
            [sys.executable, "-c", CHILD_SCRIPT_D_HOLDER, str(LOCK_FILE)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        # Wait for it to print its PID (meaning lock is held)
        pid_line = proc.stdout.readline().strip()
        assert pid_line.isdigit(), f"Expected PID, got: {pid_line}"
        holder_pid = int(pid_line)

        # Verify lock is held (second process should fail)
        check1 = subprocess.run(
            [sys.executable, "-c", CHILD_SCRIPT_B, str(LOCK_FILE)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert check1.returncode == 1, "Lock should be held before kill"

        # Kill -9
        os.kill(holder_pid, signal.SIGKILL)
        proc.wait(timeout=5)

        # Small delay to let OS clean up
        time.sleep(0.2)

        # Now second process should acquire lock
        check2 = subprocess.run(
            [sys.executable, "-c", CHILD_SCRIPT_B, str(LOCK_FILE)],
            capture_output=True,
            text=True,
            timeout=10,
        )

        child_output = check2.stdout.strip()
        if check2.returncode == 0 and child_output == "ACQUIRED":
            report("D: Lock released after kill -9", True)
        else:
            report(
                "D: Lock released after kill -9",
                False,
                f"returncode={check2.returncode}, stdout={child_output}, stderr={check2.stderr.strip()}",
            )
    except Exception as e:
        report("D: Lock released after kill -9", False, str(e))
    finally:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()


# ── Run all ──

if __name__ == "__main__":
    test_scenario_a()
    test_scenario_b()
    test_scenario_c()
    test_scenario_d()

    # Cleanup temp dir
    if LOCK_DIR.exists():
        import shutil

        shutil.rmtree(LOCK_DIR, ignore_errors=True)

    # Summary
    print("\n" + "=" * 50)
    print("SUMMARY")
    print("=" * 50)
    all_passed = True
    for scenario, passed, detail in results:
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {scenario}")
        if not passed:
            all_passed = False

    print("=" * 50)
    if all_passed:
        print("OVERALL: PASS")
    else:
        print("OVERALL: FAIL")
    print("=" * 50)

    sys.exit(0 if all_passed else 1)
