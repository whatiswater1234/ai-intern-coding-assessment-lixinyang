import unittest


class FailureTests(unittest.TestCase):
    def test_intentional_failure(self):
        self.assertEqual("actual", "expected", "Intentional failure for the demo")
