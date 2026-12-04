import unittest

from capture import Guide
from transport import RegistrationPace


class RegistrationPaceTests(unittest.TestCase):
    def test_small_initial_steps_and_one_wider_step_after_stall(self):
        pace = RegistrationPace()
        waiting = Guide("right", "waiting", False, 2, 5)
        self.assertEqual(pace.scale(waiting, 0), .5)
        self.assertEqual(pace.scale(waiting, .4), .5)
        self.assertEqual(pace.scale(waiting, 4.1), 1.)
        self.assertEqual(pace.scale(waiting, 4.5), .5)
        self.assertFalse(waiting.ready)
        self.assertEqual(pace.scale(Guide("hold", "blur", False, 2, 5), 1.7), 1.)
        self.assertEqual(pace.scale(Guide("left", "moving", False, 3, 5), 2.), .5)
        self.assertEqual(pace.scale(Guide("none", "done", True, 5, 5), 2.4), 1.)
        self.assertEqual(pace.scale(Guide("up", "new", False, 0, 5), 3.), .5)
