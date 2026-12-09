#!/usr/bin/env python3
"""Write EXPERIENCE.md, the readable version of bank.yaml.

    python engine/doc.py

Paste EXPERIENCE.md into any chat with a job description and you have
everything needed for a resume, an application answer or interview prep.
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def main():
    b = yaml.safe_load((ROOT / "bank.yaml").read_text())
    p, e, r = b["person"], b["education"], b["rules"]
    o = [f"# {p['name']}: everything, in one place", "",
         "Generated from `bank.yaml`. Edit that file, then run `python engine/doc.py`.", "",
         "## Contact", "",
         f"- {p['phone']} | {p['email']} | {p['linkedin']} | {p['site']}",
         "- Home base: " + "; then ".join(h["city"] + (f" until {h['until']}" if "until" in h else "") for h in b["home"]),
         "", "## Rules every resume follows", ""]
    o += [f"- {w}" for w in r["writing"]]
    g = r["graduation"]
    o += ["", "## Graduation date and degree line", "",
          f"- Default: Expected {g['default']}."]
    o += [f"- Already used {d} with: {', '.join(names)}." for d, names in g["by_company"].items()]
    o += [f"- Degree line: {r['degree']['default']}. Without the minor for: {', '.join(r['degree']['no_minor'])}.", ""]
    for section, title in (("experience", "Experience"), ("leadership", "Leadership and investing")):
        o += [f"## {title}", ""]
        for role in b["roles"]:
            if role["section"] != section:
                continue
            o += [f"### {role['company']}: {role['title']}", "",
                  f"{role['location']} | {role['start']} - {role['end']}", "", "**Facts**", ""]
            o += [f"- {f}" for f in role.get("facts", [])]
            o += ["", "**Resume bullets** (strongest first)", ""]
            for bl in sorted(role["bullets"], key=lambda x: -x["w"]):
                o.append(f"- {bl['text']}")
                if bl.get("short"):
                    o.append(f"  - Shorter: {bl['short']}")
                if bl.get("discreet"):
                    o.append(f"  - For banks and asset managers: {bl['discreet']}")
            o.append("")
    o += ["## Projects", "", "Off resumes by default. Use only where he can explain them out loud.", ""]
    o += [f"- **{x['name']}** ({x['when']}). {x['text']}" for x in b["projects"]]
    o += ["", "## Education", "",
          f"- {e['school']} ({e['faculty']}), {e['location']}. Started {e['started']}.",
          f"- GPA: {e['gpa']}",
          f"- Courses taken: {', '.join(e['coursework']['all_taken'])}.",
          f"- Do not list (not on the transcript): {', '.join(e['coursework']['not_on_transcript'])}.",
          f"- Awards: {'; '.join(e['awards'])}.",
          f"- Certifications: {', '.join(e['certifications'])}.",
          "", "## Skills lines", ""]
    o += [f"- **{k}**: {v}" for k, v in b["skills"].items()]
    o += ["", "## Kept for the record, not on resumes", ""]
    o += [f"- {x}" for x in b["other"]]
    (ROOT / "EXPERIENCE.md").write_text("\n".join(o) + "\n")
    print("EXPERIENCE.md written:", sum(len(x.split()) for x in o), "words")


if __name__ == "__main__":
    main()
