#!/usr/bin/env python3
"""Manage the Claude Code spinner verbs (the line shown while Claude works).

Commands:
  list                      Show the bundled presets as JSON.
  apply --preset ID[,ID...] Install one bundled preset, or several merged into one list.
                            A prefix such as "vocab" selects every "vocab-*" preset.
  apply --file PATH         Install a custom list (one line per verb).
  status                    Show what is installed now.
  restore                   Put back the spinnerVerbs value from before waitwise.

Options for apply:
  --mode replace|append     replace hides the default verbs (default: replace).

Options for apply and restore:
  --all-configs             Do it in every Claude Code config folder that this
                            script finds (see "other_config_dirs" in status).

Only the "spinnerVerbs" key in settings.json is changed. The previous value is
saved once, so "restore" can put it back.
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PRESETS_DIR = PLUGIN_ROOT / "presets"
# Claude Code adds "… (1m 05s · ↓ 1.2k tokens)" after the line. A longer line
# wraps on an 80-column terminal, and the text jumps while the counter grows.
MAX_LEN = 50


_target = None  # The config folder to change, when --all-configs is used.


def current_config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def config_dir():
    return _target or current_config_dir()


def found_config_dirs():
    """The current config folder, then ~/.claude and every ~/.claude-* folder with a settings.json."""
    home = Path.home()
    candidates = [current_config_dir(), home / ".claude"] + sorted(home.glob(".claude-*"))
    out, seen = [], set()
    for d in candidates:
        if not (d.is_dir() and (d / "settings.json").is_file()) and d != current_config_dir():
            continue
        key = d.resolve()
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def settings_path():
    return config_dir() / "settings.json"


def state_path():
    return config_dir() / "waitwise-state.json"


def fail(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def read_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"{path} is not valid JSON ({e}). Nothing was changed.")


def write_json_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".waitwise-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def load_lines(path):
    lines = []
    seen = set()
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip().rstrip(".!")
        if line and line not in seen:
            seen.add(line)
            lines.append(line)
    if not lines:
        fail(f"{path} has no lines.")
    return lines


def presets():
    out = []
    for d in sorted(PRESETS_DIR.iterdir()):
        meta_file, lines_file = d / "preset.json", d / "lines.txt"
        if not (meta_file.exists() and lines_file.exists()):
            continue
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        meta["id"] = d.name
        meta["count"] = len(load_lines(lines_file))
        out.append(meta)
    return out


def expand_ids(ids):
    """A prefix such as "vocab" stands for every preset whose id starts with "vocab-"."""
    out = []
    for i in ids:
        matches = sorted(d.name for d in PRESETS_DIR.glob(f"{i}-*") if (d / "lines.txt").exists())
        if not (PRESETS_DIR / i / "lines.txt").exists() and matches:
            out.extend(matches)
        else:
            out.append(i)
    return list(dict.fromkeys(out))


def cmd_list(_):
    print(json.dumps(presets(), indent=2, ensure_ascii=False))


def cmd_apply(args):
    if bool(args.preset) == bool(args.file):
        fail("use exactly one of --preset or --file.")
    if args.preset:
        ids = expand_ids(i.strip() for i in args.preset.split(",") if i.strip())
        lines_files = [PRESETS_DIR / i / "lines.txt" for i in ids]
        for i, f in zip(ids, lines_files):
            if not f.exists():
                known = ", ".join(p["id"] for p in presets())
                fail(f"unknown preset '{i}'. Presets: {known}")
        source = f"preset:{','.join(ids)}"
    else:
        lines_files = [Path(args.file).expanduser()]
        if not lines_files[0].exists():
            fail(f"{lines_files[0]} does not exist.")
        source = f"file:{lines_files[0].resolve()}"
    lines = list(dict.fromkeys(l for f in lines_files for l in load_lines(f)))
    too_long = [l for l in lines if len(l) > MAX_LEN]
    if too_long:
        fail(f"{len(too_long)} lines are over {MAX_LEN} characters, for example: {too_long[0]!r}. "
             "A longer line wraps on an 80-column terminal and jumps while the spinner runs. "
             "Shorten them. Nothing was changed.")

    settings = read_json(settings_path(), {})
    state = read_json(state_path(), None)
    if state is None:
        # First install: keep the value from before waitwise for "restore".
        state = {"previous": settings.get("spinnerVerbs")}
    state["source"] = source
    state["mode"] = args.mode
    state["count"] = len(lines)

    settings["spinnerVerbs"] = {"mode": args.mode, "verbs": lines}
    write_json_atomic(settings_path(), settings)
    write_json_atomic(state_path(), state)

    print(f"Installed {len(lines)} lines from {source} (mode: {args.mode}) into {settings_path()}")


def cmd_status(_):
    settings = read_json(settings_path(), {})
    state = read_json(state_path(), None)
    sv = settings.get("spinnerVerbs")
    print(json.dumps({
        "settings": str(settings_path()),
        "other_config_dirs": [str(d) for d in found_config_dirs()[1:]],
        "installed_by_waitwise": state is not None,
        "source": state and state.get("source"),
        "mode": sv and sv.get("mode"),
        "count": sv and len(sv.get("verbs", [])),
        "sample": sv and sv.get("verbs", [])[:3],
    }, indent=2, ensure_ascii=False))


def cmd_restore(args):
    state = read_json(state_path(), None)
    if state is None:
        if args.all_configs:
            print(f"Nothing to restore in {config_dir()}")
            return
        fail("waitwise has not installed anything, so there is nothing to restore.")
    settings = read_json(settings_path(), {})
    if state.get("previous") is None:
        settings.pop("spinnerVerbs", None)
    else:
        settings["spinnerVerbs"] = state["previous"]
    write_json_atomic(settings_path(), settings)
    state_path().unlink()
    print(f"Restored the spinner verbs from before waitwise in {settings_path()}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(func=cmd_list)
    a = sub.add_parser("apply")
    a.add_argument("--preset")
    a.add_argument("--file")
    a.add_argument("--mode", choices=["replace", "append"], default="replace")
    a.add_argument("--all-configs", action="store_true")
    a.set_defaults(func=cmd_apply)
    sub.add_parser("status").set_defaults(func=cmd_status)
    r = sub.add_parser("restore")
    r.add_argument("--all-configs", action="store_true")
    r.set_defaults(func=cmd_restore)
    args = p.parse_args()
    if getattr(args, "all_configs", False):
        global _target
        for d in found_config_dirs():
            _target = d
            args.func(args)
    else:
        args.func(args)


if __name__ == "__main__":
    main()
