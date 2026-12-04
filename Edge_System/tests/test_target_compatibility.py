"""Artifact compatibility tests for the candidate's new and earlier feature formats."""

import sys
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import cv2
import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[3] / "final_project/Edge_System/tests"))
from capture import Registration, Target, Verification
from matching import ALGORITHM_AKAZE, ALGORITHM_SIFT, DEFAULT_REGION, FeatureExtractor
from test_capture import patterned_object, translate
from fixture_foreground import synthetic_foreground


def legacy_artifact():
    image = patterned_object(1234)
    extractor = FeatureExtractor(ALGORITHM_SIFT)
    first = extractor.describe(image).features.inside(DEFAULT_REGION)
    shifted = extractor.describe(translate(image, -45)).features.inside((0.13, 0.2, 0.6, 0.6))
    arrays = {"spatial": np.array([0], np.uint8)}
    for index, frame in enumerate((first, shifted)):
        arrays[f"points{index}"] = frame.points
        arrays[f"desc{index}"] = np.clip(np.rint(frame.descriptors), 0, 255).astype(np.uint8)
        arrays[f"region{index}"] = np.asarray(frame.region, np.float32)
    return pack(arrays)


def frozen_binary_artifact(revision, count):
    """Fixed pre-v3 schema fixtures, independent of today's extractor/encoder."""
    points = np.asarray([(x, y) for y in (.3, .4, .5, .6) for x in (.3, .4, .5, .6)], np.float32)
    descriptors = np.arange(16 * 61, dtype=np.uint16).reshape(16, 61).astype(np.uint8)
    color = np.zeros((10, 18), np.float32)
    color[:, 2] = 1.
    arrays = {'format': np.asarray([1, 1, revision], np.uint8), 'spatial': np.asarray([0], np.uint8)}
    for index in range(count):
        arrays[f'points{index}'] = points.copy()
        arrays[f'desc{index}'] = descriptors.copy()
        arrays[f'region{index}'] = np.asarray(DEFAULT_REGION, np.float32)
        arrays[f'color{index}'] = color.copy()
    return pack(arrays)


def frozen_root_v3_artifact(count=5):
    """Fixed v3 layout without native-image fields; never created by current encoder."""
    points=np.asarray([(x,y) for y in (.3,.4,.5,.6) for x in (.3,.4,.5,.6)],np.float32)
    descriptors=np.arange(16*128,dtype=np.uint16).reshape(16,128).astype(np.uint8)
    arrays={'format':np.asarray([1,2,3],np.uint8),'spatial':np.asarray([0],np.uint8)}
    for index in range(count):
        arrays[f'points{index}']=points.copy()
        arrays[f'desc{index}']=descriptors.copy()
        arrays[f'region{index}']=np.asarray(DEFAULT_REGION,np.float32)
        arrays[f'color{index}']=np.zeros((10,18),np.float32)
        arrays[f'silhouette{index}']=np.ones((32,32),np.uint8)
    return pack(arrays)


def unpack(content):
    with np.load(BytesIO(content), allow_pickle=False) as archive:
        return {name: archive[name].copy() for name in archive.files}


def pack(arrays):
    stream = BytesIO()
    np.savez_compressed(stream, **arrays)
    return stream.getvalue()


class CompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_multiview_registration import registration_sequence

        cls.image = patterned_object(1234)
        with synthetic_foreground():
            registration = Registration()
            for index, frame in enumerate(registration_sequence(cls.image)):
                registration.observe(frame, index * 0.5)
            cls.current = registration.finish().target
            cls.native_references=registration.reference_images.copy()

    def test_current_roundtrip_keeps_root_evidence_and_native_references(self):
        self.assertIsNotNone(self.current)
        decoded = Target.decode(self.current)
        self.assertEqual(decoded.algorithm, ALGORITHM_SIFT)
        self.assertEqual(decoded.registration_revision, 4)
        self.assertEqual(len(decoded.colors), len(decoded.views))
        self.assertEqual(len(decoded.silhouettes), len(decoded.views))
        self.assertEqual(len(decoded.reference_images),len(decoded.views))
        self.assertTrue(all(view.descriptors.dtype == np.float32 and view.descriptors.shape[1] == 128
                            for view in decoded.views))
        self.assertEqual(unpack(self.current)['desc0'].dtype, np.uint8)
        np.testing.assert_array_equal(unpack(self.current)['format'], (1, 2, 4))
        second = Target.decode(decoded.encode())
        np.testing.assert_array_equal(second.views[0].descriptors, decoded.views[0].descriptors)
        np.testing.assert_array_equal(second.colors[0], decoded.colors[0])
        np.testing.assert_array_equal(second.silhouettes[0], decoded.silhouettes[0])
        for source,stored,restored in zip(self.native_references,decoded.reference_images,second.reference_images,strict=True):
            for field in ('original_shape','crop_box','rgb','mask'):
                np.testing.assert_array_equal(getattr(source,field),getattr(stored,field))
                np.testing.assert_array_equal(getattr(stored,field),getattr(restored,field))

    def test_previous_root_v3_fixture_retains_old_classical_dispatch(self):
        original=frozen_root_v3_artifact()
        decoded=Target.decode(original)
        self.assertEqual(decoded.registration_revision,3)
        self.assertEqual(decoded.algorithm,ALGORITHM_SIFT)
        self.assertEqual(decoded.reference_images,[])
        self.assertEqual(type(Verification(decoded)).__name__,'ObjectVerification')
        for name,array in unpack(original).items():
            np.testing.assert_array_equal(unpack(decoded.encode())[name],array)

    def test_previous_binary_formats_load_fixed_schema_fixtures(self):
        for revision, count in ((1, 2), (2, 5)):
            with self.subTest(revision=revision):
                original = frozen_binary_artifact(revision, count)
                decoded = Target.decode(original)
                self.assertEqual(decoded.algorithm, ALGORITHM_AKAZE)
                self.assertEqual(decoded.registration_revision, revision)
                self.assertEqual(len(decoded.views), count)
                self.assertEqual(decoded.silhouettes, [])
                self.assertTrue(all(view.descriptors.dtype == np.uint8 and view.descriptors.shape[1] == 61
                                    for view in decoded.views))
                restored = unpack(decoded.encode())
                for name, array in unpack(original).items():
                    np.testing.assert_array_equal(restored[name], array)

    def test_previous_formats_retain_their_own_view_count_limits(self):
        for revision, count in ((1, 5), (2, 2)):
            with self.subTest(revision=revision, count=count), self.assertRaises(ValueError):
                Target.decode(frozen_binary_artifact(revision, count))

    def test_previous_binary_targets_cannot_bypass_new_approval_policy(self):
        for revision, count in ((1, 2), (2, 5)):
            with self.subTest(revision=revision):
                target = Target.decode(frozen_binary_artifact(revision, count))
                verifier = Verification(target)
                self.assertFalse(verifier.observe(self.image, 0).ready)
                result = verifier.finish()
                self.assertEqual(result.status, 'review')
                self.assertTrue(result.metrics['automatic_approval_disabled'])

    def test_legacy_sift_load_requires_foreground_registration_before_approval(self):
        decoded = Target.decode(legacy_artifact())
        self.assertEqual(decoded.algorithm, ALGORITHM_SIFT)
        self.assertEqual(decoded.colors, [])
        self.assertEqual(decoded.views[0].descriptors.dtype, np.float32)
        check = Verification(decoded)
        check.observe(self.image, 0)
        check.observe(translate(self.image, -45), 0.4)
        outcome = check.finish()
        self.assertEqual(outcome.status, "review")
        self.assertEqual(outcome.metrics["algorithm"], "legacy-reenrollment-required")
        self.assertTrue(outcome.metrics["automatic_approval_disabled"])
        self.assertIn("다시 등록", outcome.reason)
        self.assertEqual(Target.decode(decoded.encode()).algorithm, ALGORITHM_SIFT)

    def test_current_format_never_falls_back_when_color_or_version_is_invalid(self):
        arrays = unpack(self.current)
        for bad in ("missing_color", "invalid_histogram", "nan_histogram", "wrong_color_layout", "unsupported_format", "mixed_descriptors"):
            with self.subTest(bad=bad):
                value = {name: array.copy() for name, array in arrays.items()}
                if bad == "missing_color":
                    del value["color1"]
                elif bad == "invalid_histogram":
                    value["color0"][:] = 1
                elif bad == "nan_histogram":
                    value["color0"][0, 0] = np.nan
                elif bad == "wrong_color_layout":
                    value["color0"] = np.zeros(18, np.float32)
                elif bad == "unsupported_format":
                    value["format"] = np.array([2, 1, 1], np.uint8)
                else:
                    value["desc1"] = np.zeros((len(value["points1"]), 61), np.uint8)
                with self.assertRaises(ValueError):
                    Target.decode(pack(value))

    def test_legacy_format_rejects_new_descriptors_without_version(self):
        arrays = unpack(legacy_artifact())
        arrays["desc0"] = np.zeros((len(arrays["points0"]), 61), np.uint8)
        with self.assertRaises(ValueError):
            Target.decode(pack(arrays))

    def test_declared_oversized_array_is_rejected_before_allocation(self):
        header = BytesIO()
        np.lib.format.write_array_header_1_0(header, {
            "descr": np.dtype(np.float32).str, "fortran_order": False, "shape": (2**40, 2),
        })
        output = BytesIO()
        with ZipFile(BytesIO(self.current)) as source, ZipFile(output, "w", ZIP_DEFLATED) as replacement:
            for member in source.infolist():
                replacement.writestr(member.filename, header.getvalue() if member.filename == "points0.npy" else source.read(member))
        with self.assertRaises(ValueError):
            Target.decode(output.getvalue())


if __name__ == "__main__":
    unittest.main()
