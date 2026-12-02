import unittest
from unittest.mock import patch

import hardware


class GpuSafetyTests(unittest.TestCase):
    def setUp(self):
        self.safe_status = {"temperature": 42, "free_memory": 7000, "utilization": 10}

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

    def test_ollama_gpu_uses_a_bounded_layer_count_and_memory_preflight(self):
        with patch.object(hardware, "OLLAMA_GPU_ENABLED", True):
            self.assertEqual(hardware.ollama_gpu_options(use_gpu=True), {"num_gpu": 22})
            self.assertTrue(hardware.ollama_gpu_status_is_safe(self.safe_status))
            self.assertFalse(hardware.ollama_gpu_status_is_safe(
                {**self.safe_status, "free_memory": 6499}
            ))
            self.assertTrue(hardware.ollama_gpu_resources_are_safe(
                {**self.safe_status, "utilization": 97}
            ))
            self.assertFalse(hardware.ollama_gpu_resources_are_safe(
                {**self.safe_status, "free_memory": 1499}
            ))

        self.assertEqual(hardware.ollama_gpu_options(), {"num_gpu": 0})

    def test_nvenc_checks_headroom_before_start_and_during_render(self):
        with patch.object(hardware, "NVENC_GPU_ENABLED", True):
            self.assertTrue(hardware.nvenc_gpu_status_is_safe(self.safe_status))
            self.assertFalse(hardware.nvenc_gpu_status_is_safe(
                {**self.safe_status, "utilization": hardware.GPU_MAX_UTILIZATION}
            ))
            self.assertTrue(hardware.nvenc_gpu_resources_are_safe(
                {**self.safe_status, "utilization": 97}
            ))
            self.assertFalse(hardware.nvenc_gpu_resources_are_safe(
                {**self.safe_status, "free_memory": hardware.NVENC_RUNTIME_MIN_FREE_MEMORY_MB - 1}
            ))


if __name__ == "__main__":
    unittest.main()
