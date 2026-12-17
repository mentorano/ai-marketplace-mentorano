"""Load and merge the 3amigos config: default < user < project < run, key by key.

User config: <home>/.claude/3amigos/config.json. Project config: <main checkout>/.claude/3amigos.local.json,
where the main checkout is the parent of `git rev-parse --path-format=absolute --git-common-dir` only when
that dir's basename is `.git`; a linked worktree therefore reads its main checkout's file. load() never
prints and never raises: a file that is not valid JSON, an unknown key or a bad value is left out for that
key and named in "errors" as "<file>: <problem>". The config holds names and paths only, never a key or a
token, and an error message names keys but never echoes a value from the file.
"""
import copy
import json
import os
import re
import subprocess

POOL = ("codex", "gemini", "opus", "fable")
EXTERNAL = ("codex", "gemini")
EFFORTS = ("low", "medium", "high")  # Gemini thinkingLevel
CODEX_EFFORTS = ("low", "medium", "high", "xhigh")  # Codex model_reasoning_effort
AGENT_EFFORTS = ("low", "medium", "high", "xhigh", "max")  # the effort of a Claude Agent call
FALLBACKS = ("vertex", "key", "none")
USER_FILE = os.path.join(".claude", "3amigos", "config.json")
PROJECT_FILE = os.path.join(".claude", "3amigos.local.json")
NO_MAIN_CHECKOUT = "none (no main checkout)"
# The plugin version whose DEFAULTS these are; the setup writes it as "setup_defaults". Bump it with
# plugin.json whenever a default below changes, so a config shows which defaults it was set up with.
DEFAULTS_VERSION = "0.9.0"

DEFAULTS = {
    "panel": ["codex", "gemini", "fable"],
    "codex": {"model": "gpt-6.3-astra", "effort": "medium"},
    "opus": {"effort": "high"},  # the Agent model alias "opus"; only its effort is set here
    "fable": {"effort": "medium"},  # the Agent model alias "fable"; the stand-ins use it too
    "gemini": {
        "agy": True,
        "model": "gemini-4-neon",
        "model_fallback": "gemini-4-argon",
        "effort": "medium",
        "fallback": "none",
        "vertex": {"project": None, "location": "global"},
        "key_env": "GEMINI_API_KEY",
        "key_dotenv": None,
    },
}
META_KEYS = ("version", "updated", "setup_defaults")  # written by the setup, not merged
SECTIONS = ("codex", "opus", "fable", "gemini")


def validate_panel(names):
    """"" for exactly three different names from POOL, else the reason."""
    if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) for n in names):
        return "panel must be a list of voter names"
    if any(n not in POOL for n in names):
        return f"unknown voter name; the pool is {', '.join(POOL)}"
    if len(names) != 3 or len(set(names)) != 3:
        return f"a panel is exactly three different voters from {', '.join(POOL)}"
    return ""


def _non_empty(v):
    return isinstance(v, str) and v.strip() != ""


def _env_name(v):
    return isinstance(v, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v) is not None


CHECKS = {  # dotted key -> (is valid, what a valid value is)
    "codex.model": (_non_empty, "a model id"),
    "codex.effort": (lambda v: v in CODEX_EFFORTS, "one of " + ", ".join(CODEX_EFFORTS)),
    "opus.effort": (lambda v: v in AGENT_EFFORTS, "one of " + ", ".join(AGENT_EFFORTS)),
    "fable.effort": (lambda v: v in AGENT_EFFORTS, "one of " + ", ".join(AGENT_EFFORTS)),
    "gemini.agy": (lambda v: isinstance(v, bool), "true or false"),
    "gemini.model": (_non_empty, "a model name"),
    "gemini.model_fallback": (_non_empty, "a model name"),
    "gemini.effort": (lambda v: v in EFFORTS, "one of " + ", ".join(EFFORTS)),
    "gemini.fallback": (lambda v: v in FALLBACKS, "one of " + ", ".join(FALLBACKS)),
    "gemini.vertex.project": (lambda v: v is None or _non_empty(v), "a cloud project id or null"),
    "gemini.vertex.location": (_non_empty, "a location"),
    "gemini.key_env": (_env_name, "an environment variable name"),
    "gemini.key_dotenv": (lambda v: v is None or _non_empty(v), "a file path or null"),
}


def project_root(cwd):
    """The main checkout of the git repo at cwd, or None (not a repo, or a git dir not named .git)."""
    try:
        res = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    common = res.stdout.strip()
    if res.returncode != 0 or not common:
        return None
    common = os.path.normpath(common)
    return os.path.dirname(common) if os.path.basename(common) == ".git" else None


