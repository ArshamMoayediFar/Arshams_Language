"""Google authorization and durable uploads for the local vocabulary studio."""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta
from threading import Event, RLock, Thread
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request as WebRequest
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
CHANNELS = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
SCOPE = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
COOKIE = "studio-youtube-oauth"
CHUNK = 8 * 1024 * 1024
logger = logging.getLogger(__name__)
router = APIRouter()


class UploadSettings(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field("{word} | German Vocabulary #Shorts", min_length=1, max_length=100, pattern=r"^[^<>]+$")
    description: str = Field("", max_length=1250, pattern=r"^[^<>]*$")
    privacy: Literal["private", "unlisted", "public"] = "private"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class UploadProblem(Exception):
    def __init__(self, message, delay=0, *, reconnect=False):
        super().__init__(message)
        self.delay = delay
        self.reconnect = reconnect


class OAuthClientError(UploadProblem):
    """Google rejected the configured client credentials."""


def http(url, method="GET", headers=None, data=None):
    request = Request(url, method=method, headers=headers or {}, data=data)
    try:
        try:
            response = build_opener(NoRedirect()).open(request, timeout=30)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read(1024 * 1024)
            try:
                payload = json.loads(raw) if raw else {}
            except ValueError:
                payload = {}
            return response.status, response.headers, payload
    except (TimeoutError, OSError, URLError) as error:
        raise UploadProblem("YouTube is unreachable. The queue will retry automatically.", 120) from error


def private_json(path, value):
    pending = path.with_name(f".{uuid4().hex}.tmp")
    try:
        descriptor = os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def youtube_error(status, payload):
    if status >= 500 or status == 429:
        raise UploadProblem("YouTube is busy. The queue will retry automatically.", 120)
    error = payload.get("error", {})
    reason = next((item.get("reason") for item in error.get("errors", [])), "")
    if reason in {"quotaExceeded", "dailyLimitExceeded"}:
        now = datetime.now(ZoneInfo("America/Los_Angeles"))
        next_day = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        raise UploadProblem("The YouTube API quota is used up. Uploads will resume after its daily reset.",
                            max(60, next_day.timestamp() - time.time()))
    if reason in {"uploadLimitExceeded", "userRateLimitExceeded", "rateLimitExceeded"}:
        delay = 24 * 3600 if reason == "uploadLimitExceeded" else 600
        raise UploadProblem("YouTube is limiting uploads. The queue will retry automatically.", delay)
    if status == 401:
        raise UploadProblem("Reconnect the same YouTube channel to resume uploads.", reconnect=True)
    if status in {404, 410}:
        raise UploadProblem("An upload session expired. Check YouTube Studio for that video before starting another batch.")
    raise UploadProblem(f"YouTube rejected the upload ({reason or status}). Check your channel and API setup.")


class YouTube:
    def __init__(self, exports):
        self.exports = exports
        self.client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
        self.secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
        self.redirect = os.environ.get("YOUTUBE_REDIRECT_URI", "http://localhost:8000/api/youtube/callback")
        self.setup_error = ""
        if not self.client_id or not self.secret:
            self.setup_error = "Add both Google OAuth credentials to youtube.env and restart Docker with --env-file youtube.env."
        elif not re.fullmatch(r"[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com", self.client_id):
            self.setup_error = "Copy the full Web application Client ID from Google Cloud into YOUTUBE_CLIENT_ID."
        elif self.secret == "your-client-secret" or self.secret.startswith(("'", '"')):
            self.setup_error = "Copy the Client secret from the same Google OAuth client into YOUTUBE_CLIENT_SECRET, without quotes."
        self.enabled = not self.setup_error
        self.credentials = exports.directory / "youtube-connection.json"
        self.lock = RLock()
        self.stopping = Event()
        self.worker = Thread(target=self.work, name="youtube-uploads", daemon=True)

    def start(self):
        if self.enabled:
            self.worker.start()

    def stop(self):
        self.stopping.set()
        if self.enabled:
            self.worker.join(timeout=2)

    def connection(self):
        connection = read_json(self.credentials) if self.enabled else None
        if connection and connection.get("client_id") == self.client_id:
            return connection
        return None

    def connection_status(self):
        connection = self.connection()
        return {
            "configured": self.enabled,
            "setup_error": self.setup_error,
            "channel": connection["title"] if connection else None,
            "redirect_uri": self.redirect,
        }

    def auth_url(self, state, verifier):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        fields = {
            "client_id": self.client_id, "redirect_uri": self.redirect, "response_type": "code",
            "scope": SCOPE, "access_type": "offline", "prompt": "consent select_account", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
        }
        return AUTH + "?" + urlencode(fields)

    def tokens(self, **fields):
        form = urlencode(dict(fields, client_id=self.client_id, client_secret=self.secret)).encode()
        status, _, values = http(TOKEN, "POST", {"Content-Type": "application/x-www-form-urlencoded"}, form)
        if status != 200 or not values.get("access_token"):
            if values.get("error") == "invalid_client":
                raise OAuthClientError("Google rejected the OAuth client. Check the Client ID and secret in youtube.env.")
            if status >= 500 or status == 429:
                raise UploadProblem("Google authorization is temporarily unavailable.", 120)
            raise UploadProblem("Reconnect the same YouTube channel to resume uploads.", reconnect=True)
        return values

    def authorize(self, code, verifier):
        token = self.tokens(grant_type="authorization_code", code=code, code_verifier=verifier, redirect_uri=self.redirect)
        status, _, details = http(CHANNELS, headers={"Authorization": "Bearer " + token["access_token"]})
        channels = details.get("items", [])
        if status != 200 or len(channels) != 1 or not token.get("refresh_token"):
            raise UploadProblem("Google did not authorize a single YouTube channel for background uploads.")
        channel = channels[0]
        with self.lock:
            private_json(self.credentials, {
                "channel": channel["id"], "title": channel["snippet"]["title"], "client_id": self.client_id,
                "refresh": token["refresh_token"], "access": token["access_token"],
                "expires": time.time() + int(token.get("expires_in", 3600)),
            })

    def token_for(self, channel_id, rejected_token=None):
        with self.lock:
            connection = self.connection()
            if not connection or connection["channel"] != channel_id:
                raise UploadProblem("Connect the YouTube channel chosen for this batch.", reconnect=True)
            if connection["expires"] < time.time() + 60 or connection["access"] == rejected_token:
                token = self.tokens(grant_type="refresh_token", refresh_token=connection["refresh"])
                connection.update(access=token["access_token"], expires=time.time() + int(token.get("expires_in", 3600)))
                if token.get("refresh_token"):
                    connection["refresh"] = token["refresh_token"]
                private_json(self.credentials, connection)
            return connection["access"]

    def job_path(self, identifier):
        return self.exports.path(identifier) / "youtube.json"

    def enqueue(self, identifier, connection, settings):
        with self.lock:
            path = self.job_path(identifier)
            if not path.exists():
                private_json(path, {
                    "channel": connection["channel"], "title": connection["title"],
                    "items": {}, "message": "", "next_at": 0, "paused": False,
                    "reconnect": False,
                    "settings": settings.model_dump(),
                })

    def update(self, path, **changes):
        with self.lock:
            job = read_json(path)
            job.update(changes)
            private_json(path, job)

    def save_item(self, path, key, item):
        with self.lock:
            job = read_json(path)
            job["items"][key] = item
            private_json(path, job)

    def summary(self, identifier, batch):
        job = read_json(self.job_path(identifier))
        if not job:
            return None
        uploaded = sum("video_id" in item for item in job["items"].values())
        connection = self.connection()
        same_channel = bool(connection and connection["channel"] == job["channel"])
        if batch["status"] == "complete" and uploaded == batch["done"] and uploaded:
            status = "complete"
        elif not same_channel or job["reconnect"]:
            status = "disconnected"
        elif job["paused"]:
            status = "paused"
        elif job["next_at"] > time.time():
            status = "waiting"
        elif batch["status"] == "complete" and batch["download_ready"]:
            status = "uploading"
        else:
            status = "waiting for videos"
        return dict(
            status=status, uploaded=uploaded, channel=job["title"], message=job["message"],
            privacy=job["settings"]["privacy"],
            can_pause=same_channel and status in {"uploading", "waiting", "waiting for videos"},
            can_resume=same_channel and status in {"paused", "disconnected"},
        )

    def request_upload(self, job, url, method, headers, data=None):
        token = self.token_for(job["channel"])
        response = http(url, method, dict(headers, Authorization="Bearer " + token), data)
        if response[0] == 401:
            token = self.token_for(job["channel"], rejected_token=token)
            response = http(url, method, dict(headers, Authorization="Bearer " + token), data)
        return response

    def upload(self, path, job, key, entry, source, size):
        item = job["items"].get(key, {})
        offset = 0
        if not item.get("session"):
            title = entry["word"] if not entry["article"] else f"{entry['article']} {entry['word']}"
            settings = job["settings"]
            title = settings["title"].replace("{word}", re.sub(r"[<>]", "", title)).strip() or "German Vocabulary"
            document = {
                "snippet": {"title": title[:100], "description": settings["description"],
                            "categoryId": "27", "defaultLanguage": "de"},
                "status": {"privacyStatus": settings["privacy"]},
            }
            status, headers, payload = self.request_upload(job, UPLOAD, "POST", {
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4",
            }, json.dumps(document).encode())
            if status not in {200, 201}:
                youtube_error(status, payload)
            session = headers.get("Location", "")
            parsed = urlsplit(session)
            if parsed.scheme != "https" or parsed.netloc not in {"www.googleapis.com", "youtube.googleapis.com"}:
                raise UploadProblem("YouTube returned an unexpected upload session address.")
            item = {"session": session}
            self.save_item(path, key, item)
        else:
            status, headers, payload = self.request_upload(job, item["session"], "PUT", {
                "Content-Length": "0", "Content-Range": f"bytes */{size}",
            }, b"")
            offset = self.upload_response(path, key, status, headers, payload, size)

        while offset < size and not self.stopping.is_set() and not read_json(path)["paused"]:
            source.seek(offset)
            block = source.read(CHUNK)
            if not block:
                raise UploadProblem("The exported MP4 is incomplete.")
            end = offset + len(block) - 1
            status, headers, payload = self.request_upload(job, item["session"], "PUT", {
                "Content-Type": "video/mp4", "Content-Length": str(len(block)),
                "Content-Range": f"bytes {offset}-{end}/{size}",
            }, block)
            new_offset = self.upload_response(path, key, status, headers, payload, size)
            if new_offset <= offset:
                raise UploadProblem("YouTube did not acknowledge the upload. The queue will retry.", 120)
            offset = new_offset

    def upload_response(self, path, key, status, headers, payload, size):
        if status in {200, 201} and payload.get("id"):
            self.save_item(path, key, {"video_id": payload["id"]})
            return size
        if status == 308:
            received = headers.get("Range")
            match = re.fullmatch(r"bytes=0-(\d+)", received or "")
            offset = int(match[1]) + 1 if match else 0
            if (received and not match) or offset >= size:
                raise UploadProblem("YouTube did not confirm the finished video. The queue will check again.", 120)
            return offset
        youtube_error(status, payload)

    def work(self):
        while not self.stopping.is_set():
            did_work = False
            for path in self.exports.directory.glob("*/youtube.json"):
                if self.stopping.is_set():
                    return
                try:
                    did_work = self.step(path) or did_work
                except UploadProblem as error:
                    changes = {
                        "message": str(error), "next_at": time.time() + error.delay, "reconnect": error.reconnect,
                    }
                    if not error.delay:
                        changes["paused"] = True
                    try:
                        self.update(path, **changes)
                    except OSError:
                        logger.error("YouTube queue could not save its status.")
                except Exception:
                    logger.error("YouTube queue could not process a batch.", exc_info=False)
                    try:
                        self.update(path, paused=True, message="The upload queue could not read the exported videos.")
                    except OSError:
                        logger.error("YouTube queue could not save its status.")
            if not did_work:
                self.stopping.wait(3)

    def step(self, path):
        job = read_json(path)
        connection = self.connection()
        if job["paused"] or job["next_at"] > time.time() or not connection or connection["channel"] != job["channel"]:
            return False
        batch = self.exports.read(UUID(path.parent.name))
        if batch["status"] != "complete" or not (path.parent / "export.zip").is_file():
            return False
        with ZipFile(path.parent / "export.zip") as archive:
            for info in archive.infolist():
                if not info.filename.endswith("/vocabulary.mp4"):
                    continue
                key = info.filename.split("-", 1)[0]
                if "video_id" in job["items"].get(key, {}):
                    continue
                with archive.open(info) as media:
                    self.upload(path, job, key, batch["items"][int(key) - 1]["entry"], media, info.file_size)
                self.update(path, message="", next_at=0)
                return True
        return False


def require_connection(service):
    connection = service.connection()
    if not connection:
        raise HTTPException(409, "Connect a YouTube channel first.")
    return connection


def local_post(request):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise HTTPException(415, "This action requires JSON.")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.url.netloc:
        raise HTTPException(403, "Use this button from the studio.")


@router.get("/api/youtube")
def status(request: WebRequest):
    return request.app.state.youtube.connection_status()


@router.post("/api/youtube/connect")
def connect(request: WebRequest):
    local_post(request)
    service = request.app.state.youtube
    if not service.enabled:
        raise HTTPException(409, service.setup_error)
    target = urlsplit(service.redirect)
    if request.url.netloc != target.netloc:
        raise HTTPException(409, f"Open the studio at {target.scheme}://{target.netloc} to connect YouTube.")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    response = JSONResponse({"url": service.auth_url(state, verifier)})
    response.set_cookie(COOKIE, f"{state}.{verifier}", max_age=600, httponly=True, samesite="lax",
                        secure=service.redirect.startswith("https:"), path="/api/youtube/callback")
    return response


@router.get("/api/youtube/callback")
def callback(request: WebRequest, state: str = "", code: str = ""):
    cookie = request.cookies.get(COOKIE, "")
    expected, _, verifier = cookie.partition(".")
    outcome = "error"
    if code and expected and verifier and secrets.compare_digest(expected, state):
        try:
            request.app.state.youtube.authorize(code, verifier)
        except OAuthClientError:
            outcome = "invalid_client"
        except (UploadProblem, OSError, ValueError, KeyError):
            logger.warning("Google could not connect a YouTube channel.")
        else:
            outcome = "connected"
    response = RedirectResponse(f"/?youtube={outcome}", status_code=303)
    response.delete_cookie(COOKIE, path="/api/youtube/callback")
    return response


@router.post("/api/youtube/disconnect")
def disconnect(request: WebRequest):
    local_post(request)
    service = request.app.state.youtube
    with service.lock:
        service.credentials.unlink(missing_ok=True)
    return service.connection_status()


@router.post("/api/batches/{identifier}/youtube/{action}")
def manage_upload(identifier: UUID, action: str, request: WebRequest, settings: UploadSettings):
    local_post(request)
    service = request.app.state.youtube
    path = service.job_path(identifier)
    try:
        batch = service.exports.summary(service.exports.read(identifier))
    except FileNotFoundError as error:
        raise HTTPException(404, "Batch not found.") from error
    with service.lock:
        job = read_json(path)
        if action == "start" and batch["download_ready"]:
            connection = require_connection(service)
            service.enqueue(identifier, connection, settings)
        elif action == "pause" and job:
            service.update(path, paused=True)
        elif action == "resume" and job:
            connection = require_connection(service)
            if job["channel"] != connection["channel"]:
                raise HTTPException(409, "Reconnect the same YouTube channel to resume uploads.")
            service.update(path, paused=False, reconnect=False,
                           message=job["message"] if job["next_at"] > time.time() else "")
        else:
            raise HTTPException(409, "This upload action is unavailable.")
    return service.summary(identifier, batch)
