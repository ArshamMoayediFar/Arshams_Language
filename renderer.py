"""Render vocabulary cards and a vertical video from an editor entry."""

import asyncio
import math
import re
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zipfile import ZipFile

import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, ConfigDict, Field

WIDTH, HEIGHT = 1080, 1920
FPS = 25
BASE_COUNTS = (75, 141, 142, 142)
HANDLE = "@Arshams_Language"
DEFAULT_TAGLINE = "German vocabulary • A1"
PAPER = "#e7f2e5"
INK = "#18312c"
CORAL = "#bc472d"
THEMES = {
    "der": "#1c5368",
    "die": "#913647",
    "das": "#754811",
    "": "#31564a",
}
NEURAL_RATES = {"de-AT-IngridNeural": -3, "de-AT-JonasNeural": -12}


class VoiceUnavailableError(RuntimeError):
    """The selected online voice could not generate a clip."""


class TextFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    translation: str = Field("", max_length=180)


class Example(TextFields):
    german: str = Field(min_length=1, max_length=180)


class Entry(TextFields):
    article: Literal["", "der", "die", "das"] = ""
    word: str = Field(min_length=1, max_length=55)
    tagline: str = Field(DEFAULT_TAGLINE, max_length=65)
    examples: list[Example] = Field(min_length=3, max_length=3)
    voice: bool = True
    voice_id: Literal["offline", "de-AT-IngridNeural", "de-AT-JonasNeural"] = "offline"
    theme: Literal["notebook", "editorial"] = "editorial"

    @property
    def title(self):
        return " ".join(part for part in (self.article, self.word) if part)


@lru_cache(maxsize=128)
def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(name, size)


def wrapped(draw, text, face, width):
    lines = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if line and draw.textlength(candidate, font=face) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    if line:
        lines.append(line)
    return lines


def draw_block(draw, text, y, size, color, *, bold=False, max_lines=5, highlight=None, width=WIDTH - 160):
    if not text:
        return y
    while True:
        face = font(size, bold)
        lines = wrapped(draw, text, face, width)
        if len(lines) <= max_lines and all(
            draw.textlength(line, font=face) <= width for line in lines
        ):
            break
        size -= 2
    for line in lines:
        if highlight:
            pattern, accent = highlight
            x = (WIDTH - draw.textlength(line, font=face)) / 2
            for token in line.split():
                matched = pattern.fullmatch(token.strip('.,!?;:"„“”«»()'))
                draw.text((x, y), token, font=face, fill=accent if matched else color, anchor="lt")
                x += draw.textlength(token + " ", font=face)
        else:
            draw.text((WIDTH / 2, y), line, font=face, fill=color, anchor="mt")
        y += int(size * 1.35)
    return y


def notebook_slide(entry, example_index):
    navy, blue = "#0a0e1c", "#1e2c52"
    paper, muted, gold = "#f5f5f5", "#cdd2de", "#ffd666"
    colour = "#ff7d7d" if entry.voice_id == "de-AT-IngridNeural" else "#5aaaff"
    gradient = Image.linear_gradient("L").resize((WIDTH, HEIGHT))
    canvas = ImageOps.colorize(gradient, navy, blue)
    draw = ImageDraw.Draw(canvas)
    draw_block(draw, entry.tagline, 155, 50, paper, bold=True, max_lines=2)
    draw.rounded_rectangle((310, 1705, 770, 1790), radius=42, fill=gold, outline=paper, width=3)
    draw_block(draw, HANDLE, 1730, 40, navy, bold=True)
    draw.rounded_rectangle((68, 680, 1012, 1480), radius=42, fill="#0c101e", outline=colour, width=7)
    label = entry.article or "Vocabulary"
    if example_index is not None:
        label = f"Example {example_index + 1} / 3"
        draw_block(draw, entry.title, 456, 95, paper, bold=True, max_lines=2)
    font_size = 43
    chip_width = draw.textlength(label, font=font(font_size, True)) + 70
    draw.rounded_rectangle((540 - chip_width / 2, 635, 540 + chip_width / 2, 725), radius=45, fill=colour)
    draw_block(draw, label, 656, font_size, navy, bold=True)
    if example_index is None:
        y = draw_block(draw, entry.word, 812, 145, paper, bold=True, max_lines=2, width=840)
        draw_block(draw, entry.translation, y + 26, 58, muted, max_lines=3, width=840)
    else:
        example = entry.examples[example_index]
        y = draw_block(draw, example.german, 783, 72, paper, bold=True, max_lines=4, width=840)
        draw_block(draw, example.translation, y + 32, 51, muted, max_lines=4, width=840)
    return canvas


