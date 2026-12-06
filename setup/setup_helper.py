"""setup_helper.py - Python side of the one-time setup (called by Make-Bundle.ps1 and Setup.ps1).

Commands:
  backup-dbs  SRC_DIR DST_DIR            consistent SQLite copies (online-backup API, WAL included) + verify
  get-config  CONFIG KEY [--mask]        print one config.json value (masked for secrets)
  set-config  CONFIG KEY VALUE           set one config.json value (keeps every other key)
  restore-claude SRC_DIR NEW_PROJECT CLAUDE_HOME --old OLD_PROJECT [--old-data D --new-data D]
                                         copy chat transcripts + memory into CLAUDE_HOME/projects,
                                         re-pointing old paths to the new install
  claude-dir PROJECT                     print Claude Code's folder name for a project path
"""
import json
import os
import re
import shutil
import sqlite3
import sys

DB_NAMES = ("trading.db", "nifty_options.db")
EXTRA_FILES = ("actions.log",)


def backup_dbs(src_dir, dst_dir):
    os.makedirs(dst_dir, exist_ok=True)
    for name in DB_NAMES:
        src, dst = os.path.join(src_dir, name), os.path.join(dst_dir, name)
        if not os.path.exists(src):
            print(f"  (no {name} in {src_dir}, skipped)")
            continue
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(dst + suffix):
                os.remove(dst + suffix)
        s, d = sqlite3.connect(src, timeout=30), sqlite3.connect(dst)
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
        s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
        d = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
        tables = [r[0] for r in s.execute("select name from sqlite_master where type='table'")]
        rows = sum(d.execute(f'select count(*) from "{t}"').fetchone()[0] for t in tables)
        check = d.execute("pragma quick_check").fetchone()[0]
        s.close()
        d.close()
        if check != "ok":
            sys.exit(f"  {name}: integrity check FAILED ({check})")
        print(f"  {name}: {len(tables)} tables, {rows:,} rows, integrity ok, {os.path.getsize(dst) / 1e6:,.0f} MB")
    for extra in EXTRA_FILES:
        if os.path.exists(os.path.join(src_dir, extra)):
            shutil.copy2(os.path.join(src_dir, extra), os.path.join(dst_dir, extra))


def _load(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def get_config(path, key, mask=False):
    v = str(_load(path).get(key) or "")
    if mask and v:
        v = v[:4] + "..." + v[-3:] if len(v) > 9 else "***"
    print(v)


def set_config(path, key, value):
    cfg = _load(path) if os.path.exists(path) else {}
    cfg[key] = value
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")


def claude_dir_name(project):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(project))


def _path_pairs(old, new):
    """The same Windows path as it appears inside chat transcripts and notes."""
    pairs = []
    for sep in ("\\\\", "\\\\\\\\", "/", "\\"):
        o, n = old.replace("\\", sep), new.replace("\\", sep)
        pairs += [(o, n), (o[0].lower() + o[1:], n)]
    if len(old) > 2 and old[1] == ":" and len(new) > 2 and new[1] == ":":  # git-bash spelling /c/Users/...
        bo = "/" + old[0].lower() + old[2:].replace("\\", "/")
        bn = "/" + new[0].lower() + new[2:].replace("\\", "/")
        pairs.append((bo, bn))
    # longest first, so a plain-backslash pass never splits an escaped one
    return sorted({p for p in pairs if p[0] != p[1]}, key=lambda p: -len(p[0]))


def restore_claude(src_dir, new_project, claude_home, old_project, old_data=None, new_data=None):
    if not os.path.isdir(src_dir):
        print("  no Claude chat in the bundle, skipped")
        return
    pairs = _path_pairs(old_project, os.path.abspath(new_project))
    if old_data and new_data and os.path.abspath(old_data) != os.path.abspath(new_data):
        pairs += _path_pairs(old_data, os.path.abspath(new_data))
    dst_dir = os.path.join(claude_home, "projects", claude_dir_name(new_project))
    os.makedirs(dst_dir, exist_ok=True)

    def rewrite(text):
        for a, b in pairs:
            text = text.replace(a, b)
        return text

    for root, _dirs, files in os.walk(src_dir):
        rel = os.path.relpath(root, src_dir)
        out_root = os.path.normpath(os.path.join(dst_dir, rel))
        os.makedirs(out_root, exist_ok=True)
        for fn in files:
            src, dst = os.path.join(root, fn), os.path.join(out_root, fn)
            if os.path.exists(dst) and not fn.endswith(".md"):
                continue                      # never overwrite a chat that already exists here
            if fn.endswith(".jsonl"):
                with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8", newline="\n") as o:
                    for line in f:
                        raw = line.rstrip("\n")
                        new = rewrite(raw)
                        try:
                            json.loads(new)
                        except ValueError:
                            new = raw         # keep a line as-is if rewriting would break it
                        o.write(new + "\n")
            elif fn.endswith(".md"):
                with open(src, encoding="utf-8") as f:
                    text = rewrite(f.read())
                with open(dst, "w", encoding="utf-8", newline="\n") as o:
                    o.write(text)
            else:
                shutil.copy2(src, dst)
    chats = [f[:-6] for f in os.listdir(dst_dir) if f.endswith(".jsonl")]
    print(f"  restored {len(chats)} chat(s) to {dst_dir}")
    for c in chats:
        print(f"    claude --resume {c}")


def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "backup-dbs":
        backup_dbs(*args[:2])
    elif cmd == "get-config":
        get_config(args[0], args[1], mask="--mask" in args)
    elif cmd == "set-config":
        set_config(*args[:3])
    elif cmd == "claude-dir":
        print(claude_dir_name(args[0]))
    elif cmd == "restore-claude":
        opts = {args[i]: args[i + 1] for i in range(3, len(args) - 1, 2)}
        restore_claude(args[0], args[1], args[2], opts["--old"], opts.get("--old-data"), opts.get("--new-data"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
