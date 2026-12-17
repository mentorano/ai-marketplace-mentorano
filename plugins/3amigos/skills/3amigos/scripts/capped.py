"""run_capped: one child process in its own process group, killed with its group at a time cap."""
import os
import signal
import subprocess


def run_capped(cmd, timeout, cwd=None):
    """Runs cmd in its own process group. Returns (rc, stdout, stderr) or None when killed at timeout."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=cwd, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=max(timeout, 0.1))
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:  # the group already exited
            pass
        try:
            proc.communicate(timeout=1)
        except subprocess.TimeoutExpired:  # a descendant outside the group still holds a pipe
            proc.stdout.close()
            proc.stderr.close()
            proc.wait()
        return None
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")
