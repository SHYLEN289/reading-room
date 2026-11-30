# Reading Room
Upload a PDF or paste text -> your PC reads it in your cloned voice -> listen anywhere with highlighted text, music mixer, bookmarks and saved position.

## 1. Put the app on GitHub
Create a repo, upload everything in this folder, then Settings -> Pages -> Deploy from branch `main` / root.
Your app is at `https://YOUR-NAME.github.io/REPO/`. Open it in Chrome on your phone and choose "Add to Home screen".
(`.gitignore` keeps your voice sample and books out of GitHub. Never upload them.)

## 2. Set up the voice server on your Windows PC (once)
1. Install Python 3.11 and ffmpeg (`winget install ffmpeg`).
2. In the `server` folder: `py -3.11 -m venv venv`, `venv\Scripts\activate`, `pip install -r requirements.txt`
3. Copy a clean 10-30 second sample of your chosen voice into `server` and name it `voice.wav`.
4. Run `python reading_room_server.py` and keep it running while books convert.

## 3. Reach your PC from anywhere (free, private)
1. Install Tailscale on the PC and phone, same account.
2. In the Tailscale admin page, turn on MagicDNS and HTTPS certificates.
3. On the PC run `tailscale serve --bg 8000`. It prints an address like `https://my-pc.tailxxxx.ts.net`.
4. In the app: Settings -> Server address -> paste it. Done.

Optional: set the `READING_ROOM_TOKEN` environment variable on the PC and type the same token in Settings.
Do not use Tailscale Funnel (public internet) without a token.