def make_slide(entry, path, example_index=None):
    if entry.theme == "notebook":
        notebook_slide(entry, example_index).save(path)
        return
    accent = THEMES[entry.article]
    canvas = Image.new("RGB", (WIDTH, HEIGHT), PAPER)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((48, 48, 1032, 1872), radius=26, outline=accent, width=3)
    draw.line((157, 325, 360, 312), fill=accent, width=9)
    draw.polygon(((889, 336), (926, 325), (938, 363), (901, 374)), fill=accent)
    draw.polygon(((151, 1560), (304, 1550), (306, 1567), (153, 1577)), fill=CORAL)
    draw_block(draw, entry.tagline, 200, 46, accent, bold=True, max_lines=2)

    if example_index is None:
        y = 735
        if entry.article:
            draw.polygon(((430, 711), (654, 695), (663, 812), (439, 828)), fill=accent)
            y = draw_block(draw, entry.article, 724, 74, "#ffffff", bold=True) + 35
        y = draw_block(draw, entry.word, y, 168, INK, bold=True, max_lines=2)
        draw.polygon(((440, y + 22), (638, y + 9), (640, y + 27), (442, y + 40)), fill=CORAL)
        draw_block(draw, entry.translation, y + 84, 66, accent, max_lines=3)
    else:
        example = entry.examples[example_index]
        y = draw_block(draw, entry.title, 425, 101, accent, bold=True, max_lines=2)
        y = draw_block(draw, f"Example {example_index + 1} / 3", y + 31, 44, accent)
        pattern = re.compile(re.escape(entry.word) + r"(?:e|en|er|es|n|s)?", re.IGNORECASE)
        y = draw_block(
            draw, example.german, max(745, y + 70), 70, INK,
            bold=True, max_lines=5, highlight=(pattern, accent),
        )
        draw_block(draw, example.translation, y + 65, 53, accent, max_lines=4)

    draw_block(draw, HANDLE, 1740, 41, accent, bold=True)
    canvas.save(path)


async def save_neural_clip(text, path, voice_id, rate):
    for attempt in range(2):
        try:
            await asyncio.wait_for(
                edge_tts.Communicate(text, voice_id, rate=f"{rate:+d}%").save(str(path)),
                timeout=20,
            )
            return
        except Exception:
            if attempt:
                raise
            await asyncio.sleep(0.75)


def synthesize(text, directory, voice_id, *, slow=False):
    wav_path = directory / "voice.wav"
    if voice_id == "offline":
        speed = "110" if slow else "150"
        subprocess.run(
            ["espeak-ng", "-v", "de", "-s", speed, "-w", str(wav_path), "--stdin"],
            input=text, text=True, capture_output=True, check=True, timeout=15,
        )
    else:
        mp3_path = directory / "voice.mp3"
        rate = NEURAL_RATES[voice_id] - (20 if slow else 0)
        try:
            asyncio.run(save_neural_clip(text, mp3_path, voice_id, rate))
        except Exception as error:
            raise VoiceUnavailableError(voice_id) from error
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(mp3_path),
                "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(wav_path),
            ],
            capture_output=True, check=True, timeout=15,
        )
    with wave.open(str(wav_path), "rb") as audio:
        return audio.readframes(audio.getnframes()), audio.getframerate()


def make_audio(entry, directory):
    clips = []
    for index, text in enumerate([entry.title, *(example.german for example in entry.examples)]):
        frames, rate = synthesize(text, directory, entry.voice_id)
        duration = len(frames) / (rate * 2)
        count = max(BASE_COUNTS[index], math.ceil((duration + 0.9) * FPS))
        clips.append((frames, count))
    repeat, _ = synthesize(entry.title, directory, entry.voice_id, slow=True)
    first, first_frames = clips[0]
    padding = b"\0" * (round(rate * 0.4) * 2)
    if len(first + repeat + padding * 3) <= round(first_frames * rate / FPS) * 2:
        clips[0] = (first + padding + repeat, first_frames)
    with wave.open(str(directory / "audio.wav"), "wb") as track:
        track.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        for audio, count in clips:
            samples = round(count * rate / FPS)
            segment = padding + audio
            track.writeframes(segment.ljust(samples * 2, b"\0"))
    return [count for _, count in clips]


def render(entry, bundle):
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        for index in range(4):
            make_slide(entry, directory / f"slide{index}.png", None if index == 0 else index - 1)
        make_slide(entry, directory / "thumbnail.jpg")
        counts = make_audio(entry, directory) if entry.voice else BASE_COUNTS
        manifest = [
            line
            for index, count in enumerate(counts)
            for line in (f"file slide{index}.png", f"duration {count / FPS:.2f}")
        ]
        (directory / "slides.txt").write_text("\n".join([*manifest, "file slide3.png"]) + "\n")
        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-filter_threads", "1",
            "-f", "concat", "-i", "slides.txt",
        ]
        if entry.voice:
            command += ["-i", "audio.wav", "-c:a", "aac"]
        command += [
            "-t", f"{sum(counts) / FPS:.2f}",
            "-vf", f"format=yuv420p,fps={FPS},tpad=stop_mode=clone:stop_duration=0.2", "-c:v", "libx264",
            "-preset", "veryfast", "-tune", "stillimage", "-threads", "2",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "vocabulary.mp4",
        ]
        subprocess.run(command, cwd=directory, capture_output=True, check=True, timeout=120)
        with ZipFile(bundle, "w") as archive:
            for filename in ("vocabulary.mp4", "thumbnail.jpg"):
                archive.write(directory / filename, filename)