def read_file(path, errors):
    """The file's top-level object, or {} when it is missing or broken (broken goes to errors)."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        if os.path.lexists(path):  # a link whose target is gone is broken, not absent
            errors.append(f"{path}: cannot read (broken link)")
        return {}
    except (ValueError, RecursionError) as exc:
        errors.append(f"{path}: not valid JSON ({type(exc).__name__})")
        return {}
    except OSError as exc:
        errors.append(f"{path}: cannot read ({type(exc).__name__})")
        return {}
    if not isinstance(data, dict):
        errors.append(f"{path}: the config must be a JSON object")
        return {}
    return data


def flatten(data, path, errors):
    """{dotted key: value} of the valid values in one config object; every problem goes to errors."""
    out = {}
    for key, val in data.items():
        if key in META_KEYS:
            why = _meta_problem(key, val)
            if why:
                errors.append(f"{path}: {why}")
        elif key == "panel":
            why = validate_panel(val)
            if why:
                errors.append(f"{path}: panel: {why}")
            else:
                out["panel"] = list(val)
        elif key in SECTIONS:
            _flatten_section(val, key, DEFAULTS[key], path, errors, out)
        else:
            errors.append(f"{path}: unknown key {key!r}")
    return out


def _meta_problem(key, val):
    """"" for a valid meta value, else the problem; a meta key is checked but not merged."""
    if key == "version" and (type(val) is not int or val != 1):  # bool is an int
        return "version must be 1"
    if key == "setup_defaults" and not _non_empty(val):
        return "setup_defaults must be a plugin version"
    return ""


def _flatten_section(section, prefix, default, path, errors, out):
    if not isinstance(section, dict):
        errors.append(f"{path}: {prefix} must be an object")
        return
    for key, val in section.items():
        dotted = f"{prefix}.{key}"
        if key not in default:
            errors.append(f"{path}: unknown key {dotted!r}")
        elif isinstance(default[key], dict):
            _flatten_section(val, dotted, default[key], path, errors, out)
        elif CHECKS[dotted][0](val):
            out[dotted] = val
        else:
            errors.append(f"{path}: {dotted} must be {CHECKS[dotted][1]}")


def _set(cfg, dotted, val):
    node = cfg
    *parents, last = dotted.split(".")
    for part in parents:
        node = node[part]
    node[last] = val


def _default_keys(node, prefix=""):
    for key, val in node.items():
        dotted = f"{prefix}{key}"
        if isinstance(val, dict):
            yield from _default_keys(val, dotted + ".")
        else:
            yield dotted


# The model and effort keys a user config gets once, from DEFAULTS, when it has no "setup_defaults".
MODEL_KEYS = ("codex.model", "codex.effort", "opus.effort", "fable.effort",
              "gemini.model", "gemini.model_fallback", "gemini.effort")


def _has(data, dotted):
    node = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def _default(dotted):
    node = DEFAULTS
    for part in dotted.split("."):
        node = node[part]
    return node


def fill_model_defaults(path):
    """Writes the missing MODEL_KEYS of the DEFAULTS into an existing user config, once.

    Once means: only a config without "setup_defaults"; the file then gets "setup_defaults":
    DEFAULTS_VERSION, so a later default change never touches it again. A value already in the
    file is never changed. A missing, unreadable or invalid file is left alone (load() reports
    it). A symlinked config is written through the link, with the file's mode kept. Returns
    (dotted keys written, "") or ([], why) when the write failed; never raises.
    """
    path = os.path.realpath(path)
    data = _config_to_fill(path)
    if data is None:
        return [], ""
    added = _add_model_defaults(data)
    try:
        _write_json_atomically(path, data)
    except (OSError, ValueError) as exc:  # ValueError: a lone surrogate in the file cannot be encoded
        return [], f"cannot write ({type(exc).__name__})"
    return added, ""


def _config_to_fill(path):
    """The user config object when it is valid and has no "setup_defaults" yet, else None."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or "setup_defaults" in data or flatten_errors(data, path):
        return None
    return data


def _add_model_defaults(data):
    """Adds each missing MODEL_KEYS default and "setup_defaults" to data; returns the keys added."""
    added = [k for k in MODEL_KEYS if not _has(data, k)]
    for dotted in added:
        *parents, last = dotted.split(".")
        node = data
        for part in parents:
            node = node.setdefault(part, {})
        node[last] = _default(dotted)
    data["setup_defaults"] = DEFAULTS_VERSION
    return added


def _write_json_atomically(path, data):
    """Replaces path with data through a temp file beside it, keeping the file's mode."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        os.replace(tmp, path)
    except (OSError, ValueError):
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def user_setup_defaults(path):
    """The "setup_defaults" of the user config at path, or None."""
    data = read_file(path, []) if path else {}
    value = data.get("setup_defaults")
    return value if _non_empty(value) else None


def flatten_errors(data, path):
    """The problems flatten() finds in one config object."""
    errors = []
    flatten(data, path, errors)
    return errors


def load(cwd=None, home=None, panel=None):
    """The effective config dict: panel, external, codex, opus, fable, gemini, sources, files,
    defaults_version, setup_defaults (of the user config, or None), project_root, errors."""
    errors = []
    cfg = copy.deepcopy(DEFAULTS)
    sources = {k: "default" for k in _default_keys(DEFAULTS)}
    try:
        home = home or os.environ.get("HOME") or os.path.expanduser("~")
        root = project_root(cwd or os.getcwd())
        user_path = os.path.join(home, USER_FILE)
        project_path = os.path.join(root, PROJECT_FILE) if root else None
        layers = [("user", user_path)] + ([("project", project_path)] if project_path else [])
        for source, path in layers:
            for dotted, val in flatten(read_file(path, errors), path, errors).items():
                _set(cfg, dotted, val)
                sources[dotted] = source
        if panel is not None:
            why = validate_panel(panel)
            if why:
                errors.append(f"--panel: {why}")
            else:
                cfg["panel"], sources["panel"] = list(panel), "run"
    except Exception as exc:  # the loader never raises; the caller exits 2 on errors
        errors.append(f"config: unexpected {type(exc).__name__}")
        root, user_path, project_path = None, "", None
    cfg["external"] = [n for n in cfg["panel"] if n in EXTERNAL]
    cfg["sources"] = sources
    cfg["files"] = {"user": user_path, "project": project_path or NO_MAIN_CHECKOUT}
    cfg["defaults_version"] = DEFAULTS_VERSION
    cfg["setup_defaults"] = user_setup_defaults(user_path)
    cfg["project_root"] = root
    cfg["errors"] = errors
    return cfg
