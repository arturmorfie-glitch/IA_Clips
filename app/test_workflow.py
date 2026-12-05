import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import analyze
from editorial import observed_preferences, review_quality_summary, review_variants
from active_speaker import correlation
import api
import pipeline
import publishing
from storage import file_digest


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "original.mp4"
        self.source.write_bytes(b"original")
        self.exports = self.root / "Exports"
        self.exports.mkdir()
        self.processing = self.root / "Processing"
        self.processing.mkdir()
        for patcher in (
            patch.object(api, "DB", self.root / "test.db"),
            patch.dict(api.DIRS, {"Exports": self.exports, "Processing": self.processing}),
            patch.object(api, "start_worker"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        api.init_db()
        self.candidate = {"candidate_id": "one", "start": 0, "end": 35, "title": "Idea",
                          "score": 80, "transcript": "hola"}
        self.analysis = {"source_id": file_digest(self.source), "candidates": [self.candidate],
                         "speech_end": 40, "clips": 0, "requested_clips": 1, "selection_note": None,
                         "stage_seconds": {"total": 1}}

    def test_review_is_persistent_and_rejects_second_submission(self):
        api.enqueue("job", self.source, review=True)
        api.save_job("job", status="review", analysis=self.analysis)
        client = TestClient(api.app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000))
        self.assertEqual(client.get("/api/jobs/job/review").status_code, 200)
        data = {"decisions": [{"candidate_id": "one", "start": 1, "end": 32, "framing": "fit"}]}
        self.assertEqual(client.post("/api/jobs/job/review", json=data).json()["approved"], 1)
        api.init_db()
        row = api.job_row("job")
        self.assertEqual(row["status"], "queued")
        decisions = json.loads(row["decisions"])
        self.assertEqual(decisions["approved"][0]["framing"], "fit")
        self.assertEqual(decisions["approved"][0]["start"], 1)
        self.assertEqual(client.post("/api/jobs/job/review", json=data).status_code, 409)

    def test_alternate_and_draft_are_persisted_without_queuing_render(self):
        api.enqueue("job", self.source, review=True, goal="teach")
        self.candidate["variants"] = [
            {"id": "original", "start": 0, "end": 35},
            {"id": "extend_end", "start": 0, "end": 40},
        ]
        api.save_job("job", status="review", analysis=self.analysis)
        client = TestClient(api.app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000))
        choices = {"version": 0, "decisions": [{"candidate_id": "one", "variant_id": "extend_end", "orientation": "both"}]}
        endpoint = "/api/jobs/job/review"
        self.assertEqual(client.put(endpoint + "/draft", json=choices).json(), {"version": 1})
        self.assertEqual(api.job_row("job")["status"], "review")
        self.assertEqual(api.job_row("job")["goal"], "teach")
        draft = client.get(endpoint).json()
        self.assertEqual(draft["draft"][0]["variant_id"], "extend_end")
        self.assertEqual(client.put(endpoint + "/draft", json=choices).status_code, 409)
        self.assertEqual(client.post(endpoint, json=choices).status_code, 409)
        self.assertEqual(client.post(endpoint, json={**choices, "version": 1}).status_code, 200)
        saved = json.loads(api.job_row("job")["decisions"])
        self.assertEqual(saved["approved"][0]["end"], 40)
        self.assertEqual(saved["approved"][0]["orientation"], "both")
        self.assertEqual(saved["feedback"][0]["edit"]["end_delta"], 5)

    def test_review_preview_uses_light_render_and_reuses_cached_result(self):
        api.enqueue("job", self.source, review=True)
        api.save_job("job", status="review", analysis=self.analysis)
        client = TestClient(api.app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000))
        transcript = {"segments": [{"start": 0, "end": 35, "text": "Idea completa.",
                                    "words": []}]}

        def render(_source, _start, _end, _ass, output, **kwargs):
            output.write_bytes(b"preview-video")

        payload = {"version": 0, "candidate_id": "one", "start": 0, "end": 35,
                   "framing": "fit", "orientation": "vertical"}
        with patch.object(api, "read_transcript", return_value=transcript), patch.object(
            api, "render_vertical", side_effect=render
        ) as renderer:
            stale = client.post("/api/jobs/job/review/preview", json={**payload, "version": 1})
            first = client.post("/api/jobs/job/review/preview", json=payload)
            second = client.post("/api/jobs/job/review/preview", json=payload)
            horizontal = client.post(
                "/api/jobs/job/review/preview", json={**payload, "orientation": "horizontal"}
            )

        self.assertEqual(stale.status_code, 409)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.content, b"preview-video")
        self.assertEqual(second.content, b"preview-video")
        self.assertEqual(horizontal.status_code, 200)
        self.assertEqual(renderer.call_count, 2)
        self.assertEqual(renderer.call_args.kwargs["quality"], "fast")
        self.assertEqual(renderer.call_args_list[0].kwargs["output_dimensions"], (540, 960))
        self.assertEqual(renderer.call_args_list[0].kwargs["orientation"], "vertical")
        self.assertEqual(renderer.call_args_list[1].kwargs["output_dimensions"], (960, 540))
        self.assertEqual(renderer.call_args_list[1].kwargs["orientation"], "horizontal")

    def test_review_saves_structured_feedback_for_quality_reporting(self):
        api.enqueue("job", self.source, review=True)
        api.save_job("job", status="review", analysis=self.analysis)
        client = TestClient(api.app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000))
        result = client.post("/api/jobs/job/review", json={"decisions": [{
            "candidate_id": "one", "approved": False, "reason_code": "framing",
        }]})
        self.assertEqual(result.status_code, 200)
        decisions = json.loads(api.job_row("job")["decisions"])
        self.assertEqual(decisions["feedback"][0]["reason_code"], "framing")

    def test_recover_running_without_discarding_analysis(self):
        api.enqueue("job", self.source)
        api.save_job("job", status="running", analysis=self.analysis)
        api.init_db()
        self.assertEqual(api.job_row("job")["status"], "queued")
        self.assertEqual(json.loads(api.job_row("job")["analysis"]), self.analysis)

    def test_new_revision_does_not_overwrite_legacy_or_redo_committed_render(self):
        legacy = self.exports / "original"
        legacy.mkdir()
        (legacy / "report.json").write_text('{"items":[]}', encoding="utf-8")
        def render(_source, _start, _end, _ass, output, **kwargs):
            output.write_bytes(b"rendered")
        with (patch.object(pipeline, "transcribe", return_value={"segments": []}),
              patch.object(pipeline, "render_vertical", side_effect=render) as encoder,
              patch.object(pipeline, "release_ollama_models"),
              patch.object(pipeline, "thumbnail", side_effect=lambda _source, _time, target: target.write_bytes(b"jpeg")),
              patch.object(pipeline, "metadata", side_effect=KeyError("metadata"))):
            first = pipeline.render_revision(self.source, "job", self.analysis, [self.candidate])
            replay = pipeline.render_revision(self.source, "job", self.analysis, [self.candidate])
        self.assertEqual(first, replay)
        encoder.assert_called_once()
        self.assertEqual((legacy / "report.json").read_text(encoding="utf-8"), '{"items":[]}')
        self.assertEqual(first["items"][0]["title"], "Idea")
        self.assertTrue(self.source.is_file())

    def test_export_both_writes_independent_files_with_one_metadata_call(self):
        def render(_source, _start, _end, _ass, output, **kwargs):
            output.write_bytes(b"rendered")
        clip = {**self.candidate, "orientation": "both"}
        with (patch.object(pipeline, "transcribe", return_value={"segments": []}),
              patch.object(pipeline, "render_vertical", side_effect=render) as encoder,
              patch.object(pipeline, "release_ollama_models"),
              patch.object(pipeline, "thumbnail", side_effect=lambda _source, _time, target: target.write_bytes(b"jpeg")),
              patch.object(pipeline, "metadata", side_effect=lambda _text, base, _title: base) as metadata):
            result = pipeline.render_revision(self.source, "both", self.analysis, [clip])
        self.assertEqual((result["clips"], result["exports"]), (1, 2))
        self.assertEqual([call.kwargs["orientation"] for call in encoder.call_args_list], ["vertical", "horizontal"])
        self.assertEqual(len({item["clip_id"] for item in result["items"]}), 2)
        for item in result["items"]:
            self.assertTrue((self.exports / result["video"] / item["file"]).is_file())
        metadata.assert_called_once()

    def test_old_snapshot_does_not_overwrite_latest(self):
        item = {"project": "project", "clip_file": "clip.mp4", "clip_id": "clip",
                "platform": "tiktok", "average_watch_seconds": 20, "likes": 0,
                "comments": 0, "shares": 0, "saves": 0}
        with api.db() as conn:
            api.save_performance_entry(conn, {**item, "measured_on": date(2026, 12, 2), "views": 100})
            api.save_performance_entry(conn, {**item, "measured_on": date(2026, 12, 1), "views": 80})
            self.assertEqual(conn.execute("SELECT views FROM clip_performance").fetchone()[0], 100)
            self.assertEqual(conn.execute("SELECT count(*) FROM performance_snapshots").fetchone()[0], 2)

    def test_publication_is_bound_to_connection_not_generic_youtube_account_id(self):
        with api.db() as conn:
            conn.execute("""INSERT INTO publishing_accounts
                (connection_id,platform,account_id,username,label,privacy_options,credentials,connected_at)
                VALUES ('new','youtube','generic','New account','New account','[]',X'00','now')""")
        with self.assertRaisesRegex(publishing.PublishingError, "cuenta aprobada"):
            api.publication_context({"platform": "youtube", "connection_id": "old"})

    def test_oversized_content_length_is_rejected_before_loading_body(self):
        client = TestClient(api.app, base_url="http://127.0.0.1", client=("127.0.0.1", 51000))
        with patch.object(api, "MAX_VIDEO_BYTES", 10):
            result = client.post("/api/upload", content=b"", headers={"Content-Length": "2000000"})
        self.assertEqual(result.status_code, 413)


