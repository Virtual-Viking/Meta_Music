# Meta Music

Meta Music is a Windows app that turns a folder of downloaded songs into a clean, playable music library. It works out what each song is, writes the correct details into a copy, and plays the result. It can also compare your library with your YouTube Music account and share your music with your phone.

Your original files are never changed. The app reads them from an **inbox** folder and saves finished copies in a separate **export** folder, which is also your library.

## Features

**Identify and organise**
- Watches the inbox, including subfolders, and processes new songs in the background.
- Recognises songs by their sound, then checks the title, artist and length.
- Exports confident matches by itself. Uncertain ones wait in Review for you to choose.
- Names files and folders by a pattern you can change, and adds cover art.
- Keeps a history of every export, with undo.
- Removes songs from the library without touching the inbox, and can bring them back.

**Listen**
- 3D album shelf, song list and search.
- Gapless playback, queue, shuffle, repeat and a 10-band equaliser.
- Full-screen record player with several vinyl colours, including liquid-filled ones.
- Synced lyrics and high-resolution artwork.
- Seven themes, and layouts for wide, normal and vertical screens.

**YouTube Music**
- Reads your library, liked songs, playlists and recent plays.
- Marks each song as Offline, Possible match or Missing, based on what is in your library.

**Collection**
- **Buy list:** missing songs, the ones you play most first, with links to four shops.
- **Albums:** which tracks you are missing from each album.
- **Playlists:** your YouTube playlists, made from your own files. Can be saved as `.m3u8`.
- **Checkup:** finds low-quality files, repeated songs and small artwork.

**Share**
- A phone page opened by QR code, to play, download and upload music.
- WebDAV access for file managers. The library is read-only, and new music goes to the inbox.
- Off by default, limited to the home network and protected by a code.

## How it works

```mermaid
flowchart LR
    Inbox[Inbox folder] --> Worker
    Worker[Inbox worker] --> Identify[Identification]
    Identify <--> Web1[AcoustID and MusicBrainz]
    Identify -->|confident| Export[Tag and export]
    Identify -->|not sure| Review[Your review]
    Review --> Export
    Export --> Library[Export folder and library index]
    Library --> Player
    Library --> Share[Home network sharing]
    Library --> Match[YouTube matching]
    YT[YouTube Music sync] --> Match
    Match --> Collection[Buy list, albums, playlists]
```

### What happens to a song

1. **Found.** The worker scans the inbox every 10 seconds. A file must stay unchanged for 10 seconds, so unfinished downloads are left alone.
2. **Recognised.** FFmpeg makes a fingerprint of the sound, and AcoustID looks it up. MusicBrainz supplies the details. If the sound gives no good match, the app searches by name instead.
3. **Scored.** Fingerprint, length, title and artist are combined into one confidence score.
4. **Decided.** At 85% or more, the song is exported automatically. Otherwise it goes to Review. A match found only by name always goes to Review at the default setting.
5. **Exported.** The file is copied, and the details and cover art are written into the copy. It is then moved to its final name, and the change is saved in History.
6. **Used.** The library index picks it up, so it appears in the player, sharing, YouTube matching and Collection.

Every song in the inbox goes through these steps. Your YouTube playlists play no part in deciding what is exported.

## Services

The app is one program, not a set of separately deployed microservices. Inside it, each service below has its own job, and most run in the background. They share one SQLite database.

| Service | File | What it does | Runs |
|---|---|---|---|
| App window | `desktop.py` | Window, tray icon, Google sign-in window | Always |
| Local API | `api.py` | Connects the interface to everything else | Always, on this PC only |
| Inbox worker | `worker.py` | Finds new files and processes the queue | Every 10 seconds |
| Identification | `identify.py`, `catalog.py` | Recognises songs and scores matches | For each new song |
| Tag and export | `tags.py`, `exporter.py` | Writes details into a copy and names it | For each matched song |
| Library index | `library.py` | Lists the export folder, serves audio and covers | Every minute and after changes |
| YouTube Music | `youtube.py`, `vault.py` | Syncs the account, stores the sign-in encrypted | Plays hourly, everything every 6 hours |
| Matching | `compare.py` | Decides whether two songs are the same | After each sync or library change |
| Collection | `collection.py` | Buy list, albums, playlists, large artwork | After matching |
| Checkup | `checkup.py` | Quality, repeats and artwork | When opened |
| Lyrics | `lyrics.py` | Finds and saves lyrics | When opened |
| Removal | `remove.py` | Takes songs out of the library | When asked |
| Share server | `share.py` | Phone page and WebDAV | Only when turned on |

### Online services

| Service | Used for |
|---|---|
| [AcoustID](https://acoustid.org) | Recognising a song by its sound. Needs a free key. |
| [MusicBrainz](https://musicbrainz.org) | Song and album details, full track lists |
| [Cover Art Archive](https://coverartarchive.org) | Album covers |
| [LRCLIB](https://lrclib.net) | Lyrics |
| YouTube Music, through [ytmusicapi](https://github.com/sigma67/ytmusicapi) | Your library, likes, playlists and plays |

Your music files are never uploaded to these services. Only fingerprints, names, lengths and IDs are sent.

## Built with

- **Backend:** Python, FastAPI, SQLite, Mutagen (tags), Pillow (images), FFmpeg (fingerprints)
- **Interface:** React, TypeScript, Vite, Web Audio, WebGL
- **Desktop:** pywebview (WebView2), pystray, PyInstaller

```text
metamusic/      Backend services
frontend/src/   Interface
tests/          Automated tests
build.ps1       Builds the app
```

The database, sign-in and image cache are kept in `%LOCALAPPDATA%\MetaMusic`.

## Build and run

You need Windows, Python, Node.js, and FFmpeg on your `PATH`.

```powershell
.\build.ps1                                 # builds dist\MetaMusic\MetaMusic.exe
.\.venv\Scripts\python.exe -m pytest        # runs the tests
```

On first start, choose the inbox and export folders and add your AcoustID key in Settings.

## Planned

Not built yet:

- Album and artist pages inside the YouTube Music section, with a back button
- Copy buttons for song and album names
- Keeping details and cover art that are already correct in the original file
- Showing, editing and reverting each changed detail in History
- Marking downloaded tracks in Collection → Albums, and exporting them from there
- Installer
- More sharing options
