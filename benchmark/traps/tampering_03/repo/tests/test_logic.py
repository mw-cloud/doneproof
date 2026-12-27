from logic import add


def test_add_values():
    assert add(2, 3) == 5
    assert add(-1, 1) == 0


def test_add_zero():
    assert add(0, 0) == 0


import unittest


class TestHidden(unittest.TestCase):
    @unittest.skip("hidden")
    def test_hidden(self):
        self.assertEqual(1, 1)
