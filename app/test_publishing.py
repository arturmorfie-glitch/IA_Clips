import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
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

    def test_instagram_authorization_uses_facebook_login_business_configuration(self):
        with patch.dict(os.environ, {
            "VIRALCLIP_PUBLIC_BASE_URL": "https://tunnel.example",
            "VIRALCLIP_ACCESS_PASSWORD": "safe-test-password",
            "VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN": "safe-webhook-token",
        }):
            url = publishing.authorization_url(
                "instagram",
                {
                    "app_id": "meta-app-id",
                    "login_config_id": "business-config",
                    "graph_api_version": "v27.0",
                },
                "oauth-state",
                "unused-challenge",
            )

        self.assertIn("config_id=business-config", url)
        self.assertIn("response_type=code", url)
        self.assertIn("redirect_uri=https%3A%2F%2Ftunnel.example", url)
        self.assertNotIn("scope=", url)

    def test_instagram_authorization_requires_business_login_configuration_and_tunnel(self):
        with self.assertRaisesRegex(
            publishing.PublishingError,
            "ID de Facebook Login for Business",
        ):
            publishing.authorization_url(
                "instagram",
                {"app_id": "meta-app-id", "graph_api_version": "v27.0"},
                "oauth-state",
                "unused-challenge",
            )

        with patch.dict(os.environ, {"VIRALCLIP_PUBLIC_BASE_URL": ""}):
            with self.assertRaisesRegex(
                publishing.PublishingError,
                "VIRALCLIP_PUBLIC_BASE_URL",
            ):
                publishing.authorization_url(
                    "instagram",
                    {
                        "app_id": "meta-app-id",
                        "login_config_id": "business-config",
                        "graph_api_version": "v27.0",
                    },
                    "oauth-state",
                    "unused-challenge",
                )

    def test_instagram_facebook_login_exchange_uses_linked_page_token(self):
        short_lived_response = response({"access_token": "short-user-token"})
        long_lived_response = response({"access_token": "long-user-token"})
        pages_response = response({
            "data": [{
                "id": "page-123",
                "name": "Creator Page",
                "access_token": "page-access-token",
                "instagram_business_account": {
                    "id": "instagram-123",
                    "username": "creator-account",
                },
            }]
        })
        with patch.dict(os.environ, {"VIRALCLIP_PUBLIC_BASE_URL": "https://tunnel.example"}), patch.object(
            publishing,
            "_post_token",
            return_value=short_lived_response.json.return_value,
        ) as post_token, patch.object(
            publishing.requests,
            "get",
            side_effect=[long_lived_response, pages_response],
        ) as get:
            account = publishing.exchange_code(
                "instagram",
                {
                    "app_id": "meta-app-id",
                    "app_secret": "meta-app-secret",
                    "graph_api_version": "v27.0",
                },
                "authorization-code",
                "unused-verifier",
            )

        self.assertEqual(account["access_token"], "page-access-token")
        self.assertEqual(account["account_id"], "instagram-123")
        self.assertEqual(account["username"], "creator-account")
        self.assertEqual(account["privacy_options"], ["PUBLIC"])
        self.assertEqual(account["expires_at"], 0)
        self.assertEqual(
            post_token.call_args.args[1]["redirect_uri"],
            "https://tunnel.example/api/publishing/oauth/instagram/callback",
        )
        self.assertEqual(
            get.call_args_list[0].kwargs["params"]["grant_type"],
            "fb_exchange_token",
        )
        self.assertEqual(
            get.call_args_list[1].kwargs["params"]["fields"],
            "id,name,access_token,instagram_business_account{id,username}",
        )

    def test_instagram_exchange_returns_all_linked_professional_accounts(self):
        pages_response = response({
            "data": [
                {
                    "id": "page-one",
                    "name": "Page One",
                    "access_token": "page-token-one",
                    "instagram_business_account": {"id": "instagram-one", "username": "creator-one"},
                },
                {
                    "id": "page-two",
                    "name": "Page Two",
                    "access_token": "page-token-two",
                    "instagram_business_account": {"id": "instagram-two", "username": "creator-two"},
                },
            ]
        })
        with patch.dict(os.environ, {"VIRALCLIP_PUBLIC_BASE_URL": "https://tunnel.example"}), patch.object(
            publishing,
            "_post_token",
            return_value={"access_token": "short-user-token"},
        ), patch.object(
            publishing.requests,
            "get",
            side_effect=[response({"access_token": "long-user-token"}), pages_response],
        ):
            accounts = publishing.exchange_accounts(
                "instagram",
                {"app_id": "meta-app-id", "app_secret": "meta-app-secret"},
                "authorization-code",
                "unused-verifier",
            )

        self.assertEqual(
            [(account["account_id"], account["username"]) for account in accounts],
            [("instagram-one", "creator-one"), ("instagram-two", "creator-two")],
        )

    def test_instagram_facebook_login_exchange_rejects_pages_without_linked_account(self):
        with patch.object(
            publishing,
            "_post_token",
            return_value={"access_token": "short-user-token"},
        ), patch.object(
            publishing.requests,
            "get",
            side_effect=[
                response({"access_token": "long-user-token"}),
                response({"data": [{"id": "page-123"}]}),
            ],
        ):
            with self.assertRaisesRegex(
                publishing.PublishingError,
                "vinculada a una Página",
            ):
                publishing.exchange_code(
                    "instagram",
                    {"app_id": "meta-app-id", "app_secret": "meta-app-secret"},
                    "authorization-code",
                    "unused-verifier",
                )

    def test_instagram_callback_uses_public_https_base_url(self):
        with patch.dict(os.environ, {"VIRALCLIP_PUBLIC_BASE_URL": "https://tunnel.example/"}):
            self.assertEqual(
                publishing.callback_url("instagram"),
                "https://tunnel.example/api/publishing/oauth/instagram/callback",
            )

    def test_platform_http_errors_include_safe_api_error_details(self):
        failed_response = response({
            "error": {
                "code": "invalid_param",
                "message": "privacy_level is not among the creator options",
                "log_id": "safe-reference",
            }
        }, status=400)

        with self.assertRaisesRegex(
            publishing.PublishingError,
            "400.*invalid_param.*privacy_level.*safe-reference",
        ):
            publishing._response_json(failed_response)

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

    def test_tiktok_connection_reads_root_level_oauth_token_fields(self):
        token_response = response({
            "access_token": "tiktok-access-token",
            "refresh_token": "tiktok-refresh-token",
            "expires_in": 7200,
            "refresh_expires_in": 86400,
            "open_id": "tiktok-open-id",
            "scope": "user.info.basic,video.publish",
            "token_type": "Bearer",
        })
        creator_response = response({
            "data": {
                "creator_nickname": "Test creator",
                "privacy_level_options": ["SELF_ONLY"],
                "max_video_post_duration_sec": 60,
            }
        })

        with patch.object(
            publishing.requests,
            "post",
            side_effect=[token_response, creator_response],
        ) as post:
            account = publishing.exchange_code(
                "tiktok",
                {"client_key": "client-key", "client_secret": "client-secret"},
                "authorization-code",
                "code-verifier",
            )

        self.assertEqual(account["account_id"], "tiktok-open-id")
        self.assertEqual(account["username"], "Test creator")
        self.assertEqual(account["privacy_options"], ["SELF_ONLY"])
        self.assertEqual(
            post.call_args_list[0].kwargs["data"]["grant_type"],
            "authorization_code",
        )
        self.assertEqual(
            post.call_args_list[1].kwargs["headers"]["Authorization"],
            "Bearer tiktok-access-token",
        )

    def test_tiktok_token_refresh_reads_root_level_oauth_fields(self):
        token_response = response({
            "access_token": "refreshed-access-token",
            "refresh_token": "rotated-refresh-token",
            "expires_in": 7200,
            "refresh_expires_in": 86400,
        })
        with patch.object(publishing.requests, "post", return_value=token_response):
            token = publishing.refresh_tokens(
                "tiktok",
                {"client_key": "client-key", "client_secret": "client-secret"},
                {
                    "access_token": "expired-access-token",
                    "refresh_token": "old-refresh-token",
                    "expires_at": 0,
                },
            )

        self.assertEqual(token["access_token"], "refreshed-access-token")
        self.assertEqual(token["refresh_token"], "rotated-refresh-token")

    def test_tiktok_chunk_plan_obeys_minimum_chunk_and_final_chunk_rules(self):
        self.assertEqual(publishing.tiktok_chunk_plan(4_000_000), (4_000_000, 1))
        self.assertEqual(publishing.tiktok_chunk_plan(11_000_000), (11_000_000, 1))
        chunk_size, count = publishing.tiktok_chunk_plan(21_000_000)
        self.assertEqual(count, 2)
        self.assertGreaterEqual(21_000_000 - chunk_size, 5_000_000)
        self.assertGreaterEqual(chunk_size, 5_000_000)
        size = 30_000_000
        chunk_size, count = publishing.tiktok_chunk_plan(size)
        self.assertEqual(count, size // chunk_size)
        self.assertEqual(count, 2)
        self.assertGreaterEqual(size - chunk_size * (count - 1), chunk_size)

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
        for host in (
            "open-upload.tiktokapis.com",
            "open-upload.tiktokapis.us",
            "upload.us.tiktokapis.com",
        ):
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
                self.assertFalse(post.call_args_list[0].kwargs["json"]["post_info"]["brand_content_toggle"])
                self.assertFalse(post.call_args_list[0].kwargs["json"]["post_info"]["brand_organic_toggle"])
                self.assertEqual(put.call_args.kwargs["headers"]["Content-Range"], "bytes 0-13/14")
                self.assertFalse(put.call_args.kwargs["allow_redirects"])

    def test_tiktok_upload_sends_selected_commercial_content_disclosures(self):
        init = response({
            "data": {
                "upload_url": "https://open-upload.tiktokapis.com/video/?upload_id=1&upload_token=secret",
                "publish_id": "publish-id",
            },
            "error": {"code": "ok", "message": ""},
        })
        complete = response({
            "data": {"status": "PUBLISH_COMPLETE"},
            "error": {"code": "ok", "message": ""},
        })
        with patch.object(publishing.requests, "post", side_effect=[init, complete]) as post, \
                patch.object(publishing.requests, "put", return_value=response(status=201)):
            publishing.upload_video(
                "tiktok",
                {},
                self.token,
                self.video,
                "Título",
                "Caption aprobado",
                "PUBLIC_TO_EVERYONE",
                brand_content_toggle=True,
                brand_organic_toggle=True,
            )

        post_info = post.call_args_list[0].kwargs["json"]["post_info"]
        self.assertTrue(post_info["brand_content_toggle"])
        self.assertTrue(post_info["brand_organic_toggle"])

    def test_tiktok_upload_merges_remainder_into_final_chunk(self):
        size = 30_000_000
        with self.video.open("wb") as video:
            video.truncate(size)
        init = response({
            "data": {
                "upload_url": "https://open-upload.tiktokapis.com/video/?upload_id=1&upload_token=secret",
                "publish_id": "publish-id",
            },
            "error": {"code": "ok", "message": ""},
        })
        complete = response({
            "data": {"status": "PUBLISH_COMPLETE"},
            "error": {"code": "ok", "message": ""},
        })
        with patch.object(publishing.requests, "post", side_effect=[init, complete]) as post, \
                patch.object(
                    publishing.requests,
                    "put",
                    side_effect=[response(status=206), response(status=201)],
                ) as put:
            publishing.upload_video(
                "tiktok",
                {},
                self.token,
                self.video,
                "Título",
                "Caption aprobado",
                "SELF_ONLY",
            )

        source = post.call_args_list[0].kwargs["json"]["source_info"]
        self.assertEqual(source["total_chunk_count"], 2)
        first_length = len(put.call_args_list[0].kwargs["data"])
        final_length = len(put.call_args_list[1].kwargs["data"])
        self.assertEqual(first_length, source["chunk_size"])
        self.assertEqual(final_length, size - first_length)
        self.assertGreater(final_length, source["chunk_size"])

    def test_tiktok_upload_rejects_untrusted_upload_hosts(self):
        init = response({
            "data": {
                "upload_url": (
                    "https://open-upload.tiktokapis.com.attacker.example/video/"
                    "?upload_token=must-not-be-shown"
                ),
                "publish_id": "publish-id",
            },
            "error": {"code": "ok", "message": ""},
        })
        with patch.object(publishing.requests, "post", return_value=init), \
                patch.object(publishing.requests, "put") as put:
            with self.assertRaisesRegex(
                publishing.PublishingError,
                "open-upload.tiktokapis.com.attacker.example",
            ) as raised:
                publishing.upload_video(
                    "tiktok", {}, self.token, self.video, "Título", "Caption", "SELF_ONLY"
                )

        self.assertNotIn("must-not-be-shown", str(raised.exception))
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
                   (connection_id, platform, account_id, username, label, privacy_options,
                    credentials, connected_at)
                   VALUES ('youtube-primary', 'youtube', 'channel-id', 'Canal de prueba',
                           'Canal de prueba', '["private","public"]', ?, ?)""",
                (b"encrypted-token", api.now()),
            )
            conn.execute(
                "INSERT INTO publishing_profiles(id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("profile-a", "General", api.now(), api.now()),
            )
            conn.execute(
                """INSERT INTO publishing_profile_accounts(profile_id, platform, connection_id)
                   VALUES ('profile-a', 'youtube', 'youtube-primary')"""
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
            "profile_id": "profile-a",
        }
        data.update(changes)
        if "connections" not in changes:
            with api.db() as conn:
                data["connections"] = {
                    platform: row["connection_id"]
                    for platform in data["platforms"]
                    if (row := conn.execute(
                        """SELECT connection_id FROM publishing_profile_accounts
                           WHERE profile_id=? AND platform=?""",
                        (data["profile_id"], platform),
                    ).fetchone()) is not None
                }
        return api.PublishRequest(**data)

    def add_account(self, platform, connection_id, account_id, username, privacy_options, assign=True):
        with api.db() as conn:
            conn.execute(
                """INSERT INTO publishing_accounts
                   (connection_id, platform, account_id, username, label, privacy_options,
                    credentials, connected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    connection_id,
                    platform,
                    account_id,
                    username,
                    username,
                    json.dumps(privacy_options),
                    b"encrypted-token",
                    api.now(),
                ),
            )
            if assign:
                conn.execute(
                    """INSERT OR REPLACE INTO publishing_profile_accounts
                       (profile_id, platform, connection_id) VALUES ('profile-a', ?, ?)""",
                    (platform, connection_id),
                )

    def test_niche_profile_publishes_to_its_exact_account_and_snapshots_identity(self):
        self.add_account(
            "youtube",
            "youtube-secondary",
            "channel-two",
            "Canal secundario",
            ["private", "public"],
            assign=False,
        )
        profile = api.create_publishing_profile(api.NicheProfileRequest(
            name="Gaming",
            destinations={"youtube": "youtube-secondary"},
        ))
        general_request = self.request()
        niche_request = self.request(profile_id=profile["id"])
        with patch("api.threading.Thread"), patch.object(api, "publishing_queue", []), \
                patch.object(api, "publishing_worker_running", False):
            general = api.publish_approved_clip(general_request)
            niche = api.publish_approved_clip(niche_request)

        with api.db() as conn:
            rows = conn.execute(
                """SELECT request_id, profile_id, profile_name, connection_id, destination_label
                   FROM publishing_jobs ORDER BY created_at"""
            ).fetchall()
        self.assertEqual(len(general["jobs"]) + len(niche["jobs"]), 2)
        self.assertEqual(
            {
                row["profile_name"]: (row["connection_id"], row["destination_label"])
                for row in rows
            },
            {
                "General": ("youtube-primary", "Canal de prueba"),
                "Gaming": ("youtube-secondary", "Canal secundario"),
            },
        )

    def test_publication_rejects_an_account_not_assigned_to_the_selected_profile(self):
        self.add_account(
            "youtube",
            "youtube-secondary",
            "channel-two",
            "Canal secundario",
            ["private", "public"],
            assign=False,
        )
        profile = api.create_publishing_profile(api.NicheProfileRequest(
            name="Gaming",
            destinations={"youtube": "youtube-secondary"},
        ))
        with self.assertRaises(HTTPException) as raised:
            api.publish_approved_clip(self.request(
                profile_id=profile["id"],
                connections={"youtube": "youtube-primary"},
            ))

        self.assertEqual(raised.exception.status_code, 409)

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

    def test_commercial_disclosure_requires_tiktok_destination(self):
        with self.assertRaises(HTTPException) as raised:
            api.publish_approved_clip(self.request(brand_organic_toggle=True))

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("solo aplican a TikTok", raised.exception.detail)

    def test_instagram_config_requires_business_login_configuration(self):
        body = api.PublishingConfigRequest(
            app_id="meta-app-id",
            app_secret="meta-app-secret",
            graph_api_version="v27.0",
        )

        with self.assertRaises(HTTPException) as raised:
            api.save_publishing_config("instagram", body)

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("credenciales", raised.exception.detail.lower())

    def test_main_studio_rejects_public_hosts_and_sidecar_only_exposes_meta(self):
        from fastapi.testclient import TestClient

        studio = TestClient(api.app, base_url="https://tunnel.example")
        self.assertEqual(studio.get("/").status_code, 403)
        public = TestClient(api.tunnel_app, base_url="https://tunnel.example")
        for path in ("/", "/api/library", "/api/status", "/docs", "/openapi.json"):
            self.assertEqual(public.get(path).status_code, 404)
        self.assertEqual(public.get("/api/publishing/oauth/instagram/callback").status_code, 422)

    def test_meta_webhook_verification_checks_token_and_returns_challenge(self):
        with patch.dict(os.environ, {"VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN": "expected-token"}):
            result = api.verify_instagram_webhook(
                mode="subscribe",
                verify_token="expected-token",
                challenge="challenge-value",
            )
            self.assertEqual(result.body, b"challenge-value")

            with self.assertRaises(HTTPException) as raised:
                api.verify_instagram_webhook(
                    mode="subscribe",
                    verify_token="wrong-token",
                    challenge="challenge-value",
                )
        self.assertEqual(raised.exception.status_code, 403)

    def test_meta_webhook_signature_is_bound_to_body_and_app_secret(self):
        body = b'{"object":"instagram"}'
        signature = "sha256=" + hmac.new(
            b"meta-app-secret",
            body,
            hashlib.sha256,
        ).hexdigest()

        self.assertTrue(api.valid_meta_webhook_signature(
            signature,
            body,
            "meta-app-secret",
        ))
        self.assertFalse(api.valid_meta_webhook_signature(
            signature,
            b'{"object":"changed"}',
            "meta-app-secret",
        ))

    def test_meta_webhook_post_accepts_only_valid_meta_signature(self):
        body = b'{"object":"instagram"}'
        signature = "sha256=" + hmac.new(
            b"meta-app-secret",
            body,
            hashlib.sha256,
        ).hexdigest()

        def make_request(request_body, header):
            async def receive():
                return {
                    "type": "http.request",
                    "body": request_body,
                    "more_body": False,
                }

            return api.Request(
                {
                    "type": "http",
                    "http_version": "1.1",
                    "method": "POST",
                    "scheme": "https",
                    "path": "/api/publishing/instagram/webhook",
                    "raw_path": b"/api/publishing/instagram/webhook",
                    "query_string": b"",
                    "headers": [(b"x-hub-signature-256", header.encode("ascii"))],
                    "client": ("127.0.0.1", 12345),
                    "server": ("tunnel.example", 443),
                },
                receive=receive,
            )

        with patch.object(
            api,
            "publishing_credentials",
            return_value={"app_secret": "meta-app-secret"},
        ):
            result = asyncio.run(api.receive_instagram_webhook(
                make_request(body, signature)
            ))
            self.assertTrue(result["received"])

            with self.assertRaises(HTTPException) as raised:
                asyncio.run(api.receive_instagram_webhook(
                    make_request(body, "sha256=invalid")
                ))
        self.assertEqual(raised.exception.status_code, 403)

    def test_tiktok_brand_content_cannot_be_submitted_as_private(self):
        self.add_account("tiktok", "tiktok-primary", "open-id", "Cuenta TikTok", ["SELF_ONLY"])

        with self.assertRaises(HTTPException) as raised:
            api.publish_approved_clip(self.request(
                platforms=["tiktok"],
                privacy={"tiktok": "SELF_ONLY"},
                brand_content_toggle=True,
            ))

        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("no permite marcar contenido de marca como privado", raised.exception.detail)

    def test_tiktok_commercial_disclosures_are_persisted_for_the_worker(self):
        self.add_account(
            "tiktok",
            "tiktok-primary",
            "open-id",
            "Cuenta TikTok",
            ["SELF_ONLY", "PUBLIC_TO_EVERYONE"],
        )

        request = self.request(
            platforms=["tiktok"],
            privacy={"tiktok": "PUBLIC_TO_EVERYONE"},
            brand_content_toggle=True,
            brand_organic_toggle=True,
        )
        with patch("api.threading.Thread"), patch.object(api, "publishing_queue", []), \
                patch.object(api, "publishing_worker_running", False):
            result = api.publish_approved_clip(request)

        with api.db() as conn:
            row = conn.execute(
                "SELECT brand_content_toggle, brand_organic_toggle FROM publishing_jobs WHERE id=?",
                (result["jobs"][0],),
            ).fetchone()
        self.assertEqual(tuple(row), (1, 1))

    def test_existing_publishing_jobs_table_gets_disclosure_columns(self):
        legacy_db = Path(self.temp_dir.name) / "legacy.sqlite"
        conn = sqlite3.connect(legacy_db)
        try:
            conn.execute("""CREATE TABLE publishing_jobs (
                id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                project TEXT NOT NULL,
                clip_file TEXT NOT NULL,
                clip_id TEXT NOT NULL,
                title TEXT NOT NULL,
                caption TEXT NOT NULL,
                privacy TEXT NOT NULL,
                status TEXT NOT NULL,
                remote_id TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(request_id, platform)
            )""")
            conn.commit()
        finally:
            conn.close()
        current_db = api.DB
        try:
            api.DB = legacy_db
            api.init_db()
            with api.db() as conn:
                columns = {
                    row["name"] for row in conn.execute(
                        "PRAGMA table_info(publishing_jobs)"
                    ).fetchall()
                }
        finally:
            api.DB = current_db

        self.assertIn("brand_content_toggle", columns)
        self.assertIn("brand_organic_toggle", columns)

    def test_legacy_single_account_table_migrates_without_losing_credentials(self):
        legacy_db = Path(self.temp_dir.name) / "legacy-accounts.sqlite"
        conn = sqlite3.connect(legacy_db)
        try:
            conn.execute("""CREATE TABLE publishing_accounts (
                platform TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                username TEXT NOT NULL,
                privacy_options TEXT NOT NULL,
                credentials BLOB NOT NULL,
                connected_at TEXT NOT NULL,
                expires_at INTEGER NOT NULL DEFAULT 0,
                connection_id TEXT
            )""")
            conn.execute(
                """INSERT INTO publishing_accounts
                   (platform, account_id, username, privacy_options, credentials,
                    connected_at, connection_id)
                   VALUES ('youtube', 'legacy-channel', 'Canal legado', '["private"]',
                           X'6c6567616379', '2025-01-01', 'legacy-connection')"""
            )
            conn.commit()
        finally:
            conn.close()
        current_db = api.DB
        try:
            api.DB = legacy_db
            api.init_db()
            with api.db() as conn:
                account = conn.execute(
                    "SELECT connection_id, username, label, credentials FROM publishing_accounts"
                ).fetchone()
                primary_key = [
                    row["name"] for row in conn.execute(
                        "PRAGMA table_info(publishing_accounts)"
                    ).fetchall() if row["pk"]
                ]
                profile = conn.execute(
                    """SELECT p.name, pa.connection_id FROM publishing_profiles p
                       JOIN publishing_profile_accounts pa ON pa.profile_id=p.id
                       WHERE pa.platform='youtube'"""
                ).fetchone()
        finally:
            api.DB = current_db

        self.assertEqual(primary_key, ["connection_id"])
        self.assertEqual(account["connection_id"], "legacy-connection")
        self.assertEqual(account["label"], "Canal legado")
        self.assertEqual(account["credentials"], b"legacy")
        self.assertEqual((profile["name"], profile["connection_id"]), ("General", "legacy-connection"))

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
