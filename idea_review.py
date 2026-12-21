# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""ppf ideas: combine the private list, widget files and optional browser results into an Excel review."""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

import collect_ideaexchange as collector
import import_ideaexchange as ie
from common import ROOT, log
from idea_workbook import publish, runtime

WORKBOOK = "IdeaExchange.xlsx"


def add_commands(sub):
    parser = sub.add_parser("ideas", help="review saved IdeaExchange ideas in Excel or refresh from the site")
    parser.add_argument("action", choices=("review", "categories", "refresh"), nargs="?", default="review",
                        help="review saved files offline (default), list categories in Chrome, or refresh from the site")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--categories", nargs="+", metavar="NAME", help='e.g. Sales Service "Tableau & Analytics"')
    group.add_argument("--all", action="store_true", help="include every product category on the site")
    parser.add_argument("--restart", action="store_true", help="start a new pull instead of resuming the pending one")
    parser.set_defaults(func=run)


def load_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def existing(cfg, local):
    """Read every input before changing anything. The tracked starter file is read-only."""
    starter = ROOT / cfg["ideaexchange"]["csv_path"]
    rows = ie.read_rows(local if local.exists() else starter)
    imports = load_json(ie.review_dir(local) / "imports.json", {}) if local.exists() else {}
    files = ie.export_files(cfg)
    observed = set()
    for path in files:
        imports[path.name] = ie.export_id(path)
        cards = ie.read_export(path)
        observed.update(ie.idea_key(r["url"]) for r in cards)
        rows = ie.merge_rows(rows, cards)[0]
    if not rows:
        raise ValueError("No saved ideas. Check the local CSV.")
    return rows, imports, observed


def snapshot(rows, previous, results, now, observed):
    """Keep the last observation for every idea, including products outside this run."""
    before = previous.get("ideas", {})
    live = {}
    if results is not None:
        for name, cards in results.items():
            if not cards and any(r.get("category", "").partition(" - ")[0] == name for r in rows):
                raise ValueError(f"{name} returned no ideas despite previous results. Check the filter before retrying.")
            live.update((ie.idea_key(r["url"]), r) for r in cards)
        rows = ie.merge_rows(rows, list(live.values()))[0]
    ideas = {}
    for row in rows:
        if not ie.IDEA_URL.match(row["url"]) or not row["title"]:
            raise ValueError("Missing title or invalid IdeaExchange link in the local list.")
        key = ie.idea_key(row["url"])
        if key in ideas:
            raise ValueError(f"Duplicate ID in local list: {key}. Check the local CSV.")
        old = before.get(key, {})
        current = {k: row.get(k) or "" for k in ie.REQUIRED_COLUMNS + ie.OPTIONAL_COLUMNS}
        if key in live:
            current["title"] = live[key]["title"]
            if live[key]["status"] and live[key]["status"] != old.get("status"):
                current["substatus"] = live[key]["substatus"]
        # A text added to the list later is not a change to the idea, so it must not reset its comparison.
        changed = any(current[k] != old.get(k, "") for k in current)
        # The full text stays in the local list only; every snapshot would repeat it.
        current["snippet"] = ie.preview(row.get("text")) or old.get("snippet", "")
        seen = key in live or key in observed or changed
        # An idea outside this run keeps its last comparison, so a Service refresh doesn't erase Sales changes.
        prior = {f"prior_{c}": old.get(c if seen else f"prior_{c}", "") for c in ("points", "status", "substatus")}
        current.update(first=old.get("first", now), last=now if seen else old["last"], seen=seen,
                       new=bool(previous and not old) if seen else old["new"], **prior)
        ideas[key] = current
    # A lost, stale or restored CSV must not silently remove the review history.
    missing = before.keys() - ideas.keys()
    if missing:
        raise ValueError(f"Local CSV is missing {len(missing)} saved ideas. Restore the full list before refreshing.")
    if results is None and previous and not any(r["seen"] or r["snippet"] != before[k].get("snippet", "")
                                                for k, r in ideas.items()):
        return previous
    coverage = dict(previous.get("coverage", {}))
    if results is not None:
        for name, cards in results.items():
            coverage[name] = {"date": now, "count": len({ie.idea_key(r["url"]) for r in cards}),
                              "partial": getattr(results, "partial", {}).get(name, "")}
    return {"date": now, "baseline": not previous, "ideas": ideas, "coverage": coverage,
            "selected": list(results or []), "kind": "Browser" if results is not None else "Saved files"}


