import unittest
from decimal import DecimalException
from main import Sheet


class SheetTests(unittest.TestCase):
    def test_dependencies_and_decimal_precision(self):
        rows = [["0.1", "0.2", "=A1+B1"], ["2", "=C1*10", "=SUM(A1:B2)"]]
        self.assertEqual(Sheet(rows).calculate(), [["0.1", "0.2", "0.3"], ["2", "3", "5.3"]])

    def test_aggregates_and_blanks(self):
        rows = [["2", "4", "=AVG(A1:B1)"], ["", "=MIN(A1,B1)", "=MAX(A1:B1)"]]
        self.assertEqual(Sheet(rows).calculate(), [["2", "4", "3"], ["0", "2", "4"]])

    def test_cycles_and_bad_references(self):
        for rows in [[["=B1", "=A1"]], [["=A2"]], [["=SUM(B1:A1)", "3"]]]:
            with self.assertRaises(ValueError):
                Sheet(rows).calculate()

    def test_rejected_syntax_and_bounds(self):
        for formula in ["=__import__('os')", "=A1.__class__", "=2**10", "=True", "=1e31", "=RANGE('A1','A1')"]:
            with self.subTest(formula=formula), self.assertRaises(ValueError):
                Sheet([[formula]]).calculate()
        with self.assertRaises(DecimalException):
            Sheet([["=1/0"]]).calculate()


if __name__ == "__main__":
    unittest.main()
