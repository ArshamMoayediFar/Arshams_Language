"""Persistent background exports for imported vocabulary lists."""

import json
import logging
import re
import shutil
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Event, Lock, Thread
from uuid import UUID, uuid4
from zipfile import ZipFile

from pydantic import BaseModel, Field

from importing import MAX_BATCH_ENTRIES
from renderer import Entry, VoiceUnavailableError, render
from youtube import UploadSettings

ACTIVE = {"queued", "rendering", "packaging"}
logger = logging.getLogger(__name__)


class BatchRequest(BaseModel):
    entries: list[Entry] = Field(min_length=1, max_length=MAX_BATCH_ENTRIES)
    upload_to_youtube: bool = False
    youtube_settings: UploadSettings = Field(default_factory=UploadSettings)


class BatchRetry(BaseModel):
    offline: bool = False


class BatchExports:
    def __init__(self, directory, render_slots, workers):
        self.directory = directory
        self.render_slots = render_slots
        self.workers = workers
        self.stop_requested = Event()
        self.retry_lock = Lock()
        self.worker = Thread(target=self.work, name="batch-exports", daemon=True)

    def start(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.worker.start()

    def stop(self):
        self.stop_requested.set()
        self.worker.join(timeout=2)

    def path(self, identifier):
        return self.directory / str(identifier)

    def read(self, identifier):
        return json.loads((self.path(identifier) / "batch.json").read_text(encoding="utf-8"))

    def write(self, batch):
        folder = self.path(batch["id"])
        pending = folder / "batch.json.tmp"
        pending.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
        pending.replace(folder / "batch.json")

    def create(self, entries):
        identifier = uuid4()
        self.path(identifier).mkdir(mode=0o700)
        batch = {
            "id": str(identifier), "created": time.time(), "status": "queued",
            "message": "", "current": None, "active_count": 0, "voice_unavailable": False,
            "items": [{"entry": entry.model_dump(), "status": "pending"} for entry in entries],
        }
        try:
            self.write(batch)
        except OSError:
            shutil.rmtree(self.path(identifier), ignore_errors=True)
            raise
        return self.summary(batch)

    def retry(self, identifier, *, offline=False):
        with self.retry_lock:
            batch = self.read(identifier)
            summary = self.summary(batch)
            if not summary["can_retry"]:
                raise ValueError("This batch has no items to retry.")
            if offline and not summary["can_use_offline"]:
                raise ValueError("Offline resumption is available when the online voice pauses a batch.")
            for item in batch["items"]:
                if item["status"] == "failed":
                    item["status"] = "pending"
                if offline and item["status"] == "pending" and item["entry"]["voice"]:
                    item["entry"]["voice_id"] = "offline"
            batch.update(status="queued", message="", current=None, active_count=0, voice_unavailable=False)
            self.write(batch)
            return self.summary(batch)

    @staticmethod
    def summary(batch):
        items = batch["items"]
        failures = [
            {"position": index, "word": item["entry"]["word"]}
            for index, item in enumerate(items, start=1) if item["status"] == "failed"
        ]
        done = sum(item["status"] == "done" for item in items)
        status = batch["status"]
        return {
            "id": batch["id"], "status": status, "message": batch["message"],
            "current": batch["current"], "active_count": batch.get("active_count", 0),
            "total": len(items), "done": done,
            "failures": failures, "download_ready": status == "complete" and done > 0,
            "can_retry": status == "paused" or (status == "complete" and bool(failures)),
            "can_use_offline": status == "paused" and batch.get("voice_unavailable", False),
        }

    @staticmethod
    def pack(batch, folder):
        with ZipFile(folder / "export.zip.tmp", "w") as archive:
            for index, item in enumerate(batch["items"], start=1):
                if item["status"] != "done":
                    continue
                word = item["entry"]["word"]
                slug = re.sub(r"[^\w-]+", "-", word).strip("-_") or "word"
                with ZipFile(folder / f"{index}.zip") as source:
                    for name in ("vocabulary.mp4", "thumbnail.jpg"):
                        target = f"{index:03d}-{slug}/{name}"
                        with source.open(name) as contents, archive.open(target, "w", force_zip64=True) as member:
                            shutil.copyfileobj(contents, member)
        (folder / "export.zip.tmp").replace(folder / "export.zip")

    def render_item(self, entry, clip):
        while not self.stop_requested.is_set():
            if self.render_slots.acquire(timeout=0.25):
                break
        else:
            return False

        partial = clip.with_suffix(".zip.tmp")
        try:
            render(entry, partial)
            partial.replace(clip)
            return True
        finally:
            self.render_slots.release()
            partial.unlink(missing_ok=True)

    def process(self, batch):
        folder = self.path(batch["id"])
        pending = deque()
        for index, item in enumerate(batch["items"], start=1):
            if item["status"] != "pending":
                continue
            clip = folder / f"{index}.zip"
            if clip.exists():
                item["status"] = "done"
            else:
                pending.append((index, item, clip))

        voice_unavailable = False
        active = {}
        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="video") as executor:
            while pending or active:
                while (
                    pending and len(active) < self.workers
                    and not voice_unavailable and not self.stop_requested.is_set()
                ):
                    index, item, clip = pending.popleft()
                    entry = Entry.model_validate(item["entry"])
                    future = executor.submit(self.render_item, entry, clip)
                    active[future] = (index, item, entry.title)
                if not active:
                    break

                batch.update(
                    status="rendering", active_count=len(active), current=next(iter(active.values()))[2],
                )
                self.write(batch)
                finished, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in finished:
                    index, item, _ = active.pop(future)
                    try:
                        if future.result():
                            item["status"] = "done"
                    except VoiceUnavailableError:
                        voice_unavailable = True
                    except OSError:
                        raise
                    except Exception:
                        logger.exception("Batch %s item %d failed", batch["id"], index)
                        item["status"] = "failed"

        batch.update(current=None, active_count=0)
        if voice_unavailable:
            batch.update(
                status="paused", voice_unavailable=True,
                message="The online voice is unavailable. Resume or finish the remaining videos with Offline German.",
            )
            self.write(batch)
            return
        if self.stop_requested.is_set():
            self.write(batch)
            return
        batch["status"] = "packaging"
        self.write(batch)
        if any(item["status"] == "done" for item in batch["items"]):
            self.pack(batch, folder)
        batch["status"] = "complete"
        self.write(batch)

        if all(item["status"] == "done" for item in batch["items"]):
            for index in range(1, len(batch["items"]) + 1):
                try:
                    (folder / f"{index}.zip").unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove temporary video %d from batch %s", index, batch["id"])

    def work(self):
        while not self.stop_requested.is_set():
            batches = []
            for folder in self.directory.iterdir():
                try:
                    batch = self.read(UUID(folder.name))
                except (ValueError, FileNotFoundError):
                    continue
                if batch["status"] in ACTIVE:
                    batches.append(batch)
            if not batches:
                self.stop_requested.wait(0.75)
                continue
            batch = min(batches, key=lambda value: value["created"])
            try:
                self.process(batch)
            except Exception:
                logger.exception("Batch %s could not be completed", batch["id"])
                batch.update(
                    status="paused", current=None, active_count=0, voice_unavailable=False,
                    message="The batch could not be saved or packaged. Check available disk space, then resume.",
                )
                try:
                    self.write(batch)
                except OSError:
                    self.stop_requested.wait(5)
