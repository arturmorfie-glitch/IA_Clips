import json
import unittest
from unittest.mock import Mock, patch

import performance
import publish


class PerformanceCsvTests(unittest.TestCase):
    def test_reads_template_rows_and_skips_unfilled_clip_rows(self):
        content = (
            "project,clip_file,clip_id,platform,measured_on,views,likes,comments,shares,saves,average_watch_seconds\n"
            "project-a,Clip_01/clip.mp4,clip-id,,,,,,,,\n"
            "project-a,Clip_01/clip.mp4,clip-id,tiktok,2026-12-01,120,9,2,3,4,18.5\n"
        ).encode("utf-8-sig")

        entries = performance.parse_performance_csv(content)

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["_line_number"], 3)
        self.assertEqual(entries[0]["views"], 120)
        self.assertEqual(entries[0]["likes"], 9)
        self.assertEqual(entries[0]["average_watch_seconds"], 18.5)

    def test_rejects_duplicate_clip_platform_rows(self):
        content = (
            "project,clip_file,clip_id,platform,measured_on,views\n"
            "project-a,Clip_01/clip.mp4,clip-id,tiktok,2026-12-01,120\n"
            "project-a,Clip_01/clip.mp4,clip-id,tiktok,2026-12-02,140\n"
        ).encode("utf-8")

        with self.assertRaisesRegex(performance.PerformanceCsvError, "repite el mismo clip"):
            performance.parse_performance_csv(content)

    def test_rejects_negative_metrics(self):
        content = (
            "project,clip_file,clip_id,platform,measured_on,views,likes\n"
            "project-a,Clip_01/clip.mp4,clip-id,tiktok,2026-12-01,120,-1\n"
        ).encode("utf-8")

        with self.assertRaisesRegex(performance.PerformanceCsvError, "no puede ser negativo"):
            performance.parse_performance_csv(content)

    def test_accepts_semicolon_delimited_csv_from_spreadsheet_apps(self):
        content = (
            "project;clip_file;clip_id;platform;measured_on;views\n"
            "project-a;Clip_01/clip.mp4;clip-id;youtube_shorts;2026-12-01;120\n"
        ).encode("utf-8")

        entries = performance.parse_performance_csv(content)

        self.assertEqual(entries[0]["platform"], "youtube_shorts")
        self.assertEqual(entries[0]["views"], 120)


class PerformanceSummaryTests(unittest.TestCase):
    @staticmethod
    def record(project, filename, views, average_watch, duration, signals=None, likes=0):
        return {
            "project": project,
            "clip_file": filename,
            "platform": "tiktok",
            "views": views,
            "likes": likes,
            "comments": 0,
            "shares": 0,
            "saves": 0,
            "average_watch_seconds": average_watch,
            "duration_seconds": duration,
            "signals": signals or {},
        }

    def test_calculates_view_weighted_retention_and_engagement(self):
        records = [
            self.record("a", "clip-a.mp4", 100, 5, 20, likes=5),
            self.record("b", "clip-b.mp4", 300, 15, 30, likes=35),
        ]

        summary = performance.performance_summary(records)

        self.assertEqual(summary["views"], 400)
        self.assertEqual(summary["average_retention_pct"], 43.8)
        self.assertEqual(summary["engagement_pct"], 10.0)
        self.assertEqual(summary["tracked_clips"], 2)
        self.assertEqual(summary["insights"], [])

    def test_only_emits_a_descriptive_pattern_with_six_distinct_clips(self):
        records = []
        for index, signal in enumerate((1, 2, 3, 7, 8, 9)):
            average_watch = 10 if signal <= 3 else 40
            records.append(self.record(
                "project", f"clip-{index}.mp4", 100, average_watch, 50,
                signals={"hook": signal},
            ))

        insights = performance.performance_insights(records)

        self.assertEqual(len(insights), 1)
        self.assertEqual(insights[0]["signal"], "hook")
        self.assertEqual(insights[0]["difference_pct"], 60.0)
        self.assertEqual(insights[0]["higher_sample"], 3)
        self.assertEqual(insights[0]["lower_sample"], 3)

    def test_learning_requires_view_volume_and_a_material_retention_difference(self):
        records = [
            self.record(
                "project", f"clip-{index}.mp4", 100, 10 if signal <= 3 else 40, 50,
                signals={"hook": signal},
            )
            for index, signal in enumerate((1, 2, 3, 7, 8, 9))
        ]

        prior = performance.performance_learning_prior(records)

        self.assertEqual(prior["hook"]["direction"], 1)
        self.assertEqual(prior["hook"]["median_score"], 5.0)
        self.assertTrue(performance.performance_summary(records)["learning_active"])

        low_volume = [{**record, "views": 99} for record in records]
        self.assertEqual(performance.performance_learning_prior(low_volume), {})

        no_difference = [{**record, "average_watch_seconds": 25} for record in records]
        self.assertEqual(performance.performance_learning_prior(no_difference), {})

    def test_multiple_platforms_for_one_clip_do_not_inflate_sample_count(self):
        records = []
        for index, signal in enumerate((2, 8, 2)):
            for platform in ("tiktok", "instagram_reels"):
                record = self.record(
                    "project", f"clip-{index}.mp4", 200, 10 if signal == 2 else 40, 50,
                    signals={"hook": signal},
                )
                records.append({**record, "platform": platform})

        self.assertEqual(performance.performance_learning_prior(records), {})


class GeneratedMetadataTests(unittest.TestCase):
    def test_model_output_cannot_replace_clip_identity_or_analysis_signals(self):
        response = Mock()
        response.json.return_value = {"message": {"content": json.dumps({
            "title": "Título generado",
            "file": "otro.mp4",
            "clip_id": "id-inventado",
            "signals": {"hook": 0},
            "hashtags": ["#clips"],
        })}}
        base = {
            "file": "Clip_01/clip.mp4",
            "clip_id": "stable-id",
            "signals": {"hook": 8},
        }

        with patch.object(publish.requests, "post", return_value=response), \
                patch.object(publish, "ollama_gpu_options", return_value={"num_gpu": 0}):
            result = publish.metadata("Texto de prueba", base)

        self.assertEqual(result["title"], "Título generado")
        self.assertEqual(result["file"], base["file"])
        self.assertEqual(result["clip_id"], base["clip_id"])
        self.assertEqual(result["signals"], base["signals"])


if __name__ == "__main__":
    unittest.main()
