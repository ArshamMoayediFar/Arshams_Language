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
2. Set the tagline, narration voice, and video theme to use across the batch.
3. Click **Generate all … videos**. One click queues the full list and starts up to four renders in parallel, depending on the available CPU cores. The editor shows how many videos are rendering and how many are ready.
4. Click **Download batch ZIP** when the batch finishes. Each numbered folder contains the MP4 and matching JPG. If some entries fail, download the completed videos or retry the failed entries.

You can close the browser while a batch runs. Keep Docker running to continue rendering. If Docker stops, the same named volume in the command above lets the app resume on restart. If the online voice service keeps failing, choose **Resume batch** to try again or **Finish with Offline German** to render the remaining videos locally. Both choices keep the finished videos. Batch files stay in the volume. When running without Docker, they default to `.studio-data/` inside the project, or the directory set by `STUDIO_DATA_DIR`.

## Video themes

- **Notebook Dialogue** adapts the supplied notebook's navy gradient, speaker-coloured accents, framed subtitle panels, and gold channel badge to the studio's vertical format.
- **Mint Editorial** uses mint paper, terracotta details, and bold typography. The accent changes with the German article.

The selected theme applies to the preview, MP4, and matching thumbnail.

## Connect YouTube

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select a project and enable the **YouTube Data API v3**.
2. Set up the OAuth consent screen. If the app is in testing, add the Google account that owns your YouTube channel as a test user. Create an OAuth client of type **Web application**, with the authorized redirect URI `http://localhost:8000/api/youtube/callback`. Use the same address each time you open the studio. [Google OAuth setup](https://developers.google.com/identity/protocols/oauth2/web-server)
3. In the repository folder, create a local file called `youtube.env` with these two lines. Use the values from the OAuth client and keep the file on your computer.

   ```dotenv
   YOUTUBE_CLIENT_ID=your-client-id
   YOUTUBE_CLIENT_SECRET=your-client-secret
   ```

4. Stop the old container and start the updated app with the same data volume and the credentials file.

   ```sh
   docker build -t arshams-language .
   docker run --rm --env-file youtube.env -p 127.0.0.1:8000:8000 -v arshams-language-data:/data arshams-language
   ```

5. Open [localhost:8000](http://localhost:8000), click **Connect YouTube**, and confirm the channel on Google's sign-in screen. Enter a title pattern, a description, and a visibility setting in the studio. **Private** is preselected. Choose **Upload this batch to YouTube after rendering** for the next export, or **Upload finished batch** for a batch already on screen.

The uploader sends the MP4s and metadata to YouTube after the batch is packaged. It saves progress in the Docker volume, can pause between upload requests, and waits for quota resets. The default YouTube API project quota is 100 upload requests per day. Keep Docker running to continue uploading. Use the same volume and reconnect the same channel if Google asks you to sign in again. [YouTube API quota](https://developers.google.com/youtube/v3/determine_quota_cost)

The studio stores Google authorization tokens and upload progress locally in the Docker volume. **Disconnect** deletes the local authorization tokens. You can also revoke access in your [Google Account connections](https://myaccount.google.com/connections). Uploads are governed by the [YouTube Terms of Service](https://www.youtube.com/t/terms) and [Google Privacy Policy](https://policies.google.com/privacy).

If Google shows **401: invalid_client** or **The OAuth client was not found**, open [Google Auth Platform Clients](https://console.cloud.google.com/auth/clients) in the correct project. Copy the full Client ID (ending in `.apps.googleusercontent.com`) and a Client secret from the same active **Web application** client. If the client is missing, create one with the redirect URI in step 2. Replace both example values in `youtube.env`, without quotes, and stop and start the container with the command in step 4 so it reads the updated file.

## Run without Docker

Install Python 3.11 or newer, FFmpeg (with libx264), eSpeak NG, and the DejaVu Sans fonts. Then run:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --no-access-log
```
