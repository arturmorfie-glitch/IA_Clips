import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import analyze


class AnalysisCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_transcripts_dir = analyze.DIRS["Transcripts"]
        analyze.DIRS["Transcripts"] = Path(self.temp_dir.name)
        self.transcript = {
            "language": "es",
            "segments": [{"start": 0.0, "end": 40.0, "text": "Una idea completa termina aquí."}],
        }

    def tearDown(self):
        analyze.DIRS["Transcripts"] = self.original_transcripts_dir
        self.temp_dir.cleanup()

    @staticmethod
    def response():
        scores = {name: 9 for name in analyze.W}
        return json.dumps({"clips": [{
            "start": 0,
            "end": 40,
            "title": "Una idea completa",
            "context_line": "Contexto breve",
            "self_contained": 0.9,
            **scores,
        }]})

    def test_reuses_selection_without_calling_the_model_again(self):
        with patch.object(analyze, "summarize_once", return_value="Resumen") as summarize, \
                patch.object(analyze, "chat", return_value=self.response()) as chat:
            first = analyze.select(self.transcript, top_n=1)

        with patch.object(analyze, "summarize_once", side_effect=AssertionError("summary cache miss")), \
                patch.object(analyze, "chat", side_effect=AssertionError("analysis cache miss")):
            second = analyze.select(self.transcript, top_n=1)

        self.assertEqual(first, second)
        summarize.assert_called_once()
        chat.assert_called_once()

    def test_transcript_and_requested_count_are_part_of_the_cache_key(self):
        with patch.object(analyze, "summarize_once", return_value="Resumen"), \
                patch.object(analyze, "chat", return_value=self.response()) as chat:
            analyze.select(self.transcript, top_n=1)
            analyze.select(self.transcript, top_n=2)
            changed = {
                **self.transcript,
                "segments": [{"start": 0.0, "end": 40.0, "text": "Una historia distinta termina aquí."}],
            }
            analyze.select(changed, top_n=1)

        self.assertEqual(chat.call_count, 3)

    def test_cpu_and_gpu_analysis_use_distinct_cache_entries(self):
        with patch.object(analyze, "ollama_gpu_options", side_effect=[
                {"num_gpu": 0}, {"num_gpu": 22}]):
            cpu_path = analyze.analysis_cache_path(self.transcript, top_n=1, use_gpu=False)
            gpu_path = analyze.analysis_cache_path(self.transcript, top_n=1, use_gpu=True)
        self.assertNotEqual(cpu_path, gpu_path)

    def test_ollama_gpu_error_retries_once_in_cpu_mode(self):
        gpu_response = Mock()
        gpu_response.raise_for_status.side_effect = analyze.requests.HTTPError("GPU out of memory")
        cpu_response = Mock()
        cpu_response.json.return_value = {"message": {"content": "Resumen local"}}
        gpu_state = {"enabled": True, "failed": False}

        with patch.object(analyze, "ollama_gpu_options", return_value={"num_gpu": 22}), \
                patch.object(analyze.requests, "post", side_effect=[gpu_response, cpu_response]) as post, \
                patch.object(analyze, "release_ollama_models") as release:
            result = analyze.chat("Resume este video", gpu_state=gpu_state)

        self.assertEqual(result, "Resumen local")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0].kwargs["json"]["options"]["num_gpu"], 22)
        self.assertEqual(post.call_args_list[1].kwargs["json"]["options"]["num_gpu"], 0)
        self.assertEqual(gpu_state, {"enabled": False, "failed": True})
        release.assert_called_once()

    def test_failed_window_is_not_cached_as_a_complete_selection(self):
        with patch.object(analyze, "summarize_once", return_value="Resumen"), \
                patch.object(analyze, "chat", side_effect=RuntimeError("temporary model error")) as chat:
            self.assertEqual(analyze.select(self.transcript, top_n=1), [])
            cache_path = analyze.analysis_cache_path(self.transcript, top_n=1)
            self.assertFalse(cache_path.exists())

            chat.side_effect = None
            chat.return_value = self.response()
            self.assertTrue(analyze.select(self.transcript, top_n=1))

        self.assertEqual(chat.call_count, 2)

    def test_corrupt_cache_is_recomputed(self):
        cache_path = analyze.analysis_cache_path(self.transcript, top_n=1)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text("{", encoding="utf-8")

        with patch.object(analyze, "summarize_once", return_value="Resumen"), \
                patch.object(analyze, "chat", return_value=self.response()) as chat:
            result = analyze.select(self.transcript, top_n=1)

        self.assertTrue(result)
        chat.assert_called_once()
        self.assertTrue(analyze.valid_cached_clips(
            json.loads(cache_path.read_text(encoding="utf-8"))["clips"]
        ))

    def test_performance_prior_reranks_cached_candidates_without_reanalysis(self):
        cache_path = analyze.analysis_cache_path(self.transcript, top_n=1)
        low_hook = {"start": 0, "end": 40, "score": 80, "title": "Gancho bajo", "hook": 2}
        high_hook = {"start": 0, "end": 40, "score": 80, "title": "Gancho alto", "hook": 8}
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({
            "version": analyze.ANALYSIS_CACHE_VERSION,
            "clips": [low_hook],
            "candidates": [low_hook, high_hook],
        }), encoding="utf-8")
        prior = {"hook": {"median_score": 5, "direction": 1, "strength": 1}}

        with patch.object(analyze, "summarize_once", side_effect=AssertionError("summary cache miss")), \
                patch.object(analyze, "chat", side_effect=AssertionError("analysis cache miss")):
            result = analyze.select(self.transcript, top_n=1, performance_prior=prior)

        self.assertEqual(result[0]["title"], "Gancho alto")

    def test_performance_prior_cannot_rescue_candidates_below_quality_floor(self):
        candidate = {
            "start": 0,
            "end": 40,
            "score": analyze.MIN_FALLBACK_SCORE - 1,
            "title": "Puntuación baja",
            "hook": 10,
        }
        prior = {"hook": {"median_score": 0, "direction": 1, "strength": 1}}

        result = analyze.choose_candidates([candidate], top_n=1, performance_prior=prior)

        self.assertEqual(result, [])

    def test_cache_validation_rejects_boolean_timestamps(self):
        clip = {"start": True, "end": 40, "score": 80, "title": "Clip"}
        self.assertFalse(analyze.valid_cached_clips([clip]))


if __name__ == "__main__":
    unittest.main()
