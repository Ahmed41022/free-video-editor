# Free Video Editor

[![Tests](https://github.com/Ahmed41022/free-video-editor/actions/workflows/tests.yml/badge.svg)](https://github.com/Ahmed41022/free-video-editor/actions/workflows/tests.yml)

A free video editor for Windows. Cut videos, make them vertical for Reels and TikTok, get them under Discord's
10 MB, write captions from the speech, hide a face, record your voice over them, or take the sound out as an MP3.
In English and Arabic.

Everything runs on your computer, and no files are ever uploaded. The app only goes online to look for a newer
version once a day (you can turn it off) and, if you use automatic captions, for a one-time download of the speech
model. "Report a problem" opens your web browser on the project's GitHub page.

![The editor: a video of a sunset with a caption on it, the timeline below, and the Captions tool at the side](docs/editor.webp)

## Download

Get either file from the [latest release](https://github.com/Ahmed41022/free-video-editor/releases/latest):

- **`FreeVideoEditor-Setup-<version>.exe`**: the installer. It installs just for you (no administrator
  rights needed, or choose all users), adds a Start menu entry, optionally a desktop shortcut, and an
  "Open with Free Video Editor" entry for video and audio files. It doesn't change which app opens your files by
  default. New versions come by themselves. Remove it from Windows **Settings → Apps**.
- **`FreeVideoEditor.exe`**: the portable version. Double-click it; nothing to install. It is one file that
  unpacks itself to a temporary folder each time it starts, so it takes a few seconds longer to open. It tells you
  when a newer version is out, and you download that yourself.

Everything the app needs is built in either way. The installed program lists the licenses of the software
it includes in Start menu → Free Video Editor → **Licenses**; they are also in [licenses/](licenses/).

**Install with winget:**
`winget install AhmedRagab.FreeVideoEditor`. The manifests are in [packaging/winget](packaging/winget/README.md).

The website is also available [in Arabic](https://ahmed41022.github.io/free-video-editor/ar/) (الموقع بالعربية),
and so is the app.

> Windows SmartScreen may warn about an unrecognized app the first time because the files aren't code-signed.
> Click **More info → Run anyway**.
> Code signing is being prepared; see [docs/code-signing.md](docs/code-signing.md).

## How to use

1. **Start.** Drop your videos on the start page, or choose a job (**Cut it**, **Make it smaller**, **Make it
   vertical**, **Add captions**, **Get the sound**, **Fix for my phone**) and then your files. Files can also be
   dropped right on a job.
2. **Edit.** The six tools are at the side: **Shape**, **Picture**, **Text**, **Captions**, **Sound** and **Speed**.
   Cutting happens on the timeline below the picture.
3. **Export.** Press **Export** and say where the video is going. It is saved next to the original as a new file, and
   you can go on working meanwhile.

There is nothing to save: your work is kept by itself. Can't find something? Press **Ctrl+K** and type a word for it,
like "blur" or "mp3".

![The start page: a place to drop videos, six jobs with a picture of each, and cards of recent work](docs/start-page.webp)

## Features

### The start page and your work

- As soon as you change something, your work is kept by itself under the name of its first file, and has a card on the
  start page. Click its name at the top of the window to give it another one
- A piece of work keeps the files, every file's settings and the order; your videos themselves are never copied.
  Files that were moved or deleted stay in it, marked
- After a crash the start page offers **Recover**
- **Hide** takes your recent work off the start page without deleting anything; **Delete** on a card removes only that
  work, never a video
- It is kept in small files in `%LOCALAPPDATA%\Free Video Editor\projects` (the XDG data folder on Linux)

### Cutting

- **Split**, **Cut out**, **Start here** and **End here** on the timeline; playback skips what is cut, and **Put back**
  on a cut brings it back
- Drag over the timeline to mark a part, then cut it out, keep only that, change its speed, or hide something in it
- Hold Ctrl and turn the mouse wheel to look closer
- **Remove silences…** (in the **…** menu above the timeline) finds the pauses in a talk and cuts them out
- **Exact times…** in the same menu takes a typed start and end, like `0:15` or `1:02:30`
- **Fast, without any loss of quality**: when you only cut, export to **Same size and shape** with this ticked. The
  video is copied instead of made again, in seconds (MP4, MOV, MKV, WebM, M4V and TS). A part can start a little
  earlier than where you cut, because a copy has to start at a full picture

### Several files

- Select several, and what you change goes to all of them. Cuts, hidden areas, captions and recordings stay with the
  file on screen
- **One video** puts the files together in the order of the list (drag them to change it). Put a crossfade or a fade
  through black between two of them, and press **Watch all** to see the whole before you export
- Photos can go between the videos, each for as long as you like
- Add a whole folder, with its subfolders and only some names if you want

### Shape and picture

- Vertical (9:16), square (1:1), portrait (4:5) or wide (16:9): crop to fill it, or show everything with blurred or
  black sides. Drag the box on the picture, and a corner or the mouse wheel to zoom
- Turn and mirror; phone videos that are stored sideways are shown the right way up
- Brightness, contrast, saturation, midtones, sharpness and grain, and looks: black and white, warm, cool, vintage and
  high contrast
- **Steady shaky video** works while exporting, in two passes, so it takes longer and the preview doesn't show it
- **Hide something**: cover a face, a name or a number plate with blur, blocks or black, for as long as you choose
- Fade the picture in and out
- **Result** (or the B key) shows the picture exactly as it will be

### Text and captions

- Text on the video, as much as you like: any installed font, size, color, outline, a box behind it, where it goes
  (drag it) and when it shows. Arabic, Hebrew and other scripts that run right to left are joined and ordered correctly
- A logo or watermark, in a corner or anywhere
- **Automatic captions** in Arabic, English, French, Spanish, German, Turkish, Hindi, Urdu and many more languages,
  written down on your own PC. See [Automatic captions](#automatic-captions)
- Or a caption file you have: `.srt`, `.vtt` or `.ass`. Captions follow your cuts and speed, and you see them on the
  picture as they will be in the finished video

### Sound and speed

- **Record your voice** over the video; the video's own sound can lower itself while you speak
- Music behind the video, which repeats if it is shorter and can lower itself when people talk
- Louder or quieter, less background noise, and quiet and loud parts made even (−14 LUFS, like YouTube and Spotify)
- Recordings with several sound tracks (a game and a microphone, say): choose which are heard, or mix them. Move the
  sound when it is out of step with the picture
- Speed from 0.25× to 4× for the whole video or one part of it, and backwards. The voice keeps its pitch

### Export

![The Export window asks where the video is going: phone, Reels, YouTube, Discord, WhatsApp, email, just the sound, a GIF, or the same size and shape](docs/export.webp)

| Where it is going | What you get |
| --- | --- |
| My phone | The whole picture, up to 1080p, a steady 60 frames a second that phones play: `name (phone-ready).mp4` |
| Reels, TikTok, Shorts | Vertical, 1080 × 1920: `name (phone).mp4` |
| YouTube | Wide, in full size and high quality |
| Discord, WhatsApp, Email | Under 10, 16 or 25 MB for each file. A long video gets a smaller picture so that it fits |
| Just the sound | An MP3, 128 to 320 kbps or variable, with the title and artist kept |
| GIF | A looping picture without sound, best for a few seconds |
| Same size and shape | High quality, nothing changed but your edits |

- **All options** has the rest: H.264, H.265, WebM, MOV, the size, the frame rate, the quality, any size in MB. A mix
  you use often can be kept as a button of its own
- Exports run in the background with the time left. They can be paused, where they use no processor time and carry on
  from the same frame as long as the app stays open, and a failed one can be tried again
- Uses an NVIDIA, AMD or Intel graphics card when there is one that can help
- **Save this picture…** (Ctrl+Shift+S) saves the picture at the playhead as a PNG or JPG
- Nothing is ever overwritten: a name that is taken gets a number, like `file (1).mp3`
- Opens MP4, MOV, MKV, AVI, WEBM, M4V and other common formats, photos, and sound (MP3, M4A, AAC, WAV, FLAC, OGG, OPUS)

### The app

- English and Arabic (واجهة عربية كاملة من اليمين إلى اليسار). It follows Windows, or choose in **Settings**. The
  timeline stays left to right, because time runs that way. The texts are in
  [`video_converter/locales/ar.json`](video_converter/locales/ar.json)
- Dark and light; undo and redo for every change
- **Smooth previews**: 4K and other very large videos play from a small copy that is made in the background; exports
  always use the original. To watch one file as it is, right-click it and tick **Play this file as it is**
- New versions: once a day the app asks GitHub for the latest release, a plain request that sends nothing but the
  app's name and version. The installed app downloads it in the background, checks it against the release's SHA-256,
  and installs it when you say so or when you close the app, never during an export. Turn it off in **Settings**

## More about some things

### Videos that won't play on your phone

Game recordings and screen captures often have a frame rate that changes from moment to moment, and some phones just
say the video is unsupported. Choose **Fix for my phone** on the start page, pick the videos, and press **Export**. The
copies have a steady 60 frames a second with phone-safe H.264 and AAC. For 30, change **Frame rate** under **All
options** to **Steady 30 fps**. A video that is slower than that keeps its own rate, and the original is never changed.

### Videos that are too big to send

Choose **Make it smaller** on the start page, or **Discord**, **WhatsApp** or **Email** when you export. For another
size, set **Quality** under **All options** to **Fit in a file size**. The picture gets what is left after the sound, in
two passes, and a picture that can't look decent in that size is made smaller (720p, 480p or 360p). The file comes out
under that size, usually within 3% of it. A file that is too long to fit is named and left out. Sizes count a megabyte
as a million bytes, the way they are advertised.

### Adding a folder

**Choose a folder** (or dropping one on the window) shows the files it would add before it adds them. **Include files in
subfolders** looks in every folder inside it too. **Only some names…** takes only the files with some text in their
name, or leaves files out: `(phone-ready)` there skips the copies you already made. Put commas between several words,
and use `*` for any text and `?` for any one character.

### Automatic captions

Open **Captions** and press **Make captions**. Choose the language (or leave it on *Detect automatically*) and how
accurate to be, and tick **Translate to English** if you want them in English whatever is spoken.

| Level | Download (once) | Good for |
| --- | --- | --- |
| Fast | 75 MB | Quick drafts and clear English speech |
| Balanced (default) | 141 MB | Most videos, in most languages |
| Accurate | 464 MB | Accents, noise, and languages like Arabic; the slowest |

- **Everything runs on your PC.** The speech models are not part of the program. The first time you pick a level,
  its model is downloaded once from Hugging Face (the official `Systran/faster-whisper-*` repositories, over
  HTTPS; no other site is contacted for this) into `%LOCALAPPDATA%\Free Video Editor\models`. Each file is checked
  against a SHA-256 hash that is built into the program, and a download can be cancelled and picks up where it
  stopped. After that, captions work with no internet. **Settings → Captions** shows what is on this PC and deletes it.
- **What is listened to**: the original file between its start and end (cuts are ignored, so if you put a cut part back
  its captions are there).
- **The result** is saved as `name.srt` next to the video (`name (1).srt` if that exists) and put on the video, in one
  undo step. **Edit captions…** opens a table: click words or times to change them, Enter goes to the next caption, and
  captions can be added and deleted.
- Captions have lines of at most 42 characters, two lines at most, between about 1 and 6 seconds, breaking at pauses
  and punctuation. Very long videos take a while (the Balanced level is usually several times faster than real time on
  a modern PC); **Cancel** stops within a few seconds.

From the command line, `--auto-captions` writes the `.srt` and burns it into the exported video, and
`--captions-only` just writes the `.srt` (see the table below).

### Keyboard shortcuts

| Key | Action |
| --- | --- |
| Space | Play and pause |
| J / L | Back and forward 5 seconds |
| ← / → | One frame back and forward (with Shift: one second) |
| Home | Go to the start |
| I / O | Start and end the video here |
| S | Split here |
| X | Cut out the marked part or this piece |
| B | Show the finished picture |
| Ctrl+wheel | Look closer at the timeline |
| Ctrl+Z / Ctrl+Y | Undo and redo |
| Ctrl+O | Add files |
| Ctrl+A | Select all files (in the list) |
| Ctrl+E | Export |
| Ctrl+K | Find anything |
| Ctrl+Shift+S | Save this picture |
| Ctrl+, | Settings |

### Coming from version 3

The first start of version 4 copies your projects and own presets to a folder called `projects before 4.0` and then
uses them as they are. New files now keep their own shape; before, they started cropped to 9:16. **Export all** and
**Join into one** are gone: select the files and press **Export**, or switch the list to **One video**.

## Running from source

Requires Python 3.9+, the packages in `requirements.txt` (`pip install -r requirements.txt`), and ffmpeg
(`winget install Gyan.FFmpeg`, `brew install ffmpeg`, `sudo apt install ffmpeg`, or `pip install imageio-ffmpeg`). The
app looks for ffmpeg in the `FFMPEG_PATH` environment variable, then on your `PATH`, then in `imageio-ffmpeg`.

```bash
python -m video_converter
```

On Windows you can also double-click **`Free Video Editor.pyw`**.

### Command line

Pass one or more files to convert them without opening the window:

```bash
python -m video_converter "My video.mp4" another.mp4 -q 320 -o converted
python -m video_converter "My video.mp4" --video phone --fit blur --start 0:10 --end 0:40
python -m video_converter "My video.mp4" --video original --cut 0:05-0:12 --cut 1:00-1:10 --speed 1.5
python -m video_converter intro.mp4 main.mp4 --video widescreen --fade-in 1 --fade-out 2 --join
python -m video_converter "Game clip.mp4" --video original --fps 60 --size up1080   # plays on a phone
python -m video_converter clip.mp4 --video original --text "My title" --text-pos 0.5,0.15 --text-end 4 --logo logo.png
python -m video_converter talk.mp4 --video original --subtitles talk.srt --subtitle-position bottom
python -m video_converter talk.mp4 --video original --auto-captions               # listen, write talk.srt, burn it in
python -m video_converter talk.mp4 --captions-only --caption-language ar --caption-model accurate   # just talk.srt
python -m video_converter "Big clip.mp4" --target-size 10                           # a copy that fits Discord's 10 MB
python -m video_converter clip.mp4 --format gif --start 0:05 --end 0:09             # a looping GIF
python -m video_converter clip.mp4 --video square --frame-at 0:12 --frame-out frame.png   # save one frame
```

| Option | Description |
| --- | --- |
| `-q`, `--quality` | MP3 quality: `128`, `192` (default), `256`, `320`, `vbr`, or `vbr-high` |
| `-o`, `--output-dir` | Folder for the results (default: next to each video) |
| `--start`, `--end` | Trim, e.g. `--start 0:15 --end 1:02:30` |
| `--overwrite` | Replace existing files instead of adding ` (1)` to the name |
| `--video` | Export an MP4 instead: `phone`, `square`, `portrait`, `widescreen`, or `original` |
| `--fit` | `crop` (default), `blur`, or `bars` |
| `--position X Y` | Crop position from 0 to 1 (default `0.5 0.5`, the center; other values are refused) |
| `--zoom` | Crop tighter, `1.0` to `3.0` (other values are refused) |
| `--rotate` | `90`, `180`, or `270` degrees clockwise |
| `--mirror`, `--mute` | Flip left-right; remove the sound |
| `--size` | Short side in pixels: `1080`, `720`, or `480`, or `up1080` for the source's size but at most 1080 (never enlarged). Default: the source's short side; phone, portrait and square stop at `1080` |
| `--fps` | `60` or `30` for a steady frame rate with phone-safe H.264 and AAC (a slower video keeps its own rate), or `source` (default) to leave it alone. `--video original --fps 60` makes a copy that plays on a phone, saved as `name (phone-ready).mp4` |
| `--video-quality` | `high`, `balanced` (default), or `small` |
| `--format` | `mp4` (H.264, default), `hevc` (H.265 in an MP4: smaller, but older phones can't play it; saved as `name (phone H.265).mp4`), `webm` (VP9 and Opus), `mov` (H.264), or `gif` (a looping picture with no sound). Without `--video` it makes a video of the original shape |
| `--target-size MB` | Make the file fit in this many megabytes (`10` Discord, `16` WhatsApp, `25` email), in two passes with the graphics card's bitrate control when it is used. The file comes out under that size, usually within 3% of it. A picture that can't look decent in that size is made smaller (and it says so), or the export fails with a message. Not for a GIF |
| `--gif-fps`, `--gif-width` | With `--format gif`: the most frames a second (default `15`) and the widest the GIF gets in pixels (default `480`). A GIF longer than 15 seconds prints a warning about its size |
| `--frame-at TIME`, `--frame-out FILE` | Save the frame at that time of the video as a `.png` or `.jpg`, with the picture options applied (`--video phone`, `--look bw`, and so on), instead of exporting |
| `--cut START-END` | Remove a section, e.g. `--cut 0:05-0:12`; repeat it to remove more |
| `--remove-silences` | Cut out the pauses (stretches with no sound), keeping a little silence around the speech. Works with MP3 and `--video` exports |
| `--silence-db`, `--silence-min`, `--silence-pad` | With `--remove-silences`: how quiet counts as silence, `-60` to `-20` dB (default `-35`); the shortest pause to cut, `0.3` to `3` seconds (default `0.6`); the silence left on each side of the speech, `0` to `0.5` seconds (default `0.15`) |
| `--speed` | `0.25` to `4`, e.g. `2` for twice as fast (default `1`) |
| `--reverse` | Play backwards (holds every frame in memory, so a long clip prints a warning) |
| `--fade-in`, `--fade-out` | Fade the picture and sound in from / out to black and silence, in seconds |
| `--join` | Make one file of all the inputs, in the order given (an MP4 with `--video`, else an MP3) |
| `--volume DB` | Louder or quieter, `-20` to `20` dB (default `0`) |
| `--normalize` | Make the loudness even at −14 LUFS, like YouTube and Spotify (measures first, then applies) |
| `--denoise-audio` | Reduce background noise: `light` or `strong` |
| `--music FILE` | Lay this music under the whole result: it repeats if it is shorter and fades out over the last 2 seconds. Works with `--join`, cuts and `--speed`; with `--mute` there is no sound at all |
| `--music-volume DB` | The music's volume, `-40` to `0` dB (default `-18`); needs `--music` |
| `--duck` | Lower the music while the video's own sound plays; needs `--music` |
| `--text TEXT` | Write this text on the video (`\n` starts a new line); needs `--video`. One text from the command line |
| `--text-start`, `--text-end` | When the text shows, on the finished video (after cuts and speed); default: the whole video |
| `--text-pos X,Y` | Where the middle of the text sits, as shares of the frame, e.g. `0.5,0.85` (default, bottom and centered) |
| `--text-size N`, `--text-color COLOR`, `--text-font FAMILY` | The text's height as a share of the video's height, `0.02` to `0.4` (default `0.06`); `#RRGGBB` or a name like `yellow` (default white); an installed font (default Arial) |
| `--logo FILE` | Show this picture over the whole video; needs `--video` |
| `--logo-pos`, `--logo-size N`, `--logo-opacity N` | `top-left`, `top-right`, `bottom-left`, `bottom-right` (default), `center`, or `X,Y` for the logo's middle; its width as a share of the video's, `0.03` to `0.8` (default `0.15`); `0.05` to `1` (default `1`) |
| `--subtitles FILE` | Burn in an `.srt`, `.vtt` or `.ass` file made for the original video. Its times move with cuts, the trim and `--speed`; not with `--join` |
| `--subtitle-size N`, `--subtitle-position`, `--subtitle-color` | Height as a share of the video's (default `0.05`); `bottom` (default), `middle` or `top`; `#RRGGBB` or a name |
| `--auto-captions` | Listen to the speech, save the captions as `name.srt` (next to the video, or in `-o`) and burn them into the exported video; needs `--video` (or `--format` / `--target-size`). Works with cuts, the trim and `--speed`; the `--subtitle-*` options set the look. Not with `--subtitles`, `--join` or `--frame-at`. The first use of a `--caption-model` downloads its model (once) |
| `--captions-only` | Only write the `.srt` (implies `--auto-captions`); `--start` and `--end` choose the part to listen to. Exit code 1 if no speech was found |
| `--caption-language CODE` | The language spoken: `ar`, `en`, `fr`, `es`, `de`, `tr`, `hi`, `ur`, … or `auto` (default) to detect it |
| `--caption-model` | `fast` (75 MB download), `balanced` (141 MB, default) or `accurate` (464 MB) |
| `--translate-captions` | Write the captions in English, whatever language is spoken |
| `--brightness`, `--contrast`, `--saturation`, `--gamma` | Adjust the picture, e.g. `--contrast 1.2` (`--help` lists the ranges) |
| `--sharpen`, `--denoise` | Sharpen (`0` to `1.5`) or reduce noise (`0` to `10`) |
| `--look` | `bw`, `warm`, `cool`, `vintage`, or `contrast` |
| `--stabilize` | `light` or `strong` |

## Building the exe

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements-build.lock
.venv\Scripts\python build_exe.py            # the portable exe: dist\Free Video Editor.exe
.venv\Scripts\python build_exe.py --onedir   # a folder: dist\Free Video Editor\
```

`requirements-build.lock` has the exact versions the releases are built with; `requirements-build.txt` lists the
loose ones (newest versions). Both builds include ffmpeg, the Qt libraries and the speech engine for automatic
captions (faster-whisper with CTranslate2; the speech models themselves are downloaded by the app when first
needed, not bundled). The single-file exe unpacks itself to a temporary folder every time it starts, which takes a
few seconds; the folder build does not, so the installer packs the folder. Expected sizes (3.0.0): the portable exe
about 130 MB, the folder about 345 MB, the installer about 95 MB. To check that a build can load the
speech engine without opening a window, run `build_exe.py --verify "dist\Free Video Editor.exe"` (or the folder), or
by hand `"dist\Free Video Editor.exe" --self-test-captions result.txt`: the exit code is 0 and `result.txt`
starts with `ok`.

To also build the installer, install [Inno Setup 6](https://jrsoftware.org/isdl.php) and run
`.venv\Scripts\python build_exe.py --onedir --installer`, which writes `dist\FreeVideoEditor-Setup-<version>.exe`
(`ISCC.exe` is found on `PATH`, in its usual install folder, or through the `ISCC` environment variable).
The installer script is `installer\FreeVideoEditor.iss`. The build refuses to run when
`licenses\FFMPEG-NOTICE.txt` no longer describes the ffmpeg it would bundle.

## Running the tests

```bash
python -m unittest discover -s tests -v
```

The tests generate short sample videos with ffmpeg and skip what they can't run: the conversion tests need
ffmpeg, and the editor tests (`tests/test_ui.py`) need PySide6, so run them from the build environment:
`.venv\Scripts\python -m unittest discover -s tests`. No test uses the network or writes to your models folder;
one optional test runs the real Fast speech model on made-up sound, and only if that model has already been
downloaded on the PC.
GitHub runs the whole suite on every push and pull request, on Windows and on Linux (`.github/workflows/tests.yml`).

**In parallel.** `python -m tests` runs the same tests on several processes, which is several times faster
(measured on one PC with 8 workers: about 3 minutes for 2,340 tests). It finds exactly the tests `unittest discover` finds, runs each test
class on one worker (so the class's setup runs once), and prints like `unittest`: the failures, then `Ran N tests`,
then `OK` or `FAILED`. The exit code is 1 if a test fails, errors or a worker dies.

```bash
python -m tests                                   # everything, one worker per CPU (at most 8)
python -m tests -j 4 -v                           # four workers, one line per test
python -m tests test_phone test_video.VideoExportTests   # only these modules, classes or tests
python -m tests --list                            # the ids of the tests, without running them
python -m tests --durations 15                    # also the slowest classes and tests
python -m tests --timeout 300                     # end a worker whose test takes longer than 300 s (default 900)
```

**On Linux** (the tests also run on Ubuntu 24.04; the exe is Windows-only): install ffmpeg and what Qt needs
without a screen, then the Python packages (`faster-whisper` is optional; without it two more tests skip, as measured: 30 skips against 28).

```bash
sudo apt install ffmpeg libxcb-cursor0 libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3 libasound2t64 fonts-dejavu-core
python3 -m venv .venv && .venv/bin/pip install PySide6==6.12.0 numpy
QT_QPA_PLATFORM=offscreen QT_AUDIO_BACKEND=alsa PYTHONUTF8=1 FFMPEG_PATH=$(command -v ffmpeg) .venv/bin/python -m tests
```

## Code layout and style

The program is the `video_converter` package. The big areas are packages, each split by job; every
public name is re-exported from the package's `__init__.py`, so `from video_converter.core import X` and
`from video_converter.ui.main_window import MainWindow` work as they always did.

| Package | What is in it |
| --- | --- |
| `core/` | ffmpeg plumbing: finding ffmpeg, probing a file, running a command with progress, cancel and pause, the part file an export is written to, converting to MP3 |
| `video/` | video exports: `VideoEdit` and its choices, the picture's geometry and filter graph, the ffmpeg command lines, fitting a file size, exporting, joining, single frames |
| `captions/` | text, logo and subtitles drawn into the picture: settings, filter escaping, reading subtitle files in any encoding, retiming |
| `cli/` | the command line (`python -m video_converter file.mp4 ...`); `__main__.py` only starts it or the app |
| `ui/main_window/` | the window: `MainWindow` is put together from one mixin per area (layout, library, selection, several files, the whole video, editing, captions, voice, previews, playback, exporting, updates, ...) |
| `ui/inspector/` | the tools' panels |
| `ui/home.py`, `ui/job_tiles.py` | the start page: recent work, and the jobs with their painted pictures |
| `ui/dialogs.py` | the one frame all dialogs and questions use |
| `ui/export_window.py`, `ui/settings_window.py`, `ui/search.py` | Export, Settings and Find anything |
| `destinations.py` | where a video can go, and the export options of each |
| `projects.py` | the work that is kept and the recovery copy: one JSON file each, atomic writes, unique names, dates |

Other modules (`project`, `timing`, `jobs`, `gpu`, `i18n`, ...) are single files. The style is PEP 8 with
99 columns, checked by flake8 and formatted by yapf (both set up in `setup.cfg` and pinned in
`requirements-build.txt`, and run by the tests workflow on Windows):

```bash
python -m flake8 video_converter tests                       # prints nothing when the code is clean
python -m yapf --diff --recursive video_converter tests      # prints nothing when it is formatted
python -m yapf --in-place --recursive video_converter tests  # formats it
```

`.git-blame-ignore-revs` lists the commit that reformatted the whole code base, so `git blame` skips it
(`git config blame.ignoreRevsFile .git-blame-ignore-revs`; GitHub reads the file by itself).

## Releases

Bump `__version__` in `video_converter/__init__.py`, then push a tag with the same number, e.g. `v2.3.2`.
The **Release** workflow (`.github/workflows/release.yml`) refuses a tag that doesn't match `__version__`, runs
the tests, builds the portable exe and the installer, checks both (the speech-engine self-test, the file sizes, and a
silent install, start and uninstall of the installer), and creates a **draft** release with both files and their
SHA-256 checksums. Nothing is published until you publish the draft. If a draft for the tag already exists, the
files are uploaded to it; the workflow fails rather than replace the files of a release that is already published.
Running the workflow by hand from the Actions tab only builds the files and attaches them to the run. The actions it
uses are pinned to commit SHAs, and Dependabot proposes updates.

## License

Free Video Editor is released under the [MIT License](LICENSE).
The Windows builds bundle FFmpeg (GPLv3, as a separate program), Qt for Python (LGPLv3) and the speech engine
for automatic captions (faster-whisper, CTranslate2, ONNX Runtime, tokenizers, NumPy; MIT, BSD and Apache 2.0). The
Whisper models (MIT) are downloaded on request and not bundled. The license texts, the exact versions, links to the
source code (including a written offer for the FFmpeg source) and the notes on replacing the Qt libraries are in
[licenses/](licenses/): [FFMPEG-NOTICE.txt](licenses/FFMPEG-NOTICE.txt), [QT-NOTICE.txt](licenses/QT-NOTICE.txt)
and [SPEECH-NOTICE.txt](licenses/SPEECH-NOTICE.txt). The installer shows them and adds a **Licenses** shortcut.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).
