import hashlib
import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

import api
import publishing
from fastapi import HTTPException
from pydantic import ValidationError


def response(payload=None, status=200, headers=None):
    item = Mock()
    item.status_code = status
    item.headers = headers or {}
    item.json.return_value = payload or {}
    if status >= 400:
        item.raise_for_status.side_effect = publishing.requests.HTTPError(
            response=Mock(status_code=status)
        )
    else:
        item.raise_for_status.return_value = None
    return item


class OAuthAndStorageTests(unittest.TestCase):
    def test_oauth_urls_use_state_pkce_and_registered_loopback_callback(self):
        state, verifier, challenge = publishing.make_oauth_state()

        url = publishing.authorization_url(
            "youtube",
            {"client_id": "test-client", "client_secret": "not-in-url"},
            state,
            challenge,
        )

        self.assertIn("state=" + state, url)
        self.assertIn("code_challenge=" + challenge, url)
        self.assertNotIn("not-in-url", url)
        self.assertEqual(
            publishing.callback_url("youtube"),
            "http://127.0.0.1:8000/api/publishing/oauth/youtube/callback",
        )
        self.assertGreaterEqual(len(verifier), 43)

    def test_tiktok_desktop_pkce_uses_hex_sha256(self):
        state, verifier, challenge = publishing.make_oauth_state("tiktok")

        url = publishing.authorization_url(
            "tiktok",
            {"client_key": "test-key"},
            state,
            challenge,
        )

        self.assertEqual(challenge, hashlib.sha256(verifier.encode("ascii")).hexdigest())
        self.assertIn("code_challenge_method=S256", url)

    def test_youtube_connection_uses_upload_scope_without_channel_read(self):
        token_response = response({
            "access_token": "youtube-access-token",
            "refresh_token": "youtube-refresh-token",
            "expires_in": 3600,
        })
        with patch.object(publishing.requests, "post", return_value=token_response) as post, \
                patch.object(publishing.requests, "get") as get:
            account = publishing.exchange_code(
                "youtube",
                {"client_id": "client-id", "client_secret": "client-secret"},
                "authorization-code",
                "code-verifier",
            )

        self.assertEqual(account["username"], "Cuenta de YouTube autorizada")
        self.assertEqual(account["privacy_options"], ["private", "unlisted", "public"])
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "authorization_code")
        get.assert_not_called()

    def test_tiktok_chunk_plan_obeys_minimum_chunk_and_final_chunk_rules(self):
        self.assertEqual(publishing.tiktok_chunk_plan(4_000_000), (4_000_000, 1))
        self.assertEqual(publishing.tiktok_chunk_plan(11_000_000), (11_000_000, 1))
        chunk_size, count = publishing.tiktok_chunk_plan(21_000_000)
        self.assertEqual(count, 2)
        self.assertGreaterEqual(21_000_000 - chunk_size, 5_000_000)
        self.assertGreaterEqual(chunk_size, 5_000_000)

    @unittest.skipUnless(os.name == "nt", "DPAPI solo está disponible en Windows")
    def test_tokens_round_trip_through_windows_dpapi(self):
        value = {"access_token": "local-secret", "account_id": "channel-id"}

        encrypted = publishing.protect_json(value)

        self.assertNotIn(b"local-secret", encrypted)
        self.assertEqual(publishing.unprotect_json(encrypted), value)


class ProviderUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.video = Path(self.temp_dir.name) / "clip.mp4"
        self.video.write_bytes(b"mp4-test-video")
        self.token = {"access_token": "test-token", "expires_at": int(time.time()) + 3600}

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_youtube_upload_uses_selected_privacy_and_resumable_chunks(self):
        start = response(headers={
            "Location": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=session"
        })
        complete = response({"id": "youtube-video-id"})
        with patch.object(publishing.requests, "post", return_value=start) as post, \
                patch.object(publishing.requests, "put", return_value=complete) as put:
            remote_id, _ = publishing.upload_video(
                "youtube",
                {},
                self.token,
                self.video,
                "Título revisado",
                "Descripción revisada",
                "private",
            )

        self.assertEqual(remote_id, "youtube-video-id")
        self.assertEqual(post.call_args.kwargs["json"]["status"]["privacyStatus"], "private")
        self.assertEqual(put.call_args.kwargs["headers"]["Content-Range"], "bytes 0-13/14")
        self.assertEqual(put.call_args.kwargs["data"], b"mp4-test-video")

    def test_tiktok_upload_honors_creator_privacy_and_waits_for_completion(self):
        for host in ("open-upload.tiktokapis.com", "upload.us.tiktokapis.com"):
            with self.subTest(host=host):
                init = response({
                    "data": {
                        "upload_url": f"https://{host}/video/?upload_id=1&upload_token=secret",
                        "publish_id": "publish-id",
                    },
                    "error": {"code": "ok", "message": ""},
                })
                complete = response({
                    "data": {"status": "PUBLISH_COMPLETE"},
                    "error": {"code": "ok", "message": ""},
                })
                with patch.object(publishing.requests, "post", side_effect=[init, complete]) as post, \
                        patch.object(publishing.requests, "put", return_value=response(status=201)) as put:
                    remote_id, _ = publishing.upload_video(
                        "tiktok",
                        {},
                        self.token,
                        self.video,
                        "Título",
                        "Caption aprobado",
                        "SELF_ONLY",
                    )

                self.assertEqual(remote_id, "publish-id")
                self.assertEqual(post.call_args_list[0].kwargs["json"]["post_info"]["title"], "Caption aprobado")
                self.assertEqual(post.call_args_list[0].kwargs["json"]["post_info"]["privacy_level"], "SELF_ONLY")
                self.assertEqual(put.call_args.kwargs["headers"]["Content-Range"], "bytes 0-13/14")
                self.assertFalse(put.call_args.kwargs["allow_redirects"])

    def test_tiktok_upload_rejects_untrusted_upload_hosts(self):
        init = response({
            "data": {
                "upload_url": "https://open-upload.tiktokapis.com.attacker.example/video/",
                "publish_id": "publish-id",
            },
            "error": {"code": "ok", "message": ""},
        })
        with patch.object(publishing.requests, "post", return_value=init), \
                patch.object(publishing.requests, "put") as put:
            with self.assertRaises(publishing.PublishingError):
                publishing.upload_video(
                    "tiktok", {}, self.token, self.video, "Título", "Caption", "SELF_ONLY"
                )

        put.assert_not_called()

    def test_instagram_upload_publishes_only_after_container_is_ready(self):
        created = response({
            "id": "container-id",
            "uri": "https://rupload.facebook.com/ig-api-upload/v27.0/container-id",
        })
        uploaded = response({"success": True})
        ready = response({"status_code": "FINISHED"})
        published = response({"id": "instagram-media-id"})
        with patch.object(
            publishing.requests,
            "post",
            side_effect=[created, uploaded, published],
        ) as post, patch.object(
            publishing.requests,
            "get",
            return_value=ready,
        ), patch.object(publishing.time, "sleep"):
            remote_id, _ = publishing.upload_video(
                "instagram",
                {"graph_api_version": "v27.0"},
                {**self.token, "account_id": "ig-account"},
                self.video,
                "Título",
                "Caption aprobado",
                "PUBLIC",
            )

        self.assertEqual(remote_id, "instagram-media-id")
        self.assertEqual(post.call_args_list[0].kwargs["data"]["media_type"], "REELS")
        self.assertEqual(post.call_args_list[0].kwargs["data"]["upload_type"], "resumable")
        self.assertEqual(post.call_args_list[-1].kwargs["data"]["creation_id"], "container-id")


class ExplicitApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db = api.DB
        self.original_exports = api.DIRS["Exports"]
        self.original_queue = api.publishing_queue
        self.original_worker = api.publishing_worker_running
        self.addCleanup(self.temp_dir.cleanup)
        api.DB = Path(self.temp_dir.name) / "test.sqlite"
        api.DIRS["Exports"] = Path(self.temp_dir.name) / "Exports"
        project_dir = api.DIRS["Exports"] / "project-a"
        clip_path = project_dir / "Clip_01" / "clip.mp4"
        clip_path.parent.mkdir(parents=True)
        clip_path.write_bytes(b"test")
        (project_dir / "report.json").write_text(json.dumps({
            "items": [{
                "file": "Clip_01/clip.mp4",
                "clip_id": "stable-clip-id",
                "title": "Clip de prueba",
                "start": 0,
                "end": 30,
            }],
        }), encoding="utf-8")
        api.publishing_queue = []
        api.publishing_worker_running = False
        api.init_db()
        with api.db() as conn:
            conn.execute(
                """INSERT INTO publishing_accounts
                   (platform, account_id, username, privacy_options, credentials, connected_at)
                   VALUES ('youtube', 'channel-id', 'Canal de prueba', '["private","public"]', ?, ?)""",
                (b"encrypted-token", api.now()),
            )

    def tearDown(self):
        api.DB = self.original_db
        api.DIRS["Exports"] = self.original_exports
        api.publishing_queue = self.original_queue
        api.publishing_worker_running = self.original_worker

    def request(self, request_id=None, **changes):
        data = {
            "request_id": request_id or str(uuid.uuid4()),
            "project": "project-a",
            "clip_file": "Clip_01/clip.mp4",
            "clip_id": "stable-clip-id",
            "platforms": ["youtube"],
            "title": "Clip confirmado",
            "caption": "Descripción",
            "privacy": {"youtube": "private"},
            "confirmed": True,
        }
        data.update(changes)
        return api.PublishRequest(**data)

    def test_publication_requires_explicit_confirmation(self):
        with self.assertRaises(ValidationError):
            self.request(confirmed=False)

    def test_publishing_status_never_returns_stored_oauth_tokens(self):
        with api.db() as conn:
            conn.execute(
                """INSERT INTO publishing_config(platform, credentials, updated_at)
                   VALUES ('youtube', ?, ?)""",
                (b"encrypted-app-secret", api.now()),
            )

        payload = api.get_publishing()
        serialized = json.dumps(payload)

        self.assertNotIn("encrypted-app-secret", serialized)
        self.assertNotIn("encrypted-token", serialized)
        self.assertTrue(next(item for item in payload["providers"] if item["platform"] == "youtube")["connected"])

    def test_publication_refuses_unavailable_privacy_option(self):
        with self.assertRaises(HTTPException) as raised:
            api.publish_approved_clip(self.request(privacy={"youtube": "unlisted"}))

        self.assertEqual(raised.exception.status_code, 400)
        with api.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM publishing_jobs").fetchone()[0], 0)

    def test_approval_is_idempotent_and_blocks_parallel_duplicate_uploads(self):
        request_id = str(uuid.uuid4())
        with patch("api.threading.Thread") as thread, patch.object(api, "publishing_queue", []), \
                patch.object(api, "publishing_worker_running", False):
            first = api.publish_approved_clip(self.request(request_id))
            repeated = api.publish_approved_clip(self.request(request_id))

            self.assertEqual(first["jobs"], repeated["jobs"])
            thread.assert_called_once()
            with self.assertRaises(HTTPException) as raised:
                api.publish_approved_clip(self.request())

        self.assertEqual(raised.exception.status_code, 409)
        with api.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM publishing_jobs").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
