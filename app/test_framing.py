import unittest

import numpy as np
from edit import (
    CAMERA_DEAD_ZONE,
    MAX_CAMERA_PAN_CROPS_PER_SECOND,
    smooth_camera,
)


class CameraSmoothingTests(unittest.TestCase):
    def test_pan_speed_is_limited_after_a_large_subject_jump(self):
        fps = 30
        crop_width = 760
        positions = np.full(180, 960.0)
        positions[30:] += 400

        camera = smooth_camera(positions, crop_width, fps)
        max_step = MAX_CAMERA_PAN_CROPS_PER_SECOND * crop_width / fps

        self.assertLessEqual(np.max(np.abs(np.diff(camera))), max_step + 1e-9)
        self.assertGreater(camera[-1], camera[0])
        self.assertLess(camera[-1], positions[-1])

    def test_small_subject_jitter_stays_inside_dead_zone(self):
        crop_width = 760
        positions = 960 + np.tile([-8.0, 8.0], 60)

        camera = smooth_camera(positions, crop_width)

        self.assertLess(np.ptp(camera), crop_width * CAMERA_DEAD_ZONE)

    def test_empty_tracking_data_returns_empty_camera_path(self):
        camera = smooth_camera(np.array([]), cw=760)

        self.assertEqual(camera.size, 0)


if __name__ == "__main__":
    unittest.main()
