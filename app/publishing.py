import base64
import ctypes
import hashlib
import json
import math
import re
import os
import secrets
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import requests


GRAPH_API_VERSION = "v27.0"
PUBLIC_BASE_URL_ENV = "VIRALCLIP_PUBLIC_BASE_URL"
META_WEBHOOK_TOKEN_ENV = "VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN"
TIKTOK_UPLOAD_HOSTS = frozenset({
    "open-upload.tiktokapis.com",
    "open-upload.tiktokapis.us",
    "upload.us.tiktokapis.com",
})
CALLBACK_BASE_URL = "http://127.0.0.1:8000"
PROVIDERS = ("youtube", "instagram", "tiktok")
UPLOAD_CHUNK_BYTES = 10 * 1024 * 1024
REQUEST_TIMEOUT = (15, 120)


class PublishingError(RuntimeError):
    pass


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_transform(value, protect):
    if os.name != "nt":
        raise PublishingError("La protección de credenciales requiere Windows DPAPI.")
    source = ctypes.create_string_buffer(value)
    source_blob = DataBlob(
        len(value),
        ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)),
    )
    target_blob = DataBlob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [
        ctypes.POINTER(DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DataBlob),
    ]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not function(
        ctypes.byref(source_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(target_blob),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target_blob.pbData, target_blob.cbData)
    finally:
        kernel32.LocalFree(target_blob.pbData)


def protect_json(value):
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _dpapi_transform(serialized, protect=True)


def unprotect_json(value):
    try:
        decrypted = _dpapi_transform(bytes(value), protect=False)
        result = json.loads(decrypted.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        raise PublishingError("No se pudieron descifrar las credenciales locales.") from exc
    if not isinstance(result, dict):
        raise PublishingError("El almacén local de credenciales no tiene un formato válido.")
    return result


def make_oauth_state(provider=None):
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = digest.hex() if provider == "tiktok" else (
        base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    )
    return secrets.token_urlsafe(32), verifier, challenge


def callback_url(provider):
    base_url = CALLBACK_BASE_URL
    if provider == "instagram":
        base_url = instagram_public_base_url() or CALLBACK_BASE_URL
    return f"{base_url}/api/publishing/oauth/{provider}/callback"


def instagram_public_base_url():
    base_url = os.environ.get(PUBLIC_BASE_URL_ENV, "").strip().rstrip("/")
    if not base_url:
        return None
    parsed = urlsplit(base_url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise PublishingError(
            f"{PUBLIC_BASE_URL_ENV} debe ser el origen HTTPS público del túnel, sin ruta."
        )
    return base_url


def authorization_url(provider, credentials, state, challenge):
    redirect_uri = callback_url(provider)
    if provider == "youtube":
        params = {
            "client_id": credentials["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/youtube.upload",
            "access_type": "offline",
            "prompt": "select_account consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    if provider == "tiktok":
        params = {
            "client_key": credentials["client_key"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "user.info.basic,video.publish",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode(params)
    if provider == "instagram":
        version = credentials.get("graph_api_version", GRAPH_API_VERSION)
        config_id = credentials.get("login_config_id")
        if not config_id:
            raise PublishingError(
                "Configura el ID de Facebook Login for Business de Meta antes de autorizar Instagram."
            )
        if not instagram_public_base_url():
            raise PublishingError(
                f"Configura {PUBLIC_BASE_URL_ENV} con la URL HTTPS del túnel antes de autorizar Instagram."
            )
        params = {
            "client_id": credentials["app_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "config_id": config_id,
            "state": state,
            "display": "popup",
            "prompt": "login",
        }
        return (
            f"https://www.facebook.com/{version}/dialog/oauth?"
            + urlencode(params)
        )
    raise PublishingError("Plataforma no admitida.")


def _response_json(response):
    try:
        payload = response.json()
    except ValueError:
        payload = None
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        status = exc.response.status_code if exc.response is not None else "sin respuesta"
        detail = ""
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                parts = [
                    str(value)
                    for value in (error.get("code"), error.get("message"))
                    if value
                ]
                log_id = error.get("log_id") or error.get("logid")
                if log_id:
                    parts.append(f"referencia {log_id}")
                detail = " · ".join(parts)
            elif error:
                detail = str(error)
            detail = detail or payload.get("error_description", "")
        message = f"La plataforma rechazó la solicitud ({status})"
        if detail:
            message += f": {detail}"
        raise PublishingError(message + ".") from exc
    if payload is None:
        raise PublishingError("La plataforma devolvió una respuesta inválida.")
    if not isinstance(payload, dict):
        raise PublishingError("La plataforma devolvió una respuesta inesperada.")
    error = payload.get("error")
    if error and not (
        isinstance(error, dict)
        and error.get("code") == "ok"
        and not error.get("message")
    ):
        message = error.get("message", "Error de la plataforma") if isinstance(error, dict) else str(error)
        raise PublishingError(message)
    return payload


def _post_token(url, data, auth=None):
    response = requests.post(url, data=data, auth=auth, timeout=REQUEST_TIMEOUT)
    return _response_json(response)


def exchange_accounts(provider, credentials, code, verifier):
    redirect_uri = callback_url(provider)
    if provider == "youtube":
        tokens = _post_token(
            "https://oauth2.googleapis.com/token",
            {
                "client_id": credentials["client_id"],
                "client_secret": credentials["client_secret"],
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
        )
        tokens["account_id"] = "youtube-authorized-account"
        tokens["username"] = "Cuenta de YouTube autorizada"
        tokens["privacy_options"] = ["private", "unlisted", "public"]
        tokens["expires_at"] = int(time.time()) + int(tokens.get("expires_in", 3600))
        return [tokens]

    if provider == "tiktok":
        tokens = _post_token(
            "https://open.tiktokapis.com/v2/oauth/token/",
            {
                "client_key": credentials["client_key"],
                "client_secret": credentials["client_secret"],
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
        )
        data = tokens
        if not data.get("access_token") or not data.get("open_id"):
            raise PublishingError("TikTok no devolvió una cuenta autorizada.")
        headers = {"Authorization": f"Bearer {data['access_token']}"}
        creator_response = requests.post(
            "https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
            headers=headers,
            json={},
            timeout=REQUEST_TIMEOUT,
        )
        creator = _response_json(creator_response).get("data", {})
        data["account_id"] = data["open_id"]
        data["username"] = creator.get("creator_nickname") or creator.get("creator_username") or "TikTok"
        data["privacy_options"] = creator.get("privacy_level_options", [])
        data["max_video_post_duration_sec"] = creator.get("max_video_post_duration_sec")
        data["expires_at"] = int(time.time()) + int(data.get("expires_in", 86400))
        return [data]

    if provider == "instagram":
        version = credentials.get("graph_api_version", GRAPH_API_VERSION)
        token_url = f"https://graph.facebook.com/{version}/oauth/access_token"
        short_lived = _post_token(
            token_url,
            {
                "client_id": credentials["app_id"],
                "client_secret": credentials["app_secret"],
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        if not short_lived.get("access_token"):
            raise PublishingError("Meta no devolvió un token de usuario.")
        long_lived = _response_json(requests.get(
            token_url,
            params={
                "grant_type": "fb_exchange_token",
                "client_id": credentials["app_id"],
                "client_secret": credentials["app_secret"],
                "fb_exchange_token": short_lived["access_token"],
            },
            timeout=REQUEST_TIMEOUT,
        ))
        user_token = long_lived.get("access_token") or short_lived["access_token"]
        pages_response = requests.get(
            f"https://graph.facebook.com/{version}/me/accounts",
            params={
                "fields": "id,name,access_token,instagram_business_account{id,username}",
                "access_token": user_token,
            },
            timeout=REQUEST_TIMEOUT,
        )
        pages = _response_json(pages_response).get("data", [])
        accounts = [
            (page, page["instagram_business_account"])
            for page in pages
            if isinstance(page, dict)
            and isinstance(page.get("instagram_business_account"), dict)
        ]
        if not accounts:
            raise PublishingError(
                "No se encontró una cuenta profesional de Instagram vinculada a una Página de Facebook autorizada."
            )
        connected_accounts = []
        for page, account in accounts:
            page_token = page.get("access_token")
            account_id = account.get("id")
            if not page_token or not account_id:
                raise PublishingError(
                    "Meta no devolvió el token de una Página o el identificador de Instagram."
                )
            connected_accounts.append({
                "access_token": page_token,
                "account_id": account_id,
                "username": account.get("username") or page.get("name") or "Instagram",
                "privacy_options": ["PUBLIC"],
                "expires_at": 0,
            })
        return connected_accounts
    raise PublishingError("Plataforma no admitida.")


def exchange_code(provider, credentials, code, verifier):
    return exchange_accounts(provider, credentials, code, verifier)[0]


def refresh_tokens(provider, credentials, token):
    if provider != "instagram" and token.get("expires_at", 0) <= int(time.time()) + 90:
        if provider == "youtube" and token.get("refresh_token"):
            refreshed = _post_token(
                "https://oauth2.googleapis.com/token",
                {
                    "client_id": credentials["client_id"],
                    "client_secret": credentials["client_secret"],
                    "refresh_token": token["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
            token = {
                **token,
                **{key: refreshed[key] for key in ("access_token", "expires_in") if key in refreshed},
                "expires_at": int(time.time()) + int(refreshed.get("expires_in", 3600)),
            }
        elif provider == "tiktok" and token.get("refresh_token"):
            refreshed = _post_token(
                "https://open.tiktokapis.com/v2/oauth/token/",
                {
                    "client_key": credentials["client_key"],
                    "client_secret": credentials["client_secret"],
                    "refresh_token": token["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
            token = {
                **token,
                **{key: refreshed[key] for key in (
                    "access_token", "refresh_token", "expires_in", "refresh_expires_in"
                ) if key in refreshed},
                "expires_at": int(time.time()) + int(refreshed.get("expires_in", 86400)),
            }
        else:
            raise PublishingError("La autorización expiró; vuelve a conectar la cuenta.")
    return token


def _post_tiktok_video(
    token,
    path,
    title,
    privacy,
    brand_content_toggle=False,
    brand_organic_toggle=False,
    checkpoint=None,
):
    size = path.stat().st_size
    if size <= 0:
        raise PublishingError("El archivo de vídeo está vacío.")
    chunk_size, chunks = tiktok_chunk_plan(size)
    if chunks > 1000 or chunk_size > 64_000_000:
        raise PublishingError("El archivo excede los límites de carga por partes de TikTok.")
    response = requests.post(
        "https://open.tiktokapis.com/v2/post/publish/video/init/",
        headers={
            "Authorization": f"Bearer {token['access_token']}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json={
            "post_info": {
                "title": title,
                "privacy_level": privacy,
                "brand_content_toggle": brand_content_toggle,
                "brand_organic_toggle": brand_organic_toggle,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": chunk_size,
                "total_chunk_count": chunks,
            },
        },
        timeout=REQUEST_TIMEOUT,
    )
    data = _response_json(response).get("data", {})
    upload_url = data.get("upload_url")
    publish_id = data.get("publish_id")
    if not upload_url or not publish_id:
        raise PublishingError("TikTok no inició la carga del vídeo.")
    upload_target = urlsplit(upload_url)
    if upload_target.scheme != "https":
        raise PublishingError("TikTok devolvió una URL de carga que no usa HTTPS.")
    upload_host = (upload_target.hostname or "").rstrip(".")
    if upload_host not in TIKTOK_UPLOAD_HOSTS:
        raise PublishingError(
            f"TikTok devolvió un host de carga no autorizado ({upload_host or 'ausente'})."
        )
    if checkpoint:
        checkpoint({"id": publish_id})
    with path.open("rb") as video:
        for index in range(chunks):
            start = index * chunk_size
            chunk_length = size - start if index == chunks - 1 else chunk_size
            payload = video.read(chunk_length)
            end = start + len(payload) - 1
            upload_response = requests.put(
                upload_url,
                data=payload,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(payload)),
                    "Content-Range": f"bytes {start}-{end}/{size}",
                },
                timeout=(15, 300),
                allow_redirects=False,
            )
            if upload_response.status_code not in (201, 206):
                raise PublishingError(
                    f"TikTok no aceptó el bloque de vídeo (HTTP {upload_response.status_code})."
                )
            try:
                upload_response.raise_for_status()
            except requests.RequestException as exc:
                raise PublishingError(
                    "Falló la carga a TikTok. Verifica la cuenta antes de volver a publicar."
                ) from exc
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        status = tiktok_status(token, publish_id)
        if status == "PUBLISH_COMPLETE":
            return publish_id
        if status == "FAILED":
            raise PublishingError(
                "TikTok no pudo publicar el vídeo. Revisa la cuenta antes de volver a intentarlo."
            )
        time.sleep(3)
    raise PublishingError(
        "TikTok sigue procesando el vídeo. Verifica la cuenta antes de volver a publicarlo."
    )


def tiktok_status(token, publish_id):
    response = requests.post(
        "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
        headers={"Authorization": f"Bearer {token['access_token']}"},
        json={"publish_id": publish_id},
        timeout=REQUEST_TIMEOUT,
    )
    return _response_json(response).get("data", {}).get("status")


def tiktok_chunk_plan(size):
    if size <= 0:
        raise PublishingError("El archivo de vídeo está vacío.")
    chunk_size = min(UPLOAD_CHUNK_BYTES, size)
    remainder = size % chunk_size
    if size > 5_000_000 and remainder and remainder < 5_000_000:
        chunk_count = max(1, math.ceil(size / chunk_size) - 1)
        chunk_size = math.ceil(size / chunk_count)
    return chunk_size, size // chunk_size


def _post_instagram_reel(credentials, token, path, caption, checkpoint=None):
    version = credentials.get("graph_api_version", GRAPH_API_VERSION)
    account_id = token["account_id"]
    create_response = requests.post(
        f"https://graph.facebook.com/{version}/{account_id}/media",
        data={
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": caption,
            "access_token": token["access_token"],
        },
        timeout=REQUEST_TIMEOUT,
    )
    container = _response_json(create_response)
    container_id = container.get("id")
    upload_uri = container.get("uri")
    if not container_id or not upload_uri:
        raise PublishingError("Instagram no creó una sesión válida para el Reel.")
    expected_prefix = f"https://rupload.facebook.com/ig-api-upload/{version}/"
    if not upload_uri.startswith(expected_prefix):
        raise PublishingError("Instagram devolvió una dirección de carga no válida.")
    if checkpoint:
        checkpoint({"id": container_id, "version": version})
    with path.open("rb") as video:
        upload_response = requests.post(
            upload_uri,
            data=video,
            headers={
                "Authorization": f"OAuth {token['access_token']}",
                "offset": "0",
                "file_size": str(path.stat().st_size),
                "Content-Type": "application/octet-stream",
            },
            timeout=(15, 300),
            allow_redirects=False,
        )
    _response_json(upload_response)

    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        status = instagram_status(token, container_id, version)
        if status == "FINISHED":
            break
        if status in {"ERROR", "EXPIRED"}:
            raise PublishingError(f"Instagram no pudo procesar el Reel: {status}.")
        time.sleep(3)
    else:
        raise PublishingError("Instagram sigue procesando el Reel; revisa el estado antes de reintentar.")

    publish_response = requests.post(
        f"https://graph.facebook.com/{version}/{account_id}/media_publish",
        data={
            "creation_id": container_id,
            "access_token": token["access_token"],
        },
        timeout=(15, 300),
    )
    return _response_json(publish_response).get("id") or container_id


def instagram_status(token, container_id, version):
    response = requests.get(
        f"https://graph.facebook.com/{version}/{container_id}",
        params={"fields": "status_code", "access_token": token["access_token"]},
        timeout=REQUEST_TIMEOUT,
    )
    return _response_json(response).get("status_code")


def valid_youtube_session(url):
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc == "www.googleapis.com"
            and parts.path.startswith("/upload/youtube/"))


def confirmed_youtube_offset(response, size):
    reported = response.headers.get("Range")
    if not reported:
        return 0
    match = re.fullmatch(r"bytes=0-(\d+)", reported)
    if not match or int(match[1]) >= size:
        raise PublishingError("YouTube devolvió un rango de carga inválido.")
    return int(match[1]) + 1


def youtube_session_status(url, size):
    if not valid_youtube_session(url):
        raise PublishingError("Sesión de YouTube inválida.")
    return requests.put(
        url, data=b"",
        headers={"Content-Length": "0", "Content-Range": f"bytes */{size}"},
        timeout=REQUEST_TIMEOUT, allow_redirects=False,
    )


def start_youtube_upload(token, path, title, caption, privacy):
    metadata = {
        "snippet": {"title": title, "description": caption, "categoryId": "22"},
        "status": {"privacyStatus": privacy},
    }
    response = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {token['access_token']}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(path.stat().st_size),
        },
        json=metadata,
        timeout=REQUEST_TIMEOUT,
    )
    try:
        response.raise_for_status()
    except requests.RequestException as exc:
        raise PublishingError(f"YouTube no pudo iniciar la carga: {exc}") from exc
    upload_url = response.headers.get("Location")
    if not valid_youtube_session(upload_url):
        raise PublishingError("YouTube no devolvió una dirección de carga reanudable válida.")
    return upload_url


def _post_youtube_video(token, path, title, caption, privacy, checkpoint=None, session=None):
    size = path.stat().st_size
    offset = 0
    if session:
        upload_url = session["url"]
        response = youtube_session_status(upload_url, size)
        if response.status_code in (200, 201):
            return youtube_video_id(response)
        if response.status_code != 308:
            raise PublishingError("La sesión de YouTube no se puede reanudar.")
        offset = confirmed_youtube_offset(response, size)
    else:
        upload_url = start_youtube_upload(token, path, title, caption, privacy)
        if checkpoint:
            checkpoint({"url": upload_url, "size": size})
    stalls = 0
    with path.open("rb") as video:
        while offset < size:
            video.seek(offset)
            chunk = video.read(min(UPLOAD_CHUNK_BYTES, size - offset))
            if not chunk:
                raise PublishingError("No se pudo leer el siguiente bloque del vídeo.")
            end = offset + len(chunk) - 1
            upload_response = requests.put(
                upload_url,
                data=chunk,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{size}",
                },
                timeout=(15, 300), allow_redirects=False,
            )
            if upload_response.status_code == 308:
                next_offset = confirmed_youtube_offset(upload_response, size)
                if next_offset > end + 1:
                    raise PublishingError("YouTube confirmó más bytes de los enviados.")
                stalls = stalls + 1 if next_offset <= offset else 0
                if stalls >= 3:
                    raise PublishingError("La sesión de YouTube dejó de avanzar.")
                offset = next_offset
                continue
            if upload_response.status_code not in (200, 201):
                try:
                    upload_response.raise_for_status()
                except requests.RequestException as exc:
                    raise PublishingError(
                        "Falló la carga a YouTube. Verifica el canal antes de volver a publicar."
                    ) from exc
                raise PublishingError(f"YouTube devolvió el estado {upload_response.status_code}.")
            return youtube_video_id(upload_response)
    raise PublishingError("YouTube no confirmó la publicación del vídeo.")


def youtube_video_id(response):
    video_id = _response_json(response).get("id")
    if not video_id:
        raise PublishingError("YouTube no devolvió el identificador del vídeo publicado.")
    return video_id


def upload_video(
    provider,
    credentials,
    token,
    path,
    title,
    caption,
    privacy,
    brand_content_toggle=False,
    brand_organic_toggle=False,
    checkpoint=None,
    session=None,
):
    path = Path(path)
    if not path.is_file() or path.suffix.lower() != ".mp4":
        raise PublishingError("El clip MP4 ya no está disponible en la biblioteca.")
    token = refresh_tokens(provider, credentials, token)
    if provider == "youtube":
        remote_id = _post_youtube_video(token, path, title, caption, privacy, checkpoint, session)
    elif provider == "instagram":
        remote_id = _post_instagram_reel(credentials, token, path, caption, checkpoint)
    elif provider == "tiktok":
        remote_id = _post_tiktok_video(
            token,
            path,
            caption or title,
            privacy,
            brand_content_toggle,
            brand_organic_toggle,
        )
    else:
        raise PublishingError("Plataforma no admitida.")
    return remote_id, token