class SelectionTests(unittest.TestCase):
    def test_review_quality_summary_counts_only_explicit_reasons(self):
        reviews = [({}, {"feedback": [
            {"approved": True, "reason_code": "hook"},
            {"approved": False, "reason_code": "framing"},
            {"approved": False, "reason_code": None},
        ]})]
        summary = review_quality_summary(reviews)
        self.assertEqual(summary["reviewed_candidates"], 3)
        self.assertEqual(summary["accepted"], 1)
        self.assertEqual(summary["acceptance_pct"], 33.3)
        self.assertEqual(
            summary["reasons"],
            [{"id": "framing", "label": "El encuadre no funcionaba", "count": 1},
             {"id": "hook", "label": "El gancho llegaba tarde", "count": 1}],
        )

    def test_alternative_quotes_only_words_added_to_the_cut(self):
        segments = [{"start": 0, "end": 30, "text": "La primera idea."},
                    {"start": 30.4, "end": 34, "text": "Ejemplo real."}]
        words = [{"s": 29, "e": 30, "w": "idea."}, {"s": 30.4, "e": 31, "w": "Ejemplo"},
                 {"s": 32, "e": 34, "w": "real."}]
        _, alternate = review_variants({"start": 0, "end": 30.35}, segments, words)
        self.assertEqual(alternate["id"], "extend_end")
        self.assertEqual(alternate["evidence"], "Ejemplo real.")

    def test_preferences_require_multiple_sources(self):
        choice = {"approved": True, "edit": {"variant_id": "extend_end", "start_delta": 0,
                                            "end_delta": 5, "framing": "auto"}}
        reviewed = ({}, {"feedback": [choice, choice]})
        self.assertEqual(observed_preferences([reviewed] * 2), [])
        self.assertEqual(observed_preferences([reviewed] * 3)[0]["sources"], 3)

    def test_goal_changes_prompt_and_cache(self):
        source = {"segments": [{"start": 0, "end": 35, "text": "Una idea."}]}
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            analyze.DIRS, {"Transcripts": Path(temp)}
        ), patch.object(analyze, "chat", return_value='{"clips": []}') as chat:
            analyze.select(source, 1, diagnostics=True, goal="teach")
            analyze.select(source, 1, diagnostics=True, goal="story")
            self.assertEqual(chat.call_count, 2)
            self.assertIn(analyze.GOALS["story"], chat.call_args.args[0])

    def test_overlap_optimizer_preserves_two_strong_candidates(self):
        clips = [{"start": start, "end": end, "score": score} for start, end, score
                 in [(15, 75, 95), (0, 40, 80), (42, 82, 82)]]
        self.assertEqual([item["score"] for item in analyze.choose_candidates(clips, 2)], [82, 80])

    def test_short_analysis_reuses_candidate_pool_when_clip_count_changes(self):
        transcript = {"segments": [{"start": 0, "end": 35, "text": "Una idea completa."}]}
        candidate = {"start": 0, "end": 35, "title": "Idea", "self_contained": 1,
                     **dict.fromkeys(analyze.W, 8)}
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            analyze.DIRS, {"Transcripts": Path(temp)}
        ), patch.object(analyze, "chat", return_value=json.dumps({"clips": [candidate]})) as chat:
            one, failures = analyze.select(transcript, 1, diagnostics=True)
            two, _ = analyze.select(transcript, 2, diagnostics=True)
            self.assertEqual(one, two)
            self.assertEqual(failures, 0)
            chat.assert_called_once()

    def test_analysis_failure_is_not_reported_as_zero_candidates(self):
        transcript = {"segments": [{"start": 0, "end": 35, "text": "Una idea completa."}]}
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            analyze.DIRS, {"Transcripts": Path(temp)}
        ), patch.object(analyze, "chat", side_effect=TimeoutError):
            with self.assertRaisesRegex(RuntimeError, "ninguna ventana"):
                analyze.select(transcript, 1, diagnostics=True)

    def test_speaker_correlation_requires_dynamic_signals(self):
        signal = [(index / 30, index * 2) for index in range(16)]
        self.assertGreater(correlation(signal), 0.95)
        self.assertEqual(correlation([(0.1, index) for index in range(16)]), 0)
        self.assertEqual(correlation(signal[:5]), 0)

    def test_partial_ack_uses_confirmed_range(self):
        class Response:
            headers = {"Range": "bytes=0-42"}
        self.assertEqual(publishing.confirmed_youtube_offset(Response(), 100), 43)
