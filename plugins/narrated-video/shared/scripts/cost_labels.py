"""Cost labels of a Vertex AI request: Cloud Billing splits the spend by them.

Put vertex_labels(feature) in the "labels" field of the request body, next to "contents". Only Vertex
takes it: the Gemini Developer API (an API key) has no such field. Google keeps at most 1000 different
values per key for a whole billing account, so no value may come from a date, a run, a file or a
worktree. narrated-video and 3amigos are installed apart and each carry this same file.
"""
import getpass
import re
import subprocess
from pathlib import Path

UNKNOWN = "unknown"
GIT_TIMEOUT = 2


def label_value(text):
    """The text in the only form Google accepts: a-z, 0-9, _ and -, at most 63 characters."""
    return re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-")[:63] or UNKNOWN


def git(*args):
    """One line of git's answer in the current directory, "" on any failure: a label never stops a call."""
    try:
        res = subprocess.run(["git", *args], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""


def origin_name(url):
    """The last part of the URL's path, so no login, token or query of the URL gets into a label."""
    path = re.sub(r"^.*://[^/]*", "", re.split(r"[?#;]", url)[0])
    return re.sub(r"\.git$", "", re.split(r"[/:]", path.rstrip("/"))[-1])


def project_name():
    """The repo's name in its origin URL, the same on every computer; without an origin the main
    checkout's folder, never the worktree's. "" outside a repo."""
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return ""
    folder = Path(common)
    return (origin_name(git("config", "--get", "remote.origin.url"))
            or (folder.parent.name if folder.name == ".git" else folder.stem))


def user_name():
    try:
        return getpass.getuser()
    except (ImportError, KeyError, OSError):
        return ""


def vertex_labels(feature):
    """feature names the kind of work, e.g. the plugin."""
    return {"app": label_value(project_name()), "feature": label_value(feature), "env": "dev",
            "user": label_value(user_name())}
