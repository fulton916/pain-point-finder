# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""Read editable cells by Salesforce ID, generate the local workbook, then replace it safely."""

from __future__ import annotations

import math
import posixpath
import re
import shutil
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from import_ideaexchange import IDEA_URL

IDEA_LINK = "https://ideas.salesforce.com/s/idea/"
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def runtime():
    """XlsxWriter, checked before a browser pull starts so a missing library can't waste one."""
    try:
        import xlsxwriter
    except ImportError:
        raise ValueError("Excel export needs XlsxWriter. Run python -m pip install -r requirements.txt")
    return xlsxwriter


def rich_text(node):
    text = "".join(e.text or "" for e in node.iter(SHEET + "t"))
    # Excel stores a control character as _x000D_; XlsxWriter writes it back the same way.
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), text)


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


def number(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(n):
        return None
    return int(n) if n.is_integer() else n


def day(text):
    try:
        return datetime.strptime((text or "")[:10], "%Y-%m-%d")
    except ValueError:
        return None


def priority(product):
    return {"Sales": 0, "Service": 1}.get(product, 2)


# heading, width, format name. The order is the column order on the Ideas sheet.
IDEA_COLUMNS = [("Idea", 50, "text"), ("Product", 25, "text"), ("Points", 13, "number"), ("Point change", 14, "change"),
                ("Status", 20, "text"), ("Decision", 19, "edit"), ("Notes", 38, "edit"), ("Subcategory", 32, "text"),
                ("Substatus", 23, "text"), ("New", 12, "text"), ("Status change", 42, "text"),
                ("Prior points", 17, "number"), ("Last seen", 16, "date"), ("Posted", 16, "date"),
                ("First seen", 16, "date"), ("Snippet", 58, "text"), ("Link", 16, "link"), ("Idea ID", 23, "text")]
OVERVIEW_COLUMNS = [("Product", 34), ("Saved", 14), ("New", 12), ("Gained points", 17), ("Status changed", 17),
                    ("Shortlisted", 17), ("Last browser pull", 20), ("Pulled ideas", 19), ("Coverage", 14)]
FOOTNOTES = (
    "Open Ideas to filter by product, sort by point change or mark a decision. Your notes follow the idea ID.",
    "New means first seen in this collection. Changes compare the two most recent observations of each idea.",
    "Saved includes earlier ideas outside this pull. A blank browser date means the product has only local data.",
    "Partial coverage means the site would not show every idea in that product, so some are missing here.",
    "Sources are the local IdeaExchange list and saved observations. Each View idea link opens the original request.")
WRAPPED = {"Idea": 43, "Notes": 32, "Status change": 36, "Snippet": 50}  # characters that fit on one line


def idea_rows(state, edits):
    rows = []
    for key, r in state["ideas"].items():
        product, _, area = (r.get("category") or "Unknown").partition(" - ")
        decision, notes = edits.get(key, ("Unreviewed", ""))
        before = " / ".join(filter(None, (r["prior_status"], r["prior_substatus"])))
        after = " / ".join(filter(None, (r["status"], r["substatus"])))
        points, prior = number(r["points"]), number(r["prior_points"])
        rows.append({"Idea": r["title"], "Product": product, "Points": points, "Status": r["status"],
                     "Point change": points - prior if None not in (points, prior) else "",
                     "Decision": decision, "Notes": notes, "Subcategory": area, "Substatus": r["substatus"],
                     "New": "Yes" if r["new"] else "",
                     "Status change": f"{before} to {after}" if before and before != after else "",
                     "Prior points": prior, "Last seen": day(r["last"]), "Posted": day(r["posted_date"]),
                     "First seen": day(r["first"]), "Snippet": r["snippet"], "Link": IDEA_LINK + IDEA_URL.match(r["url"]).group(1), "Idea ID": key})
    rows.sort(key=lambda r: (priority(r["Product"]), -1 * (r["Points"] if r["Points"] is not None else -1),
                             r["Idea"].casefold()))
    return rows


def render(path, state, edits):
    """Write the whole workbook. Formulas carry their computed value, so previews that don't calculate show it."""
    navy, blue, ink, gray = "#17344A", "#185DA8", "#1E3548", "#52687B"
    rows = idea_rows(state, edits)
    with runtime().Workbook(str(path)) as book:
        def style(color=ink, size=10, **extra):
            return book.add_format({"font_name": "Arial", "font_size": size, "font_color": color, **extra})

        cell = {"valign": "vcenter", "text_wrap": True}
        formats = {"text": style(**cell), "number": style(num_format="#,##0", **cell),
                   "change": style(num_format="+#,##0;-#,##0;0", **cell), "date": style(num_format="mmm d, yyyy", **cell),
                   "edit": style(bg_color="#FFF4D6", num_format="@", **cell), "link": style(blue, bold=True, **cell)}
        header = style("#FFFFFF", bold=True, bg_color=navy, align="center", **cell)
        title, note = style(navy, 15, bold=True), style(gray)
        summary, sheet = book.add_worksheet("Overview"), book.add_worksheet("Ideas")

        def layout(tab, columns, heading, subtitle, name, count):
            tab.hide_gridlines(2)
            tab.set_tab_color(navy if tab is summary else blue)
            for i, column in enumerate(columns):
                tab.set_column(i, i, column[1])
            tab.set_row(1, 27)
            tab.write_string(1, 0, heading, title)
            tab.set_row(2, 23)
            tab.write_string(2, 0, subtitle, note)
            tab.set_row(3, 29)
            tab.add_table(3, 0, count + 3, len(columns) - 1,
                          {"name": name, "style": "Table Style Light 1",
                           "columns": [{"header": c[0], "header_format": header} for c in columns]})
            tab.freeze_panes(4, 1 if tab is sheet else 0)

        layout(sheet, IDEA_COLUMNS, "IdeaExchange review", "Filter any column. Edit Decision and Notes in the shaded "
               "cells. Save and close before refreshing.", "IdeasReview", len(rows))
        for i, row in enumerate(rows, start=4):
            lines = max(sum(math.ceil((len(s) + 1) / width) for s in row[c].split("\n")) for c, width in WRAPPED.items())
            sheet.set_row(i, min(400, lines * 15 + 5) if lines > 3 else 44)
            for col, (name, _, kind) in enumerate(IDEA_COLUMNS):
                value, form = row[name], formats[kind]
                if name == "Point change":
                    sheet.write_formula(i, col, f'=IF(COUNT(C{i+1},L{i+1})=2,C{i+1}-L{i+1},"")', form, value)
                elif name == "Link":
                    sheet.write_formula(i, col, f'=HYPERLINK("{value}","View idea")', form, "View idea")
                elif value is None or value == "":
                    sheet.write_blank(i, col, None, form)
                elif kind == "number":
                    sheet.write_number(i, col, value, form)
                elif kind == "date":
                    sheet.write_datetime(i, col, value, form)
                else:
                    sheet.write_string(i, col, value, form)  # never a formula, even when it starts with =
        end = len(rows) + 4
        sheet.data_validation(f"F5:F{end}", {"validate": "list", "source": ["Unreviewed", "Shortlist", "Investigate", "Pass"]})
        for area, rule, fill, color in ((f"F5:F{end}", '=$F5="Shortlist"', "#CEEFDB", "#075534"),
                                        (f"J5:J{end}", '=$J5="Yes"', "#DEEEFF", blue)):
            sheet.conditional_format(area, {"type": "formula", "criteria": rule, "format": book.add_format(
                {"bg_color": fill, "font_color": color, "bold": True})})

        names = sorted({r["Product"] for r in rows} | state["coverage"].keys(), key=lambda p: (priority(p), p.casefold()))
        chosen = len(state["selected"])
        layout(summary, OVERVIEW_COLUMNS, "IdeaExchange overview",
               f"{'Baseline' if state['baseline'] else 'Latest review'}   {state['date'][:10]}     "
               + (f"Browser refresh of {chosen} categories" if chosen else "Saved files only"), "ProductOverview", len(names))
        # Each count: Ideas column, COUNTIFS condition, and the same test in Python for the stored value.
        counts = ((None, "", lambda r: True), ("J", "Yes", lambda r: r["New"]),
                  ("D", ">0", lambda r: r["Point change"] != "" and r["Point change"] > 0),
                  ("K", "<>", lambda r: r["Status change"]),
                  ("F", "Shortlist", lambda r: r["Decision"].casefold() == "shortlist"))
        last = len(names) + 4
        for i, name in enumerate(names, start=4):
            summary.set_row(i, 26)
            summary.write_string(i, 0, name, formats["text"])
            mine = [r for r in rows if r["Product"].casefold() == name.casefold()]
            for col, (letter, condition, test) in enumerate(counts, start=1):
                extra = f',Ideas!${letter}$5:${letter}${end},"{condition}"' if letter else ""
                summary.write_formula(i, col, f"=COUNTIFS(Ideas!$B$5:$B${end},$A{i+1}{extra})", formats["number"],
                                      sum(1 for r in mine if test(r)))
            pulled = state["coverage"].get(name, {})
            if pulled:
                summary.write_datetime(i, 6, day(pulled["date"]), formats["date"])
                summary.write_number(i, 7, pulled["count"], formats["number"])
                summary.write_string(i, 8, "Partial" if pulled.get("partial") else "Full", formats["text"])
            else:
                summary.write_blank(i, 6, None, formats["date"])
                summary.write_blank(i, 7, None, formats["number"])
                summary.write_blank(i, 8, None, formats["text"])
        total = style(navy, 11, bold=True, bg_color="#E7EFF6", num_format="#,##0")
        summary.set_row(last, 28)
        summary.write_string(last, 0, "All products", total)
        for col, (_, _, test) in enumerate(counts, start=1):
            letter = "ABCDEF"[col]
            summary.write_formula(last, col, f"=SUM({letter}5:{letter}{last})", total, sum(1 for r in rows if test(r)))
        for i, text in enumerate(FOOTNOTES, start=last + 2):
            summary.set_row(i, 20)
            summary.write_string(i, 0, text, note)


def publish(path, state):
    runtime()
    try:
        original = path.stat().st_mtime_ns if path.exists() else None
        edits = reviews(path) if original is not None else {}
        if edits.keys() - state["ideas"].keys():
            raise ValueError("Excel has IDs missing from the local list. Restore the list before refreshing.")
        with TemporaryDirectory(dir=path.parent) as tmp:
            generated = Path(tmp) / path.name
            render(generated, state, edits)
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
    except (BadZipFile, ET.ParseError, KeyError, AttributeError, IndexError) as exc:
        raise ValueError(f"Could not build or verify Excel. Check the workbook. {exc}") from exc
