# csv-xray

![csv-xray](visual.png)

**Every CSV looks fine until you x-ray it.**

Someone hands you a spreadsheet export. The averages look off, a join
quietly drops half the rows, and somewhere in there is a customer who
is -4 years old and signed up in 2099. `csv-xray` reads the file,
names every problem in plain English, gives it a health score, and
writes the SQL to fix the parts that can be fixed automatically.

![demo report](demo.png)

## Run it

```bash
python3 csv_xray.py                  # built-in messy demo
python3 csv_xray.py sample.csv       # your own file
python3 csv_xray.py sample.csv --sql # also print fix-up SQL
python3 csv_xray.py sample.csv --json
```

No dependencies. Python 3.10+. Exit code is 1 when the grade is D or
F, so it works as a gate in a data pipeline or CI job.

## What it catches

| Problem | Why it hurts |
|---|---|
| Duplicate rows | Your totals are quietly double counting |
| Placeholder values (N/A, unknown, 9999) | They poison averages and break casts |
| Impossible negatives | A -4 year old customer, a negative price |
| Mixed types in one column | One bad row breaks a CAST for everyone |
| Invalid emails, future dates | Bad data that sails through a schema check |
| Leading zeros on IDs | 007 becomes 7 the moment anything casts it |
| Stray whitespace | 'Toronto' and ' Toronto' are two different cities to a GROUP BY |
| Outliers, constant columns, mostly-empty columns | Worth a human look before you trust the file |

## Fix-up SQL

For the mechanical stuff it writes Postgres-flavoured SQL you can
review and run, for example turning placeholders into real NULLs and
trimming whitespace. The judgement calls (is that 15000 a typo or a
whale?) stay with you, which is where they belong.

## Use it as a library

```python
from csv_xray import analyze, format_report, load_rows

report = analyze(load_rows(open("sample.csv").read()))
print(report.score, report.grade)
print(format_report(report))
```

## Tests

```bash
python3 -m unittest
```

## Tools used

Built with plain Python (standard library only), prototyped with
Replit Agent, refined with GitHub Copilot, and checked against the
kind of messy exports I used to untangle as a data analyst at Motive,
where fleet telematics data never arrived as clean as the schema
promised.
