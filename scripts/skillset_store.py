#!/usr/bin/env python3
"""Manage the council skillset store (skillsets.json).

Store location: ~/.claude/skills/council/skillsets.json (override with
the COUNCIL_STORE env var, mainly for testing).

Shape:
{
  "skillsets": {
    "<name>": {"skills": [...], "created": "<iso>", "lastModeUsed": "combined"|"best"|null}
  },
  "lastRun": {
    "type": "skillset", "name": "<name>", "mode": "...", "timestamp": "<iso>"
  } | {
    "type": "manual", "skills": [...], "mode": "...", "timestamp": "<iso>"
  } | null
}

All commands print JSON to stdout ({"ok": true, ...} on success) and exit
non-zero with {"ok": false, "error": "..."} on failure, so the orchestrator
can parse results without scraping prose.
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_STORE = Path.home() / ".claude" / "skills" / "council" / "skillsets.json"


def store_path() -> Path:
    return Path(os.environ.get("COUNCIL_STORE", str(DEFAULT_STORE)))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load() -> dict:
    path = store_path()
    if not path.exists():
        return {"skillsets": {}, "lastRun": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        fail(f"could not read store at {path}: {exc}")
    data.setdefault("skillsets", {})
    data.setdefault("lastRun", None)
    return data


def save(data: dict) -> None:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def ok(**payload) -> None:
    print(json.dumps({"ok": True, **payload}, indent=2, ensure_ascii=False))


def fail(message: str) -> None:
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.exit(1)


def parse_skills(raw: str) -> list:
    skills = [s.strip() for s in raw.split(",") if s.strip()]
    if not skills:
        fail("no skills given (expected a comma-separated list)")
    # de-dupe, preserving order
    seen, result = set(), []
    for s in skills:
        if s not in seen:
            seen.add(s)
            result.append(s)
    return result


def require_skillset(data: dict, name: str) -> dict:
    if name not in data["skillsets"]:
        existing = ", ".join(sorted(data["skillsets"])) or "(none)"
        fail(f"no skillset named '{name}'. Existing: {existing}")
    return data["skillsets"][name]


# ---- commands -------------------------------------------------------------

def cmd_list(args):
    data = load()
    ok(skillsets=data["skillsets"], lastRun=data["lastRun"])


def cmd_get(args):
    data = load()
    entry = require_skillset(data, args.name)
    ok(name=args.name, **entry)


def cmd_create(args):
    data = load()
    if args.name in data["skillsets"]:
        fail(f"skillset '{args.name}' already exists (use set-skills to edit or rename/delete it)")
    data["skillsets"][args.name] = {
        "skills": parse_skills(args.skills),
        "created": now_iso(),
        "lastModeUsed": None,
    }
    save(data)
    ok(created=args.name, skills=data["skillsets"][args.name]["skills"])


def cmd_rename(args):
    data = load()
    entry = require_skillset(data, args.old)
    if args.new in data["skillsets"]:
        fail(f"a skillset named '{args.new}' already exists")
    del data["skillsets"][args.old]
    data["skillsets"][args.new] = entry
    last = data["lastRun"]
    if last and last.get("type") == "skillset" and last.get("name") == args.old:
        last["name"] = args.new
    save(data)
    ok(renamed={"from": args.old, "to": args.new})


def cmd_set_skills(args):
    data = load()
    entry = require_skillset(data, args.name)
    entry["skills"] = parse_skills(args.skills)
    save(data)
    ok(name=args.name, skills=entry["skills"])


def cmd_add_skills(args):
    data = load()
    entry = require_skillset(data, args.name)
    added = []
    for s in parse_skills(args.skills):
        if s not in entry["skills"]:
            entry["skills"].append(s)
            added.append(s)
    save(data)
    ok(name=args.name, added=added, skills=entry["skills"])


def cmd_remove_skills(args):
    data = load()
    entry = require_skillset(data, args.name)
    to_remove = parse_skills(args.skills)
    missing = [s for s in to_remove if s not in entry["skills"]]
    entry["skills"] = [s for s in entry["skills"] if s not in to_remove]
    if not entry["skills"]:
        fail(f"refusing to remove all skills from '{args.name}' — delete the skillset instead")
    save(data)
    ok(name=args.name, removed=[s for s in to_remove if s not in missing],
       not_present=missing, skills=entry["skills"])


def cmd_delete(args):
    data = load()
    require_skillset(data, args.name)
    del data["skillsets"][args.name]
    last = data["lastRun"]
    if last and last.get("type") == "skillset" and last.get("name") == args.name:
        data["lastRun"] = None
    save(data)
    ok(deleted=args.name)


def cmd_export(args):
    data = load()
    entry = require_skillset(data, args.name)
    payload = {"name": args.name, "skills": entry["skills"]}
    if args.out:
        out = Path(args.out).expanduser()
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        ok(exported=args.name, file=str(out))
    else:
        ok(exported=args.name, skillset=payload)


def cmd_import(args):
    path = Path(args.file).expanduser()
    if not path.exists():
        fail(f"file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"invalid JSON in {path}: {exc}")
    name = args.name or payload.get("name")
    skills = payload.get("skills")
    if not name or not isinstance(skills, list) or not all(isinstance(s, str) for s in skills) or not skills:
        fail('expected {"name": "...", "skills": ["...", ...]} (or pass --name to override)')
    data = load()
    if name in data["skillsets"] and not args.overwrite:
        fail(f"skillset '{name}' already exists (pass --overwrite to replace, or --name for a different name)")
    data["skillsets"][name] = {
        "skills": skills,
        "created": now_iso(),
        "lastModeUsed": None,
    }
    save(data)
    ok(imported=name, skills=skills,
       note="a skillset is only a list of skill names — verify each is installed via discover_skills.py and flag any missing to the user")


def cmd_record_run(args):
    data = load()
    ts = now_iso()
    if args.type == "skillset":
        if not args.name:
            fail("--name is required when --type skillset")
        entry = require_skillset(data, args.name)
        entry["lastModeUsed"] = args.mode
        data["lastRun"] = {"type": "skillset", "name": args.name, "mode": args.mode, "timestamp": ts}
    else:
        if not args.skills:
            fail("--skills is required when --type manual")
        data["lastRun"] = {"type": "manual", "skills": parse_skills(args.skills),
                           "mode": args.mode, "timestamp": ts}
    save(data)
    ok(lastRun=data["lastRun"])


def cmd_last_run(args):
    data = load()
    last = data["lastRun"]
    if last and last.get("type") == "skillset":
        # a lastRun pointing at a deleted skillset is stale — say so
        if last.get("name") not in data["skillsets"]:
            ok(lastRun=None, note=f"last run referenced deleted skillset '{last.get('name')}'")
            return
    ok(lastRun=last)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list all skillsets and lastRun").set_defaults(func=cmd_list)

    sp = sub.add_parser("get", help="show one skillset")
    sp.add_argument("name")
    sp.set_defaults(func=cmd_get)

    sp = sub.add_parser("create", help="create a new skillset")
    sp.add_argument("name")
    sp.add_argument("--skills", required=True, help="comma-separated skill names")
    sp.set_defaults(func=cmd_create)

    sp = sub.add_parser("rename", help="rename a skillset")
    sp.add_argument("old")
    sp.add_argument("new")
    sp.set_defaults(func=cmd_rename)

    sp = sub.add_parser("set-skills", help="replace a skillset's skill list")
    sp.add_argument("name")
    sp.add_argument("--skills", required=True)
    sp.set_defaults(func=cmd_set_skills)

    sp = sub.add_parser("add-skills", help="add skills to a skillset")
    sp.add_argument("name")
    sp.add_argument("--skills", required=True)
    sp.set_defaults(func=cmd_add_skills)

    sp = sub.add_parser("remove-skills", help="remove skills from a skillset")
    sp.add_argument("name")
    sp.add_argument("--skills", required=True)
    sp.set_defaults(func=cmd_remove_skills)

    sp = sub.add_parser("delete", help="delete a skillset")
    sp.add_argument("name")
    sp.set_defaults(func=cmd_delete)

    sp = sub.add_parser("export", help="export a skillset to shareable JSON")
    sp.add_argument("name")
    sp.add_argument("--out", help="output file (default: print to stdout)")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("import", help="import a skillset from a JSON file")
    sp.add_argument("file")
    sp.add_argument("--name", help="override the name in the file")
    sp.add_argument("--overwrite", action="store_true")
    sp.set_defaults(func=cmd_import)

    sp = sub.add_parser("record-run", help="record the last full run configuration")
    sp.add_argument("--type", choices=["skillset", "manual"], required=True)
    sp.add_argument("--name", help="skillset name (for --type skillset)")
    sp.add_argument("--skills", help="comma-separated skills (for --type manual)")
    sp.add_argument("--mode", choices=["combined", "best"], required=True)
    sp.set_defaults(func=cmd_record_run)

    sub.add_parser("last-run", help="show the last run config, if any").set_defaults(func=cmd_last_run)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