def review(cfg, local: Path, results=None):
    directory = ie.review_dir(local)
    history = directory / "history"
    history.mkdir(parents=True, exist_ok=True)
    workbook = directory / WORKBOOK
    snapshots = sorted(history.glob("*.json"))
    previous = load_json(snapshots[-1], {}) if snapshots else {}
    now = datetime.now().astimezone().isoformat(timespec="microseconds")
    rows, imports, observed = existing(cfg, local)
    if not local.exists() and not observed and results is None:
        print("WARNING: No private list or exports found. Only the starter CSV is available.")
    if results is not None and not previous:
        # Also establish a baseline when a user goes straight to their first browser refresh.
        previous = snapshot(rows, {}, None, now, observed)
        collector.write_json(history / (now.replace(":", "") + ".json"), previous)
        now = datetime.now().astimezone().isoformat(timespec="microseconds")
        observed = set()
    state = snapshot(rows, previous, results, now, observed)
    if state is not previous:
        # Keep the generated data recoverable even if Excel has the workbook locked.
        if results is not None or observed:
            # merge_rows a second time only for the texts, which the snapshot leaves out.
            pulled = [r for cards in (results or {}).values() for r in cards]
            texts = {ie.idea_key(r["url"]): {c: r.get(c) or "" for c in ie.TEXT_COLUMNS}
                     for r in ie.merge_rows(rows, pulled)[0]}
            ie.save_rows(local, [{**idea, **texts[key]} for key, idea in state["ideas"].items()])
        collector.write_json(directory / "imports.json", imports)
        collector.write_json(history / (now.replace(":", "") + ".json"), state)
        if results is not None:
            (directory / "pending.json").unlink(missing_ok=True)
    publish(workbook, state)
    print(f"{len(state['ideas']):,} saved ideas. {sum(r['new'] for r in state['ideas'].values()):,} "
          f"marked new.\n{workbook}")
    for name, why in getattr(results, "partial", {}).items():
        print(f"PARTIAL: {name}. Saved what the site showed, but {why}.")
    if (directory / "pending.json").exists():
        print("A browser pull is incomplete. The workbook shows the last saved data.")


def run(args: argparse.Namespace, cfg: dict) -> int:
    try:
        if args.action != "refresh" and (args.categories or args.all or args.restart):
            raise ValueError("Use --categories, --all or --restart with ideas refresh.")
        local = ie.local_path(cfg)
        if not local or local.resolve() == (ROOT / cfg["ideaexchange"]["csv_path"]).resolve():
            raise ValueError("Set ideaexchange.local_csv_path to a private file separate from the starter CSV.")
        if args.action == "review":
            review(cfg, local)
            return 0
        with collector.browser() as page:
            if args.action == "categories":
                print("\n".join(collector.filter_options(page)))
                return 0
            runtime()
            directory = ie.review_dir(local)
            directory.mkdir(parents=True, exist_ok=True)
            products = None if args.all else args.categories or cfg["ideaexchange"].get("categories", ["Sales", "Service"])
            results = collector.pull(page, directory, products, args.restart)
        review(cfg, local, results)
        return 0
    except (ValueError, OSError, csv.Error) as exc:
        log.error("IdeaExchange: %s", exc)
        return 2
    except KeyboardInterrupt:
        log.warning("Stopped. Rerun the same refresh command to resume saved progress.")
        return 130
