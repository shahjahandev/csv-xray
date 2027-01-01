import unittest

from csv_xray import DEMO_CSV, analyze, load_rows


def issues(report):
    return {f.issue for f in report.findings}


class TestCsvXray(unittest.TestCase):
    def test_demo_catches_the_planted_problems(self):
        report = analyze(load_rows(DEMO_CSV))
        found = issues(report)
        self.assertIn("duplicate rows", found)
        self.assertIn("impossible negatives", found)
        self.assertIn("invalid emails", found)
        self.assertIn("dates from the future", found)
        self.assertIn("placeholder values pretending to be data", found)
        self.assertIn("leading zeros", found)
        self.assertLess(report.score, 75)

    def test_clean_csv_scores_well(self):
        rows = load_rows("id,name,age\n1,Ana,30\n2,Ben,41\n3,Cid,25\n4,Dee,33\n")
        report = analyze(rows)
        self.assertEqual(report.findings, [])
        self.assertEqual(report.score, 100)
        self.assertEqual(report.grade, "A")

    def test_fix_sql_is_generated_for_placeholders(self):
        rows = load_rows("id,city\n1,N/A\n2,Toronto\n")
        report = analyze(rows, table="customers")
        sql = [f.fix_sql for f in report.findings if f.fix_sql]
        self.assertTrue(any("customers" in s and "NULL" in s for s in sql))

    def test_mixed_capitalisation_is_flagged(self):
        rows = load_rows("id,city\n1,Toronto\n2,toronto\n3,TORONTO\n4,Brampton\n")
        report = analyze(rows)
        self.assertIn("same value, different capitalisation", issues(report))

    def test_consistent_capitalisation_is_not_flagged(self):
        rows = load_rows("id,city\n1,Toronto\n2,Toronto\n3,Brampton\n")
        report = analyze(rows)
        self.assertNotIn("same value, different capitalisation", issues(report))

    def test_mixed_date_formats_are_flagged(self):
        rows = load_rows("id,signup\n1,2024-03-11\n2,12/03/2024\n3,2024-03-13\n")
        report = analyze(rows)
        self.assertIn("mixed date formats", issues(report))

    def test_single_date_format_is_not_flagged(self):
        rows = load_rows("id,signup\n1,2024-03-11\n2,2024-03-12\n3,2024-03-13\n")
        report = analyze(rows)
        self.assertNotIn("mixed date formats", issues(report))

    def test_empty_input(self):
        report = analyze([])
        self.assertEqual(report.score, 0)


if __name__ == "__main__":
    unittest.main()
