"""
sync-skills.py
Mirrors the Claude skills into Hermes, one way:
    ~/.claude/skills  ->  <LOCALAPPDATA>/hermes/skills

- A skill is a direct subfolder with a SKILL.md. Names that start with "." or "_"
  (trash, backups, git) and "synced" are not skills.
- If the skill folder is a link to a project, only the files that Git tracks are copied.
- Nothing is written through a link, and a file that was changed in Hermes is
  reported instead of overwritten. To take the Claude version, delete the Hermes file.
- Runs as a Hermes cron job. It prints only when something was copied or when the
  report changed, so empty output = nothing to say.

    sync-skills.py --dry-run    show what would happen, write nothing
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path.home() / ".claude" / "skills"
HERMES = Path(os.environ["LOCALAPPDATA"]) / "hermes"
MIRROR = HERMES / "skills"
STATE = HERMES / "scripts" / "sync-skills.state.json"

SKIP_SKILLS = {"synced"}
SKIP_DIRS = {"__pycache__", "node_modules", "venv"}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def same_place(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def is_wanted(rel):
    return ".bak" not in rel.name and not any(p.startswith(".") or p in SKIP_DIRS for p in rel.parts)


def skill_files(folder):
    if folder.is_symlink():
        real = Path(os.path.realpath(folder))
        listing = subprocess.run(
            ["git", "-C", str(real), "ls-files", "-z"], capture_output=True, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        names = listing.stdout.split("\0") if listing.returncode == 0 else []
        found = [Path(n) for n in names if n and (real / n).is_file()]
        if Path("SKILL.md") not in found:
            found.append(Path("SKILL.md"))
    else:
        found = []
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
            found += [(Path(root) / f).relative_to(folder) for f in files]
    return sorted(rel for rel in found if is_wanted(rel))


def sync_skill(src_dir, seen, report, dry_run):
    name = src_dir.name
    dst_dir = MIRROR / name
    if same_place(src_dir, dst_dir):
        return []
    if dst_dir.is_symlink():
        report.append(f"{name}: the Hermes folder is a link to another place, skipped")
        return []
    dst_skill = dst_dir / "SKILL.md"
    if dst_skill.is_symlink():
        if not same_place(src_dir / "SKILL.md", dst_skill):
            report.append(f"{name}: the Hermes SKILL.md is a link to another file, skipped")
        return []

    copied = []
    for rel in skill_files(src_dir):
        src, dst, key = src_dir / rel, dst_dir / rel, f"{name}/{rel.as_posix()}"
        src_hash = sha256(src)
        if os.path.lexists(dst):
            if os.path.realpath(dst) != os.path.join(os.path.realpath(dst_dir), rel):
                if not same_place(src, dst):
                    report.append(f"{key}: a link in Hermes, skipped")
                continue
            dst_hash = sha256(dst)
            if dst_hash == src_hash:
                seen[key] = src_hash
                continue
            last = seen.get(key)
            if dst_hash != last if last else dst.stat().st_mtime > src.stat().st_mtime:
                report.append(f"{key}: changed in Hermes, not overwritten")
                continue
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            seen[key] = src_hash
        copied.append(rel.as_posix())
    return copied


def main():
    dry_run = "--dry-run" in sys.argv
    if not SOURCE.is_dir():
        print(f"[sync-skills] SOURCE not found: {SOURCE}")
        return
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = {}
    before = json.dumps(state, sort_keys=True)
    seen = state.setdefault("files", {})
    report = []

    skills = [
        d for d in sorted(SOURCE.iterdir())
        if not d.name.startswith((".", "_")) and d.name not in SKIP_SKILLS and (d / "SKILL.md").is_file()
    ]
    for skill in skills:
        try:
            copied = sync_skill(skill, seen, report, dry_run)
        except OSError as e:
            report.append(f"{skill.name}: {e}")
            continue
        if copied:
            shown = ", ".join(copied[:5]) + (f" and {len(copied) - 5} more" if len(copied) > 5 else "")
            print(f"[sync-skills] {'WOULD COPY' if dry_run else 'COPIED'} {skill.name}: {shown}")

    names = {s.name for s in skills}
    for gone in sorted({key.split("/")[0] for key in seen} - names):
        if (MIRROR / gone).exists():
            report.append(f"{gone}: no longer in Claude, still in Hermes")
        else:
            for key in [k for k in seen if k.split("/")[0] == gone]:
                del seen[key]

    if report != state.get("report", []):
        print("\n".join(f"[sync-skills] REPORT {line}" for line in report) or "[sync-skills] REPORT nothing open any more")
        state["report"] = report
    if not dry_run and json.dumps(state, sort_keys=True) != before:
        new = STATE.with_suffix(".new")
        new.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        new.replace(STATE)


if __name__ == "__main__":
    main()
