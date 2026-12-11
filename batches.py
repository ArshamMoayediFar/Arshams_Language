"""Persistent background exports for imported vocabulary lists."""

import json
import logging
import re
import shutil
import time
from threading import Event, Lock, Thread
from uuid import UUID, uuid4
from zipfile import ZipFile

from pydantic import BaseModel, Field

from importing import MAX_BATCH_ENTRIES
from renderer import Entry, VoiceUnavailableError, render

ACTIVE = {"queued", "rendering", "packaging"}
logger = logging.getLogger(__name__)


class BatchRequest(BaseModel):
    entries: list[Entry] = Field(min_length=1, max_length=MAX_BATCH_ENTRIES)


class BatchExports:
    def __init__(self, directory, render_slot):
        self.directory = directory
        self.render_slot = render_slot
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
            "message": "", "current": None,
            "items": [{"entry": entry.model_dump(), "status": "pending"} for entry in entries],
        }
        try:
            self.write(batch)
        except OSError:
            shutil.rmtree(self.path(identifier), ignore_errors=True)
            raise
        return self.summary(batch)

    def retry(self, identifier):
        with self.retry_lock:
            batch = self.read(identifier)
            if not self.summary(batch)["can_retry"]:
                raise ValueError("This batch has no items to retry.")
            for item in batch["items"]:
                if item["status"] == "failed":
                    item["status"] = "pending"
            batch.update(status="queued", message="", current=None)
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
            "current": batch["current"], "total": len(items), "done": done,
            "failures": failures, "download_ready": status == "complete" and done > 0,
            "can_retry": status == "paused" or (status == "complete" and bool(failures)),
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

    def process(self, batch):
        folder = self.path(batch["id"])
        for index, item in enumerate(batch["items"], start=1):
            if self.stop_requested.is_set():
                return
            if item["status"] != "pending":
                continue

            clip = folder / f"{index}.zip"
            if clip.exists():
                item["status"] = "done"
                self.write(batch)
                continue

            entry = Entry.model_validate(item["entry"])
            batch.update(status="rendering", current=entry.title)
            self.write(batch)
            partial = clip.with_suffix(".zip.tmp")
            try:
                while not self.stop_requested.is_set():
                    if self.render_slot.acquire(timeout=0.25):
                        break
                else:
                    return
                try:
                    render(entry, partial)
                    partial.replace(clip)
                finally:
                    self.render_slot.release()
            except VoiceUnavailableError:
                batch.update(
                    status="paused", current=None,
                    message="The narration service is unavailable. Check your internet connection, then resume.",
                )
                self.write(batch)
                return
            except OSError:
                raise
            except Exception:
                logger.exception("Batch %s item %d failed", batch["id"], index)
                item["status"] = "failed"
            else:
                item["status"] = "done"
            finally:
                partial.unlink(missing_ok=True)
            self.write(batch)

        if self.stop_requested.is_set():
            return
        batch.update(status="packaging", current=None)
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
                    status="paused", current=None,
                    message="The batch could not be saved or packaged. Check available disk space, then resume.",
                )
                try:
                    self.write(batch)
                except OSError:
                    self.stop_requested.wait(5)
