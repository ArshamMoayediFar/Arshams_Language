"""HTTP entry point for the vocabulary studio."""

import logging
import shutil
import tempfile
from pathlib import Path
from threading import BoundedSemaphore
from zipfile import BadZipFile

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from starlette.background import BackgroundTask

from importing import import_entries
from renderer import Entry, VoiceUnavailableError, render

STATIC = Path(__file__).with_name("static")
MAX_REQUEST = 3 * 1024 * 1024
MAX_UPLOAD = 1024 * 1024
RENDER_SLOT = BoundedSemaphore()
logger = logging.getLogger(__name__)
app = FastAPI(title="Arsham’s Language Studio")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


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
    return FileResponse(STATIC / "index.html")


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
    if not RENDER_SLOT.acquire(blocking=False):
        raise HTTPException(429, "Another video is rendering. Try again in a moment.")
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
        RENDER_SLOT.release()
    return FileResponse(
        bundle, media_type="application/zip", filename="vocabulary.zip",
        background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
    )
