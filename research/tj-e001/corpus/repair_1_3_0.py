"""Recorded population repair for TJ-E001 revision 1.3.0 (review item E001-B4).

Run once from the study root, before the manifest is regenerated:

    python3 corpus/repair_1_3_0.py

The repair changes input declarations and two commands only. No specification
id, family, contract, count, demand weight or pilot membership changes. It is
kept in the tree as the audit trail for the frozen population edit.
"""

import json
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "population.json"

REPAIRS = {
    "E001-027": {"recipe": "app_dst"},
    "E001-064": {"dirs": ["extracted"]},
    "E001-067": {"dirs": ["extracted"]},
    "E001-069": {"dirs": ["zlib-src"], "layout": "archive"},
    "E001-072": {"dirs": ["out"]},
    "E001-075": {"dirs": ["out2"]},
    "E001-080": {"dirs": ["copy"]},
    "E001-091": {"command": "jq -r '.[] | [.id, .name, .amount] | @csv' rows.json"},
    "E001-097": {"shape": "rows_js_script"},
    "E001-098": {"shape": "rows_summary_script"},
    "E001-102": {"layout": "source_flat"},
    "E001-109": {"layout": "source_flat"},
    "E001-121": {"recipe": "objects_main_util"},
    "E001-124": {"recipe": "objects_main_util"},
    "E001-125": {"recipe": "objects_main_util"},
    "E001-127": {"recipe": "object_util"},
    "E001-133": {"recipe": "object_util"},
    "E001-136": {"recipe": "object_util_pic"},
    "E001-167": {"command": "python3 -m unittest discover -s tests -q"},
    "E001-171": {"shape": "words_dedupe_script"},
    "E001-172": {"shape": "rows_sort_script"},
    "E001-173": {"shape": "rows_to_csv_script"},
    "E001-175": {"shape": "tree_hash_script"},
    "E001-177": {"shape": "sales_report_script"},
    "E001-180": {"shape": "sales_summary_script"},
    "E001-192": {"with_copy": True},
    "E001-198": {"with_copy": True},
}


def main() -> None:
    population = json.loads(PATH.read_text())
    for spec in population["specs"]:
        repair = REPAIRS.get(spec["id"])
        if not repair:
            continue
        declared = spec["input"]
        for key, value in repair.items():
            if key == "command":
                spec["command"] = value
            elif key == "shape":
                declared["shape"] = value
            elif key == "dirs":
                declared["dirs"] = value
            elif key == "with_copy":
                declared.setdefault("params", {})["with_copy"] = value
            elif key in ("layout", "recipe"):
                declared.setdefault("params", {})[key] = value
            else:
                raise KeyError(key)
    for spec in population["specs"]:
        if spec["id"] in ("E001-069", "E001-102", "E001-109"):
            layout = "archive" if spec["id"] == "E001-069" else "source_flat"
            spec["input"]["params"] = {
                "artifact": "zlib-1.3.1.tar.gz",
                "sha256": ("9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23"),
                "layout": layout,
            }
            if spec["id"] == "E001-069":
                spec["input"]["dirs"] = ["zlib-src"]
    for spec in population["specs"]:
        declared = spec["input"]
        legacy = declared.pop("empty_dirs", None)
        if legacy:
            declared["dirs"] = sorted(set(declared.get("dirs", [])) | set(legacy))
    population["revision"] = "1.3.0"
    population["input_repairs"] = {
        "revision": "1.3.0",
        "review_item": "E001-B4",
        "change": ("Canonical derived recipe names, explicit starting directories, repaired "
                   "scripted-workflow input shapes, a corrected jq CSV filter, and declared "
                   "pinned source layouts. No id, family, contract, count, demand weight or "
                   "pilot membership changed. Input bytes changed, so the input manifest is "
                   "regenerated under the new revision; no earlier measurement exists."),
    }
    PATH.write_text(json.dumps(population, indent=2) + "\n")
    print("repaired", len(REPAIRS), "specifications; revision", population["revision"])


if __name__ == "__main__":
    main()
