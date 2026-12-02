import unittest
from unittest.mock import patch

import hardware


class GpuSafetyTests(unittest.TestCase):
    def setUp(self):
        self.safe_status = {"temperature": 42, "free_memory": 5200, "utilization": 10}

    def test_whisper_gpu_can_be_enabled_without_enabling_other_gpu_work(self):
        with patch.object(hardware, "GPU_CPU_ONLY", True), \
                patch.object(hardware, "WHISPER_GPU_ENABLED", True):
            self.assertTrue(hardware.whisper_gpu_status_is_safe(self.safe_status, 4500))
            self.assertFalse(hardware.gpu_status_is_safe(self.safe_status))

    def test_whisper_gpu_requires_enable_flag_and_safe_telemetry(self):
        with patch.object(hardware, "WHISPER_GPU_ENABLED", False):
            self.assertFalse(hardware.whisper_gpu_status_is_safe(self.safe_status, 4500))

        with patch.object(hardware, "WHISPER_GPU_ENABLED", True):
            self.assertFalse(hardware.whisper_gpu_status_is_safe(
                {**self.safe_status, "temperature": hardware.GPU_MAX_TEMP_C}, 4500
            ))
            self.assertFalse(hardware.whisper_gpu_status_is_safe(
                {**self.safe_status, "free_memory": 4499}, 4500
            ))
            self.assertFalse(hardware.whisper_gpu_status_is_safe(
                {**self.safe_status, "utilization": hardware.GPU_MAX_UTILIZATION}, 4500
            ))


if __name__ == "__main__":
    unittest.main()
