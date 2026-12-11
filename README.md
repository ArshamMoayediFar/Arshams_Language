# Arsham’s Language Studio

Create German vocabulary videos for Shorts, Reels, or TikTok. Enter a word and three examples in the browser or import the Excel vocabulary and text sentence packs from the notebook workflow. Each export contains a vertical 1080 × 1920 MP4 and a matching JPEG thumbnail. The preview lets you switch between the word and example cards while you edit.

## Run with Docker

From the repository root:

```sh
docker build -t arshams-language .
docker run --rm -p 127.0.0.1:8000:8000 arshams-language
```

Open [http://localhost:8000](http://localhost:8000). Under **Narration voice**, choose **Ingrid** or **Jonas** for Austrian German. The same voice reads the vocabulary word and all three examples. Both voices use the notebook's Edge speech service, which receives the German text and requires an internet connection. No API key is needed. Choose **Offline German** to use eSpeak NG locally, or **No narration** for a silent export. Voice-over videos run for about 20 seconds and extend when a clip needs more room.

## Import vocabulary

Use an `.xlsx` workbook with one entry per row. An optional header can use `number | article | word | translation`. The app also accepts a combined article and word in one cell (such as `der Morgen`) or a word by itself. Without numbering, the app uses vocabulary row order.

In a UTF-8 text file, put three German example sentences per word. Separate packs with a blank line or leave them contiguous in groups of three. An optional translation can follow a pipe or a tab.

```text
Am Morgen trinke ich Kaffee. | I drink coffee in the morning.
Der Morgen ist ruhig. | The morning is quiet.
Jeden Morgen gehe ich spazieren. | I go for a walk every morning.
```

Word number 1 uses the first sentence pack, word number 2 the second, and so on. Select an imported entry in the editor to review it and generate its video. The app supports up to 250 entries per import, with a 1 MB limit per file. Video exports are generated one at a time.

## Run without Docker

Install Python 3.11 or newer, FFmpeg (with libx264), eSpeak NG, and the DejaVu Sans fonts. Then run:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app
```
