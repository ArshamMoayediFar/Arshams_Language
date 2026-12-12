"""HTTP entry point for the vocabulary studio."""

import logging
import os
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from threading import BoundedSemaphore
from uuid import UUID
from zipfile import BadZipFile

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from starlette.background import BackgroundTask

from batches import BatchExports, BatchRequest, BatchRetry
from importing import import_entries
from renderer import Entry, VoiceUnavailableError, render
from youtube import YouTube, local_post, require_connection, router as youtube_router

STATIC = Path(__file__).with_name("static")
MAX_REQUEST = 3 * 1024 * 1024
MAX_UPLOAD = 1024 * 1024
RENDER_WORKERS = min(4, max(2, (os.cpu_count() or 2) // 2))
RENDER_SLOTS = BoundedSemaphore(RENDER_WORKERS)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    directory = Path(os.environ.get("STUDIO_DATA_DIR", ".studio-data"))
    batch_exports = BatchExports(directory, RENDER_SLOTS, RENDER_WORKERS)
    batch_exports.start()
    app.state.batch_exports = batch_exports
    app.state.youtube = YouTube(batch_exports)
    app.state.youtube.start()
    try:
        yield
    finally:
        app.state.youtube.stop()
        batch_exports.stop()


app = FastAPI(title="Arsham’s Language Studio", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(youtube_router)


@app.middleware("http")
async def limit_request(request: Request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length")
        if size is None:
            return error_response(411, "Content-Length is required.")
        if not size.isdecimal() or len(size) > 8 or int(size) > MAX_REQUEST:
            return error_response(413, "The request exceeds 3 MB.")
    return await call_next(request)


def error_response(status, message):
    return JSONResponse({"detail": message}, status_code=status)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.post("/api/import")
def import_files(words: UploadFile = File(), sentences: UploadFile = File()):
    if not (words.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(422, "Choose an Excel .xlsx workbook.")
    words_data = words.file.read(MAX_UPLOAD + 1)
    sentence_data = sentences.file.read(MAX_UPLOAD + 1)
    if max(len(words_data), len(sentence_data)) > MAX_UPLOAD:
        raise HTTPException(413, "Each import file must be 1 MB or smaller.")
    try:
        entries = import_entries(words_data, sentence_data)
        for entry in entries:
            try:
                Entry.model_validate(entry)
            except ValidationError as error:
                field = ".".join(str(part) for part in error.errors()[0]["loc"])
                raise ValueError(f"Word {entry['number']} ({entry['word']}) has an invalid {field} field.") from error
    except UnicodeDecodeError as error:
        raise HTTPException(422, "Save the sentence file as UTF-8 text.") from error
    except (ValueError, BadZipFile, InvalidFileException, KeyError, SyntaxError) as error:
        message = str(error) if isinstance(error, ValueError) else "The workbook could not be read as .xlsx."
        raise HTTPException(422, message) from error
    return {"entries": entries}


@app.post("/api/render")
def render_entry(entry: Entry):
    if not RENDER_SLOTS.acquire(blocking=False):
        raise HTTPException(429, "All render slots are busy. Try again in a moment.")
    directory = None
    try:
        directory = Path(tempfile.mkdtemp(prefix="arshams-export-"))
        bundle = directory / "vocabulary.zip"
        render(entry, bundle)
    except Exception as error:
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)
        if isinstance(error, VoiceUnavailableError):
            logger.warning("Online narration failed for %s (%s)", error, type(error.__cause__).__name__)
            raise HTTPException(
                503, "The selected voice is unavailable. Check your internet connection, try again, or choose Offline German.",
            ) from error
        logger.exception("Vocabulary render failed")
        raise HTTPException(500, "Export failed. Check that FFmpeg and the German voice are installed.") from error
    finally:
        RENDER_SLOTS.release()
    return FileResponse(
        bundle, media_type="application/zip", filename="vocabulary.zip",
        background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
    )


@app.post("/api/batches", status_code=202)
def create_batch(payload: BatchRequest, request: Request):
    service = request.app.state.youtube
    if payload.upload_to_youtube:
        local_post(request)
        connection = require_connection(service)
    batch = request.app.state.batch_exports.create(payload.entries)
    if payload.upload_to_youtube:
        service.enqueue(UUID(batch["id"]), connection, payload.youtube_settings)
        batch["youtube"] = service.summary(UUID(batch["id"]), batch)
    return batch


@app.get("/api/batches/{identifier}")
def batch_status(identifier: UUID, request: Request):
    exports = request.app.state.batch_exports
    try:
        batch = exports.summary(exports.read(identifier))
    except FileNotFoundError as error:
        raise HTTPException(404, "Batch not found.") from error
    batch["youtube"] = request.app.state.youtube.summary(identifier, batch)
    return batch


@app.post("/api/batches/{identifier}/retry", status_code=202)
def retry_batch(identifier: UUID, request: Request, payload: BatchRetry | None = None):
    try:
        return request.app.state.batch_exports.retry(identifier, offline=payload.offline if payload else False)
    except FileNotFoundError as error:
        raise HTTPException(404, "Batch not found.") from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@app.get("/api/batches/{identifier}/download")
def download_batch(identifier: UUID, request: Request):
    exports = request.app.state.batch_exports
    batch = batch_status(identifier, request)
    if not batch["download_ready"]:
        raise HTTPException(409, "The batch ZIP is not available yet.")
    return FileResponse(
        exports.path(identifier) / "export.zip",
        media_type="application/zip", filename="vocabulary-batch.zip",
    )
