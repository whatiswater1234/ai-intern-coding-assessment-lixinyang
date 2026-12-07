import sys
from time import sleep
import unittest


class SlowTests(unittest.TestCase):
    def test_slow(self):
        print("Slow test is running")
        print("Waiting in the slow test", file=sys.stderr)
        sleep(20)
