"""Useful extra observations may fill a bounded foreground reference bank."""

import numpy as np
from types import SimpleNamespace

from capture import Registration, Target
from fixture_foreground import FixtureForegroundCase
from test_capture import patterned_object
from test_multiview_registration import registration_sequence


class RegistrationCollectionTests(FixtureForegroundCase):
    def test_repeated_view_explores_another_direction_without_adding_references(self):
        state = Registration()
        state.current_segmentation = SimpleNamespace(bbox=(0., 0., 1., 1.),
                mask=np.full(self.image.shape[:2], 255, np.uint8))
        self.assertEqual(state._untried_direction(self.image, 0, 'right'), 'right')
        self.assertEqual(state._untried_direction(self.image, .2, 'right'), 'right')
        self.assertNotEqual(state._untried_direction(self.image, .8, 'right'), 'right')
        self.assertEqual(len(state.views), 0)
        state.set_region((.1, .1, .8, .8))
        self.assertFalse(state._explored_views)

    @classmethod
    def setUpClass(cls):
        cls.image = patterned_object(1234)

    def ready_registration(self):
        registration = Registration()
        for index, image in enumerate(registration_sequence(self.image)):
            registration.observe(image, index * .5)
        self.assertEqual(registration.finish().status, 'registered')
        return registration

    def test_useful_observations_continue_after_readiness_to_capacity(self):
        registration = self.ready_registration()
        for index, image in enumerate(registration_sequence(self.image, extra=True)[5:], start=5):
            guide = registration.observe(image, index * .5)
            self.assertTrue(guide.ready)
            self.assertEqual(len(registration.views), index + 1)
        self.assertEqual(len(Target.decode(registration.finish().target).views), 9)
        registration.observe(self.image, 8)
        self.assertEqual(len(registration.views), 9)

    def test_duplicate_frames_do_not_consume_reference_slots(self):
        registration = self.ready_registration()
        before = Target.decode(registration.finish().target)
        for index in range(6, 12):
            registration.observe(self.image, index * .5)
        after = Target.decode(registration.finish().target)
        self.assertEqual(len(after.views), 5)
        for first, retained in zip(before.views, after.views, strict=True):
            np.testing.assert_array_equal(first.points, retained.points)
            np.testing.assert_array_equal(first.descriptors, retained.descriptors)

    def test_full_bank_without_required_span_never_reports_ready(self):
        registration = Registration()
        registration.views = [object()] * 9
        registration.view_signatures = [registration.viewpoint_signature(np.eye(3))] * 9
        guide = registration.observe(self.image, 0)
        self.assertFalse(guide.ready)
        self.assertEqual(guide.direction, 'hold')
        self.assertEqual(registration.finish().status, 'retry')
