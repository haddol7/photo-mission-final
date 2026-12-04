"""Synthetic projection inputs check diversity rules, not physical-camera movement."""

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.append(str(ROOT / "final_project/Edge_System/tests"))

from capture import Registration, Target
from fixture_foreground import FixtureForegroundCase, synthetic_foreground


def projected(image, horizontal=0.0, vertical=0.0, roll=0.0):
    """Return a centered projective transformation in normalized image coordinates."""
    rows, columns = image.shape[:2]
    to_center = np.array([[1,0,-.5],[0,1,-.5],[0,0,1]], dtype=float)
    from_center = np.array([[1,0,.5],[0,1,.5],[0,0,1]], dtype=float)
    angle = np.radians(roll)
    camera = np.array([[np.cos(angle),-np.sin(angle),0],
                       [np.sin(angle),np.cos(angle),0],
                       [horizontal,vertical,1]], dtype=float)
    normalizer = np.diag([1/columns,1/rows,1])
    pixels = np.linalg.inv(normalizer) @ from_center @ camera @ to_center @ normalizer
    return cv2.warpPerspective(image,pixels,(columns,rows),borderValue=(155,155,155))


def registration_sequence(image, extra=False):
    views = [(0,0),(.4,0),(-.4,0),(0,.4),(0,-.4)]
    if extra:
        views += [(.7,0),(-.7,0),(0,.7),(0,-.7)]
    return [projected(image,h,v) for h,v in views]


def enroll_for_test(image):
    with synthetic_foreground():
        registration = Registration()
        for index,frame in enumerate(registration_sequence(image)):
            registration.observe(frame,index*.5)
        outcome=registration.finish()
    if outcome.target is None:
        raise AssertionError(outcome.reason)
    return Target.decode(outcome.target)


class MultiviewRegistrationTests(FixtureForegroundCase):
    @classmethod
    def setUpClass(cls):
        from test_capture import patterned_object
        cls.image=patterned_object(1234)

    def test_five_quality_observations_form_foreground_target(self):
        registration=Registration()
        for index,frame in enumerate(registration_sequence(self.image)):
            result=registration.observe(frame,index*.5)
            self.assertEqual(result.captured_views,index+1,result.reason)
            self.assertEqual(result.required_views,5)
            self.assertEqual(result.ready,index>=4)
        self.assertTrue(result.ready)
        target=Target.decode(registration.finish().target)
        self.assertEqual(len(target.views),5)
        self.assertEqual(target.registration_revision,4)
        self.assertEqual(len(target.silhouettes),5)
        self.assertEqual(len(target.colors),5)
        self.assertEqual(len(target.reference_images),5)
        np.testing.assert_array_equal(target.reference_images[0].original_shape,self.image.shape[:2])

    def test_pure_roll_cannot_complete(self):
        registration=Registration()
        for index,angle in enumerate((0,8,16,-8,-16,24,-24)):
            result=registration.observe(projected(self.image,roll=angle),index*.5)
            self.assertFalse(result.ready)
        self.assertEqual(len(registration.views),1)

    def test_diverse_horizontal_projections_do_not_claim_real_depth(self):
        registration=Registration()
        for index,perspective in enumerate((0,.3,-.3,.5,-.5,.7,-.7)):
            result=registration.observe(projected(self.image,horizontal=perspective),index*.5)
        self.assertTrue(result.ready,result.reason)
        target=Target.decode(registration.finish().target)
        self.assertGreaterEqual(len(target.views),5)
        self.assertFalse(target.spatial)

    def test_diverse_observations_do_not_require_four_projection_signs(self):
        registration=Registration()
        perspectives=[(0,0),(.4,0),(.7,0),(0,.4),(0,.7)]
        for index,(horizontal,vertical) in enumerate(perspectives):
            result=registration.observe(projected(self.image,horizontal,vertical),index*.5)
            self.assertEqual(result.ready,index>=4)
        self.assertEqual(len(registration.views),5)
        self.assertTrue(result.ready)
        self.assertEqual(registration.finish().status,"registered")
        self.assertFalse(Target.decode(registration.finish().target).spatial)

    def test_observation_order_does_not_require_a_fixed_axis_sequence(self):
        registration=Registration()
        frames=registration_sequence(self.image)
        for index,frame in enumerate((frames[0],frames[4],frames[3],frames[2],frames[1])):
            result=registration.observe(frame,index*.5)
        self.assertTrue(result.ready,result.reason)

    def test_optional_new_views_continue_after_ready_until_nine(self):
        registration=Registration()
        for index,frame in enumerate(registration_sequence(self.image,extra=True)):
            result=registration.observe(frame,index*.5)
            self.assertEqual(len(registration.views),index+1,result.reason)
            self.assertEqual(result.ready,index>=4)
        final=registration.finish()
        self.assertEqual(len(Target.decode(final.target).views),9)
        registration.observe(self.image,8)
        self.assertEqual(len(registration.views),9)

    def test_static_shift_and_zoom_do_not_add_views(self):
        from test_capture import translate
        registration=Registration()
        for index,dx in enumerate((0,-35,35,-50,50,0)):
            result=registration.observe(translate(self.image,dx),index*.5)
            self.assertFalse(result.ready)
        self.assertEqual(len(registration.views),1)
        first=registration.viewpoint_signature(np.eye(3))
        for index,scale in enumerate((.9,1.08,1.15),start=6):
            matrix=cv2.getRotationMatrix2D((self.image.shape[1]/2,self.image.shape[0]/2),0,scale)
            image=cv2.warpAffine(self.image,matrix,self.image.shape[1::-1],borderValue=(155,155,155))
            result=registration.observe(image,index*.5)
            self.assertFalse(result.ready)
            self.assertEqual(len(registration.views),1)
        for angle in (0,25,-35,90):
            rad=np.radians(angle)
            mat=np.array([[np.cos(rad),-np.sin(rad),.1],[np.sin(rad),np.cos(rad),-.15],[0,0,1]])
            mat[:2,:2]*=1.2
            np.testing.assert_allclose(first,registration.viewpoint_signature(mat),atol=1e-6)

    def test_foreground_artifact_requires_at_least_five_observations(self):
        registration=Registration()
        registration.observe(self.image,0)
        registration.observe(registration_sequence(self.image)[1],.5)
        for revision in (3,4):
            with self.subTest(revision=revision),self.assertRaises(ValueError):
                Target(registration.views,False,registration.colors,registration_revision=revision,
                       silhouettes=registration.masks,
                       reference_images=registration.reference_images if revision==4 else []).encode()

    def test_five_slots_without_geometric_span_are_not_sufficient(self):
        registration=Registration()
        signature=registration.viewpoint_signature(np.eye(3))
        registration.views=[object()]*5
        registration.view_signatures=[signature.copy() for _ in range(5)]
        self.assertFalse(registration.coverage_ready())


if __name__=="__main__":
    unittest.main()
