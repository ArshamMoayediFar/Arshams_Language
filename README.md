# Arsham’s Language Studio

Create German vocabulary videos for Shorts, Reels, or TikTok. Enter a word and three examples in the browser or import the Excel vocabulary and text sentence packs from the notebook workflow. Each export contains a vertical 1080 × 1920 MP4 and a matching JPEG thumbnail. The preview lets you switch between the word and example cards while you edit.

## Run with Docker

From the repository root:

```sh
docker build -t arshams-language .
docker run --rm -p 127.0.0.1:8000:8000 -v arshams-language-data:/data arshams-language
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

Word number 1 uses the first sentence pack, word number 2 the second, and so on. After importing, the main button generates the whole list. To export a single entry, select it and click **Generate only this word**. Each import supports up to 250 entries, with a 1 MB limit per input file.

## Export the whole list

1. Click **Import files for batch**, select the Excel workbook and matching sentence pack file, then click **Import vocabulary**. The app remembers the most recent import in the same browser.
2. Set the tagline and narration voice to use across the batch.
3. Click **Generate all … videos**. One click queues the full list and starts up to four renders in parallel, depending on the available CPU cores. The editor shows how many videos are rendering and how many are ready.
4. Click **Download batch ZIP** when the batch finishes. Each numbered folder contains the MP4 and matching JPG. If some entries fail, download the completed videos or retry the failed entries.

You can close the browser while a batch runs. Keep Docker running to continue rendering. If Docker stops, the same named volume in the command above lets the app resume on restart. If the online voice service keeps failing, choose **Resume batch** to try again or **Finish with Offline German** to render the remaining videos locally. Both choices keep the finished videos. Batch files stay in the volume. When running without Docker, they default to `.studio-data/` inside the project, or the directory set by `STUDIO_DATA_DIR`.

## Run without Docker

Install Python 3.11 or newer, FFmpeg (with libx264), eSpeak NG, and the DejaVu Sans fonts. Then run:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app
```
