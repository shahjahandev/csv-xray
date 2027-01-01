"""csv-xray: point it at a messy CSV, get a diagnosis and the SQL to fix it.

No dependencies. Python 3.10+.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import statistics
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

PLACEHOLDERS = {"n/a", "na", "null", "none", "-", "--", "unknown", "tbd", "?", "9999", "99999"}
NON_NEGATIVE_HINTS = ("age", "price", "amount", "count", "qty", "quantity", "salary", "cost", "total")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y")


@dataclass
class Finding:
    severity: str  # high, medium, low
    column: str
    issue: str
    detail: str
    fix_sql: str = ""


@dataclass
class ColumnReport:
    name: str
    inferred_type: str
    null_pct: float
    unique: int
    examples: list = field(default_factory=list)


@dataclass
class Report:
    rows: int
    columns: list
    duplicate_rows: int
    findings: list
    score: int
    grade: str


def _kind(value: str) -> str:
    v = value.strip()
    if v.lower() in ("true", "false", "yes", "no"):
        return "bool"
    try:
        int(v)
        return "int"
    except ValueError:
        pass
    try:
        float(v.replace(",", ""))
        return "float"
    except ValueError:
        pass
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(v, fmt)
            return "date"
        except ValueError:
            continue
    return "text"


def _parse_date(value: str):
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def analyze(rows: list[dict], table: str = "your_table") -> Report:
    if not rows:
        return Report(0, [], 0, [Finding("high", "-", "empty file", "no data rows found")], 0, "F")
    headers = list(rows[0].keys())
    findings: list[Finding] = []
    columns: list[ColumnReport] = []

    seen = Counter(tuple((r.get(h) or "") for h in headers) for r in rows)
    dupes = sum(c - 1 for c in seen.values() if c > 1)
    if dupes:
        findings.append(Finding(
            "medium", "(whole file)", "duplicate rows",
            f"{dupes} row(s) are exact copies of another row",
            f"DELETE FROM {table} WHERE ctid NOT IN "
            f"(SELECT min(ctid) FROM {table} GROUP BY {', '.join(_q(h) for h in headers)});"))

    for h in headers:
        raw = [(r.get(h) or "") for r in rows]
        values = [v.strip() for v in raw]
        present = [v for v in values if v != ""]
        null_pct = round(100 * (len(values) - len(present)) / len(values), 1) if values else 0.0
        kinds = Counter(_kind(v) for v in present if v.lower() not in PLACEHOLDERS)
        inferred = kinds.most_common(1)[0][0] if kinds else "empty"
        columns.append(ColumnReport(h, inferred, null_pct, len(set(present)), present[:3]))

        placeholders = [v for v in present if v.lower() in PLACEHOLDERS]
        if placeholders:
            findings.append(Finding(
                "medium", h, "placeholder values pretending to be data",
                f"{len(placeholders)} value(s) like {sorted(set(placeholders))[:3]} will poison averages and joins",
                f"UPDATE {table} SET {_q(h)} = NULL WHERE lower(trim({_q(h)}::text)) IN "
                f"({', '.join(repr(p.lower()) for p in sorted(set(placeholders)))});"))
        if null_pct >= 40:
            findings.append(Finding("high", h, "mostly empty",
                                    f"{null_pct}% of rows have no value here"))
        elif null_pct >= 10:
            findings.append(Finding("low", h, "gaps", f"{null_pct}% of rows are empty"))
        if len(set(present)) == 1 and len(present) > 3:
            findings.append(Finding("low", h, "constant column",
                                    f"every row says {present[0]!r}. Dead weight, or a broken export."))
        messy_space = sum(1 for v in raw if v != v.strip() and v.strip())
        if messy_space:
            findings.append(Finding(
                "low", h, "stray whitespace",
                f"{messy_space} value(s) have leading or trailing spaces, so 'Toronto' != ' Toronto'",
                f"UPDATE {table} SET {_q(h)} = trim({_q(h)});"))
        # "Toronto" and "toronto" are one city to a human and two
        # groups to a GROUP BY. No auto fix here, initcap would
        # mangle names like McDonald, so a human picks the spelling.
        casings = {}
        for v in present:
            casings.setdefault(v.lower(), set()).add(v)
        mixed_case = [sorted(s) for s in casings.values() if len(s) > 1]
        if mixed_case:
            findings.append(Finding(
                "low", h, "same value, different capitalisation",
                f"{mixed_case[:3]} will count as different values in a GROUP BY"))
        if len(kinds) > 1 and inferred in ("int", "float", "date"):
            odd = {k: c for k, c in kinds.items() if k != inferred}
            findings.append(Finding(
                "high", h, "mixed types",
                f"mostly {inferred}, but also {odd}. One bad row breaks a CAST for the whole column."))
        if "email" in h.lower():
            bad = [v for v in present if not EMAIL_RE.match(v)]
            if bad:
                findings.append(Finding("medium", h, "invalid emails",
                                        f"{len(bad)} value(s) do not look like emails, e.g. {bad[:2]}"))
        if any(hint in h.lower() for hint in NON_NEGATIVE_HINTS) and inferred in ("int", "float"):
            negatives = [v for v in present if _kind(v) in ("int", "float") and float(v.replace(",", "")) < 0]
            if negatives:
                findings.append(Finding("high", h, "impossible negatives",
                                        f"{len(negatives)} negative value(s) in a column that should never go below zero: {negatives[:3]}"))
        if inferred in ("int", "float") and len(present) >= 8:
            nums = sorted(float(v.replace(",", "")) for v in present
                          if _kind(v) in ("int", "float") and v.lower() not in PLACEHOLDERS)
            if len(nums) >= 8:
                q1, _, q3 = statistics.quantiles(nums, n=4, method="inclusive")
                iqr = q3 - q1
                outliers = [n for n in nums if n < q1 - 1.5 * iqr or n > q3 + 1.5 * iqr]
                if outliers and iqr > 0:
                    findings.append(Finding(
                        "medium", h, "outliers worth a look",
                        f"{len(outliers)} value(s) sit far outside the pack (median {statistics.median(nums):g}): "
                        f"{[int(o) if o == int(o) else o for o in outliers[:4]]}"))
        if inferred == "date":
            # 2024-03-11 in one row and 11/03/2024 in the next means
            # two systems wrote this column. Worse, 03/04/2024 reads
            # as March 4 or April 3 depending on who parses it.
            formats = set()
            for v in present:
                for fmt in DATE_FORMATS:
                    try:
                        datetime.strptime(v, fmt)
                        formats.add(fmt)
                        break
                    except ValueError:
                        continue
            if len(formats) > 1:
                findings.append(Finding(
                    "medium", h, "mixed date formats",
                    f"dates are written {len(formats)} different ways here, "
                    "so day and month can get swapped on import"))
            future = [v for v in present if (_parse_date(v) or date.min) > date.today()]
            if future:
                findings.append(Finding("medium", h, "dates from the future",
                                        f"{len(future)} date(s) have not happened yet: {future[:3]}"))
        if inferred == "int" and any(len(v) > 1 and v.startswith("0") for v in present):
            findings.append(Finding(
                "medium", h, "leading zeros",
                "values like 007 will lose their zeros the moment anything casts this to a number. "
                "Treat it as text, it is probably an ID."))

    penalty = {"high": 14, "medium": 7, "low": 3}
    score = max(0, 100 - sum(penalty[f.severity] for f in findings))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 55 else "D" if score >= 35 else "F"
    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: order[f.severity])
    return Report(len(rows), columns, dupes, findings, score, grade)


def format_report(report: Report) -> str:
    lines = [
        "csv-xray report",
        f"rows: {report.rows}   columns: {len(report.columns)}   duplicate rows: {report.duplicate_rows}",
        f"health score: {report.score}/100  (grade {report.grade})",
        "",
        "columns:",
    ]
    for c in report.columns:
        lines.append(f"  {c.name:<18} {c.inferred_type:<6} nulls {c.null_pct:>5}%   unique {c.unique}")
    lines.append("")
    if not report.findings:
        lines.append("findings: none. Suspiciously clean. Nice.")
    else:
        lines.append(f"findings ({len(report.findings)}):")
        for f in report.findings:
            lines.append(f"  [{f.severity.upper():<6}] {f.column}: {f.issue} - {f.detail}")
    return "\n".join(lines)


DEMO_CSV = """customer_id,name,email,age,signup_date,city,total_spent
001,Ayesha Khan,ayesha@example.com,29,2024-03-11, Toronto,412.50
002,Marco Ruiz,marco@example.com,-4,2024-03-12,Toronto,98.00
003,Li Wei,not-an-email,41,2099-01-01,Toronto,120.75
004,Sara Ahmed,sara@example.com,35,2024-04-02,Mississauga,N/A
005,Tom Becker,tom@example.com,9999,2024-04-03,,
006,Priya Nair,priya@example.com,31,2024-04-05,Brampton,260.10
006,Priya Nair,priya@example.com,31,2024-04-05,Brampton,260.10
007,Jonas Berg,jonas@example.com,44,2024-04-09,Toronto,87.20
008,Emma Wilson,emma@example.com,38,2024-04-10,Toronto,15000.00
009,Omar Farouk,omar@example.com,52,2024-04-11,unknown,143.60
010,Nina Petrova,nina@example.com,27,2024-04-12,Toronto,176.45
"""


def load_rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="X-ray a CSV for data quality problems.")
    parser.add_argument("file", nargs="?", help="CSV file to check (omit for the built-in messy demo)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--sql", action="store_true", help="also print fix-up SQL")
    parser.add_argument("--table", default="your_table", help="table name used in the fix-up SQL")
    args = parser.parse_args(argv)

    if args.file:
        with open(args.file, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
    else:
        print("(no file given, x-raying the built-in messy demo)\n")
        rows = load_rows(DEMO_CSV)

    report = analyze(rows, table=args.table)
    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(format_report(report))
    if args.sql:
        fixes = [f.fix_sql for f in report.findings if f.fix_sql]
        print("\nfix-up SQL:" if fixes else "\nfix-up SQL: nothing automatic, the rest needs a human.")
        for sql in fixes:
            print(f"  {sql}")
    return 1 if report.grade in ("D", "F") else 0


if __name__ == "__main__":
    sys.exit(main())
