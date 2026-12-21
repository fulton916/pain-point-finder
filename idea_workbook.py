# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Read editable cells by Salesforce ID, generate the local workbook, then replace it safely."""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from common import ROOT

BUNDLE = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node"
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def runtime():
    bundle = Path(os.environ.get("PPF_IDEAS_NODE", BUNDLE))
    node = bundle / "bin" / ("node.exe" if os.name == "nt" else "node")
    packages = bundle / "node_modules"
    if not node.is_file() or not (packages / "@oai/artifact-tool").is_dir():
        raise ValueError("Excel export needs the Codex desktop Node runtime. See README (PPF_IDEAS_NODE).")
    return node, packages


def rich_text(node):
    return "".join(e.text or "" for e in node.iter(SHEET + "t"))


def reviews(path):
    """Read only the review columns. Excel can reorder rows, columns, sheets and the shared string table."""
    with ZipFile(path) as source:
        book = ET.fromstring(source.read("xl/workbook.xml"))
        sheet = book.find(f".//{SHEET}sheet[@name='Ideas']")
        if sheet is None:
            raise ValueError("The workbook needs the Ideas sheet. Restore it before refreshing.")
        links = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
        target = links.find(f"./*[@Id='{sheet.attrib[REL]}']").attrib["Target"]
        name = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
        shared = []
        if "xl/sharedStrings.xml" in source.namelist():
            shared = [rich_text(si) for si in ET.fromstring(source.read("xl/sharedStrings.xml"))]
        columns = {}
        edits = {}
        with source.open(name) as stream:
            for _, row in ET.iterparse(stream):
                if row.tag != SHEET + "row":
                    continue
                values = {}
                for cell in row.findall(SHEET + "c"):
                    col = re.sub(r"\d+$", "", cell.attrib["r"])
                    if columns and col not in columns.values():
                        continue
                    if columns and cell.find(SHEET + "f") is not None:
                        raise ValueError("Use plain text for notes, decisions and idea IDs. A formula was found.")
                    value = cell.findtext(SHEET + "v") or ""
                    if cell.get("t") == "s":
                        value = shared[int(value)]
                    if cell.get("t") == "inlineStr":
                        value = rich_text(cell)
                    values[col] = value
                row.clear()
                if not columns:
                    required = {"Idea ID", "Decision", "Notes"}
                    if required.issubset(values.values()):
                        columns = {value: col for col, value in values.items() if value in required}
                    continue
                key, decision, notes = (values.get(columns[c], "") for c in ("Idea ID", "Decision", "Notes"))
                if not (key or decision or notes):
                    continue
                if not re.fullmatch(r"[a-zA-Z0-9]{15}", key) or key in edits:
                    raise ValueError("Missing or duplicate idea ID in Excel. Review the Ideas table before refreshing.")
                edits[key] = [decision, notes]
    if not columns or not edits:
        raise ValueError("Excel review columns or IDs are missing. The workbook was left alone.")
    return edits


def publish(path, state):
    node, packages = runtime()
    try:
        original = path.stat().st_mtime_ns if path.exists() else None
        edits = reviews(path) if original is not None else {}
        if edits.keys() - state["ideas"].keys():
            raise ValueError("Excel has IDs missing from the local list. Restore the list before refreshing.")
        with TemporaryDirectory(dir=path.parent) as tmp:
            folder = Path(tmp)
            # Run the standalone renderer against the bundled modules, independent of the project's venv.
            renderer = folder / "idea_workbook.mjs"
            shutil.copyfile(ROOT / renderer.name, renderer)
            if os.name == "nt":
                subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", "node_modules", str(packages)],
                               cwd=folder, check=True, stdout=subprocess.DEVNULL)
            else:
                (folder / "node_modules").symlink_to(packages, target_is_directory=True)
            payload = {"state": state, "edits": edits}
            (folder / "input.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([str(node), "--max-old-space-size=8192", renderer.name], cwd=folder,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace")
            if result.returncode:
                raise ValueError("Excel generation failed. Previous workbook retained.\n" + result.stderr[-1200:])
            generated = folder / path.name
            check = reviews(generated)
            if check.keys() != state["ideas"].keys() or any(check[k] != v for k, v in edits.items()):
                raise ValueError("Excel verification failed. Previous workbook retained.")
            if original is not None:
                if path.stat().st_mtime_ns != original:
                    raise ValueError("The workbook changed while refreshing. Save and close Excel, then rerun ideas review.")
                shutil.copy2(path, path.with_suffix(".previous.xlsx"))
            generated.replace(path)
    except PermissionError as exc:
        raise ValueError("Save and close the workbook, then rerun python ppf.py ideas review.") from exc
    except (BadZipFile, ET.ParseError, KeyError, AttributeError, IndexError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"Could not build or verify Excel. Check the workbook and runtime. {exc}") from exc
