#!/usr/bin/env python3
"""Discover installed Claude Code skills for the council orchestrator.

Scans personal skills (~/.claude/skills/) and project skills
(<project>/.claude/skills/), reading only the YAML frontmatter (name +
description) of each SKILL.md. On a name collision, project scope wins.
The 'council' skill itself is excluded so it never selects itself.

Usage:
  discover_skills.py [--project-dir DIR] [--format json|list]
  discover_skills.py --content NAME [--project-dir DIR]

--format json (default): [{"name", "description", "scope", "path"}, ...]
--format list: human-readable numbered list (for showing the user a picker).
--content NAME: print the FULL SKILL.md of one skill (project scope wins) —
  used to build an isolated subagent prompt at dispatch time. Exits 1 with an
  error on stderr if the skill isn't installed.
"""

import argparse
import json
import sys
from pathlib import Path

EXCLUDED = {"council"}


def parse_frontmatter(text: str) -> dict:
    """Minimal YAML frontmatter parser: top-level 'key: value' pairs, with
    support for quoted strings and block scalars (| and >). Good enough for
    SKILL.md name/description fields without requiring PyYAML."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields = {}
    i = 1
    while i < len(lines):
        line = lines[i]
        if line.strip() in ("---", "..."):
            break
        if line[:1] not in ("", " ", "\t") and ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            value = value.strip()
            if value in ("|", ">", "|-", ">-", "|+", ">+"):
                fold = value.startswith(">")
                block = []
                i += 1
                while i < len(lines):
                    nxt = lines[i]
                    if nxt.strip() in ("---", "..."):
                        break
                    if nxt.strip() and nxt[:1] not in (" ", "\t"):
                        break
                    block.append(nxt.strip())
                    i += 1
                value = (" " if fold else "\n").join(b for b in block if b).strip()
                fields[key] = value
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            # plain scalars may continue on indented lines (with or without
            # text on the key line itself)
            parts = [value] if value else []
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if nxt.strip() in ("---", "...") or not nxt.strip() or nxt[:1] not in (" ", "\t"):
                    break
                parts.append(nxt.strip())
                j += 1
            fields[key] = " ".join(parts)
            i = j
            continue
        i += 1
    return fields


def scan_scope(root: Path, scope: str) -> dict:
    """Return {name: {name, description, scope, path}} for one skills dir."""
    found = {}
    if not root.is_dir():
        return found
    for entry in sorted(root.iterdir()):
        skill_md = entry / "SKILL.md"
        if not entry.is_dir() or not skill_md.is_file():
            continue
        try:
            text = skill_md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        fm = parse_frontmatter(text)
        name = fm.get("name") or entry.name
        if name in EXCLUDED or entry.name in EXCLUDED:
            continue
        found[name] = {
            "name": name,
            "description": fm.get("description", "(no description)"),
            "scope": scope,
            "path": str(skill_md),
        }
    return found


def discover(project_dir: Path) -> list:
    personal = scan_scope(Path.home() / ".claude" / "skills", "personal")
    project = scan_scope(project_dir / ".claude" / "skills", "project")
    merged = {**personal, **project}  # project wins on name collision
    return sorted(merged.values(), key=lambda s: s["name"])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project-dir", default=".", help="project root (default: cwd)")
    p.add_argument("--format", choices=["json", "list"], default="json")
    p.add_argument("--content", metavar="NAME", help="print the full SKILL.md of one skill and exit")
    args = p.parse_args()

    skills = discover(Path(args.project_dir).expanduser().resolve())

    if args.content:
        match = next((s for s in skills if s["name"] == args.content), None)
        if not match:
            print(f"error: no installed skill named '{args.content}'", file=sys.stderr)
            sys.exit(1)
        sys.stdout.write(Path(match["path"]).read_text(encoding="utf-8", errors="replace"))
        return

    if args.format == "json":
        print(json.dumps(skills, indent=2, ensure_ascii=False))
    else:
        if not skills:
            print("No skills found in either scope.")
            return
        for idx, s in enumerate(skills, 1):
            desc = s["description"]
            if len(desc) > 120:
                desc = desc[:117] + "..."
            print(f"{idx}. {s['name']} [{s['scope']}] — {desc}")


if __name__ == "__main__":
    main()
