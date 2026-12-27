# hitstar-extended

**A music timeline card game made from your own songs and photos.**

Every card has a QR code on one side and one of your photos on the other. Scan the code
with a phone, listen, and guess when the song came out. Then tap **Reveal** to see the
year, the artist and the title.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)

<p align="center">
  <img src="docs/images/cards-back.jpg" width="49%" alt="Four answer sides: a photo with the year, the artist and the title of a song, in colours taken from the photo">
  <img src="docs/images/cards-front.png" width="49%" alt="Four QR code sides, each with the card's number and a three-letter code">
</p>
<p align="center"><sub>One 10 × 15 cm photo print holds four cards: the answer sides (left) and the QR sides (right).</sub></p>

## Features

- **Your music, your server.** The cards come from your own tagged songs (MP3, M4A,
  FLAC, Ogg Vorbis, Opus), and the player streams them from your computer or server.
  No streaming account and no app: a phone's camera opens the card.
- **Your photos on the back.** Each card gets one of your photos: from the song's year,
  or from anywhere in your photo folder. They are spread evenly over the deck. The card
  takes its colours from its photo, and the text never covers the photo.
- **Smart cropping.** Optionally, the builder finds the faces and people in each photo
  and crops so that nobody is cut in half. This runs on your computer.
- **Print at home or at a photo lab.** You get a PDF for a duplex printer (A4, Letter or
  a page sized to your cards), or JPG pages for a photo lab, such as four cards on one
  borderless 10 × 15 cm print.
- **No spoilers.** Until someone taps Reveal, the player shows only a play button. The
  song file has its tags removed, and the phone's lock screen says "Music card 12".
- **Cards that last.** Both sides carry the card's number and a three-letter code, so
  fronts and backs that got mixed up find each other again. A lost card can be reprinted
  with the same QR code. Adding songs later never changes cards you have printed.
- **Decks and versions.** Make several decks, for example one per party or per decade,
  and freeze the set you printed as a version.
- **Songs are recognised by their audio,** not by file name or tags. Moving, renaming or
  retagging a file never makes a second card.
- **Easy to host.** One small Python web app, with SQLite by default or MariaDB.

<p align="center">
  <img src="docs/images/player.jpg" width="260" alt="The player on a phone: the card number, a big play button, a progress bar and the Reveal button">
  &nbsp;&nbsp;
  <img src="docs/images/player-revealed.jpg" width="260" alt="The player after Reveal: the photo, the year 1976, the artist and the title">
</p>
<p align="center"><sub>The player on a phone, before and after Reveal.</sub></p>

## How to play

1. Deal each player one card, answer side up. It starts their timeline.
2. On your turn, scan the next card and play the song for everyone.
3. Say where the song goes in your timeline: before, between or after your cards.
4. Tap **Reveal**. If you placed it right, the card joins your timeline, answer side up.
5. The first player with ten cards wins.

Add your own rules: a bonus for naming the artist, teams, or a deck of one decade only.
`rules` prints the rules on an A4 page, in French and English, with your deck's name as
the game's name: see [Rules of the game](#rules-of-the-game).

## Contents

- [Quick start](#quick-start)
- [Installation](#installation)
- [Configuration](#configuration)
- [Making cards](#making-cards), [decks and versions](#decks-and-versions)
- [Printing](#printing): [card backs](#card-backs), [smart cropping](#smart-cropping), [photo prints](#photo-prints), [rules of the game](#rules-of-the-game)
- [Player website](#player-website)
- [Keeping printed cards working](#keeping-printed-cards-working)
- [Running the player on a server](#running-the-player-on-a-server)
- [MariaDB instead of SQLite](#mariadb-instead-of-sqlite)
- [Privacy and security](#privacy-and-security)
- [Development](#development)

## Quick start

You need Linux and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv
fetches Python 3.12 and everything else. Nothing needs root.

Get the code (the green **Code** button, or `git clone` with its address). Then try it
with the made-up songs and pictures in `test-data/`:

```bash
cd hitstar-extended
uv sync
cp config.example.yaml config.yaml
```

Change these settings in `config.yaml`. In `base_url`, use your computer's address on
your Wi-Fi instead of `192.168.1.20` (`hostname -I` shows it):

```yaml
music_folders:
  - test-data/music
pictures_folder: test-data/pictures
pictures_by_year: false
base_url: http://192.168.1.20:8000
```

```bash
uv run hitstar-extended batch       # scan the music and print: output/default/batch/cards.pdf
uv run hitstar-extended-server      # the player, on port 8000
```

Open `output/default/batch/cards.pdf` and scan a QR code with a phone on the same Wi-Fi.
If the phone can't open the page, the computer's firewall may be blocking port 8000.

When you're ready for your own deck:

1. Delete the `data` and `output` folders. They hold the test deck.
2. Point `music_folders` and `pictures_folder` at your music and your photos.
3. Choose a `base_url` that will last. See
   [Keeping printed cards working](#keeping-printed-cards-working).

## Installation

```bash
uv sync                                 # makes .venv from uv.lock (Python 3.12, see .python-version)
cp config.example.yaml config.yaml      # then edit it
```

To convert Ogg songs, hitstar-extended uses the ffmpeg that comes with the imageio-ffmpeg
package (a 164 MB program inside `.venv`). You need no system packages, and no database
server unless you choose MariaDB.

Run the programs with `uv run hitstar-extended ...` and `uv run hitstar-extended-server ...`.
`.venv/bin/hitstar-extended`, `python -m hitstar_extended.builder` and
`python -m hitstar_extended.server` work too. Both programs read `config.yaml` from the
current folder; for another file, pass `--config FILE`.

## Configuration

`config.example.yaml` explains every setting. The ones you must set:

- `music_folders`: your music. Songs can be MP3, M4A (AAC), FLAC, Ogg Vorbis or Opus.
  Cards remember each song by its path inside the music folder, as they do pictures.
  So the folder can move: change `music_folders`, and every card plays again.
- `pictures_folder`: your photos, with **one subfolder per year** (`1985`, `2000`, ...).
  Folders inside a year's folder (`2016/London`) count too. Photos without years? Set
  `pictures_by_year: false`: then any photo in the folder, also in folders inside it, can
  go on any card.
- `base_url`: the public address of the player, for example `https://cards.example.com`.
  It is printed into every QR code, so choose it before you print and never change it.
  See [Keeping printed cards working](#keeping-printed-cards-working).
- `card_w_cm`, `card_h_cm`, `page` (`A4`, `Letter` or `grid`), `rows`, `cols`,
  `margin_mm`, `spacing_mm`, `duplex`: the print layout.
- `output_dir`: where print runs go (default `output`).
- `deck`: the deck that commands use when they name none (default `default`). The first
  scan makes it.

Relative paths count from the config file's folder, and `~` is your home folder.

Every setting can also come from an environment variable `HITSTAR_EXTENDED_<NAME>`, for
example `HITSTAR_EXTENDED_PAGE=Letter`. `HITSTAR_EXTENDED_MUSIC_FOLDERS` takes several
folders separated by `:`, and the two exclude settings take patterns separated by `,`.

A misspelled setting is an error, and so is a grid that doesn't fit on the page.

## Making cards

The usual step is `batch`: scan the music folders and print the cards of the new songs.

```bash
uv run hitstar-extended batch                          # scan music_folders, print the new cards
uv run hitstar-extended batch --folder ~/Music/New     # scan this folder instead (repeatable)
uv run hitstar-extended batch --reprint-existing       # also print the cards these songs already have
```

**Only some songs of a big library.** Set `pick_songs: true`, and a song gets a card only
when you pick it:

```bash
uv run hitstar-extended batch --only 'Queen/*' --only '*Wind of Change*'   # by artist, album or title
uv run hitstar-extended batch --since 2026-12-24                           # by the day of the file
```

- `--only` patterns match the file's name or its path inside the music folder. Upper and
  lower case don't matter.
- `--since` goes by the file's date: songs you downloaded on that day or later.
- Without a pick, `scan` makes no cards. It only finds the songs again that you moved or
  renamed, so the music folder can be one you share with other programs.

You can also use `--only` and `--since` with `pick_songs: false`. They then count for that
one command only: the next plain `batch` makes cards for all the other songs.

The scan report lists every file it couldn't use, and why:

- tags missing or wrong (an artist, a title and a year from 1900 to next year are required);
- damaged files;
- audio formats browsers can't play;
- Ogg files that can't be converted for iPhones;
- files with the same audio as another file (one card is enough);
- possible duplicates: same artist and title, different audio. Both get a card, and you
  decide.

How cards are made:

- **Songs are recognised by their audio**, not by file name or tags. Moving, renaming or
  retagging a file never makes a second card: the card follows the file. If you change a
  song's tags later, the report says so, and the card keeps the text it was printed with.
- **The year** comes from the original release date when the file has one (`TDOR`,
  `ORIGINALDATE` and similar), and otherwise from the release date. So remasters get the
  year of the song.
- **Card numbers** are given in random order, so a number tells nothing about the year.
  The front shows only the QR code and the number.
- **Photos** come from the year's folder, spread as evenly as possible: each new card
  gets the least-used photo of its year. With `pictures_by_year: false`, the year
  doesn't matter: each new card gets the least-used photo of the whole folder.
- **Existing cards keep their photo**, so adding songs later never changes printed cards.
  After changing `pictures_by_year`, `scan --rebalance` gives every card its photo again.
- **A year without photos** gets a dark back with the text only, and the report lists
  those cards. With `picture_any_year_fallback: true` they borrow photos from other years
  instead. When photos for that year arrive later, the next scan gives those cards a
  photo and tells you to print them again.
- **A missing photo file** (a drive that isn't mounted, a folder not copied yet) is
  reported, and the card keeps it. `--replace-missing-pictures` gives such cards another
  photo; `--rebalance` gives every card its photo again from scratch.

Other commands (`--deck NAME` picks a deck; without it, commands use the deck that the
`deck` setting names, `default` unless you change it):

```bash
uv run hitstar-extended scan                   # make cards without printing
uv run hitstar-extended list                   # every card, skipped files, photo use
uv run hitstar-extended print                  # print the whole deck (the draft)
uv run hitstar-extended print --cards 3,7,12   # print some cards
uv run hitstar-extended reprint 17             # a lost card, identical (same QR code)
uv run hitstar-extended delete 17              # take a card out of the deck (restorable)
uv run hitstar-extended restore 17             # bring it back, same QR code
```

To replace a lost card, find it with `list`, which shows every card's number, year,
artist, title and photo. Then `reprint` its number.

**Adding songs and photos later.** Copy the new photos into `pictures_folder` first, then
the new songs into the music folder, and run `batch`. Each new card gets the least-used
photo, so new photos, used by no card yet, go on the new cards first. Cards you printed
keep their photos. `batch` prints only the new cards, into `batch/`; commit a version
afterwards to freeze the set.

The first scan makes the deck. After that, `scan` and `batch` never make one: a misspelt
`--deck` or an old name in the `deck` setting stops with an error instead of starting a
second deck with new QR codes.

`batch`, `print` and `reprint` also take `--test-sheet` (only the first sheet),
`--format pdf|jpg|both` and `--out-dir DIR` (instead of `output_dir` for this run).

### Decks and versions

A **deck** is a separate set of cards (party1, party2, ...), with its own numbers and QR
codes. The cards you work on are the deck's **draft**: `scan`, `delete`, `restore` and
photo changes edit the draft. A **version** is a frozen copy of the draft, for example
the set you printed. Committing a version only saves it in the database; it gets a
folder when you print it.

The decks share the music folders. A song can have a card in several decks, and when
its file moves, a `scan` for any deck finds it again for all of them.

```bash
uv run hitstar-extended deck create party                    # new empty deck
uv run hitstar-extended deck create party --picture-folder ~/PartyPictures
uv run hitstar-extended deck pictures party ~/Moved/PartyPictures   # its photos moved
uv run hitstar-extended deck pictures party                  # back to pictures_folder
uv run hitstar-extended deck create party2 --from party      # copy: same numbers, new QR codes
uv run hitstar-extended deck list
uv run hitstar-extended deck log party                       # what happened to the deck
uv run hitstar-extended deck rename party "Party 2026"       # and its print folder
uv run hitstar-extended deck delete "Party 2026" --yes       # for good
uv run hitstar-extended version commit                       # freeze the draft as v1, v2, ...
uv run hitstar-extended version commit --name summer         # ... and also call it "summer"
uv run hitstar-extended version rename v2 "Noël 2026"        # call v2 "Noël 2026" from now on
uv run hitstar-extended version list
uv run hitstar-extended version show v1
uv run hitstar-extended version rewind v1 --yes              # make v1 the draft again
uv run hitstar-extended version list party                   # the deck party, not the setting's
uv run hitstar-extended print --version v1                   # print a version as it was
uv run hitstar-extended reprint 17 --version v1              # one card exactly as in v1
```

The `version` commands and `deck log` take the deck's name first; leave it out for the
deck that the `deck` setting names.

Names may have up to 100 letters (accents and other alphabets too), digits, spaces and
`. _ - ' ’ & ( ) , ! +`. They start with a letter or a digit and don't end with a space
or a dot, because they name folders. Put a name with spaces in quotes on the command line.
A version name can't look like the automatic names `v1`, `v2`, ..., or be `draft`,
`batch`, `reprint` or `test-sheet`: those name other folders.

**Renaming** a deck or a version changes names only: the cards, their numbers and their
QR codes stay, so printed cards keep working. Its folder of prints is renamed too, with
the manifests in it. Renaming a version to its label (`version rename "Noël 2026" v2`)
takes its name away. After renaming the deck that the `deck` setting names, change the
setting too; until then, commands that name no deck stop with an error.

A card deleted from the draft still plays if a committed version has it, because that
version may be printed.

## Printing

Every print run writes one folder under `<output_dir>/<deck>/`:

| Command | Folder |
|---|---|
| `print` | `draft/` |
| `print --version v1` | `v1/` (or the version's name) |
| `batch` | `batch/` |
| `reprint ...`, `print --cards ...` | `reprint/` |
| any of them with `--test-sheet` | `test-sheet/` |
| `rules`, `rules --version v1` | `draft/`, `v1/`: the rules, see [Rules of the game](#rules-of-the-game) |

Each folder holds:

- `cards.pdf`: page 1 has the fronts of the first sheet, page 2 their backs, and so on;
- with `output_format: jpg` or `both`, also `page-01-front.jpg`, `page-02-back.jpg`, ...;
- `manifest.json`, which lists the cards and the print settings.

A new print run into the same folder replaces these files. Printing the same cards with
the same settings and photos gives the same files, byte for byte. A version keeps its
cards (songs, text, photos and QR codes), but the layout comes from the current settings.

1. **Print at 100% / "actual size"**, never "fit to page". Then the cards come out at
   exactly `card_w_cm` × `card_h_cm`. A thin grey line marks each card's edge: cut along it.
2. **Duplex.** Set the printer to print on both sides, turning the sheet over the same
   edge as `duplex` in the config (default `long-edge`). The backs are never mirror
   writing: each back is placed where its front ends up after the sheet is turned.
   - On a portrait page (A4 with the example settings), the backs swap left and right.
   - On a landscape page, they swap top and bottom. For example, with `page: grid` and 2
     columns of 8.5 cm cards, the page is 17 × 16.5 cm: wider than tall.
3. **Print a test sheet first** and hold it against a light. Each card's outline on the
   back should sit on the one on the front, and the back of "No. 1" should show the song
   that `list` gives for card 1.
   ```bash
   uv run hitstar-extended print --test-sheet
   ```
   - If the backs land behind the wrong cards or upside down, try the other edge in
     `duplex`. If that doesn't help, try it in the print dialog too: dialogs that turn
     landscape pages can mean the other edge than they say.
   - Without a duplex printer: print the odd pages, put the sheets back in turned over,
     print the even pages, and test the same way.
   - `duplex: none` is for printing fronts and backs on separate sheets.
4. `page: grid` with `margin_mm: 0` puts cards at the page edge, which most printers
   can't print. Use it only for borderless printing; otherwise keep a few mm of margin.

Printing refuses a `base_url` that phones can never open: localhost, and example
addresses such as `cards.example.com` from `config.example.yaml`.

The cards use the DejaVu Sans font, found on most Linux systems, and names with accents
print fine. Letters it lacks come from these fonts when they are installed (in
`/usr/share/fonts` or, without root, in `~/.local/share/fonts`):

- Chinese and Japanese: Droid Sans Fallback (package `fonts-droid-fallback`, installed on
  Linux Mint and Ubuntu).
- Korean: Nanum Gothic (package `fonts-nanum`, or copy `NanumGothic.ttf` into
  `~/.local/share/fonts`).

These letters print in regular weight, even in the bold artist line. Printing warns about
letters that no installed font has. Without DejaVu, the builder falls back to Helvetica,
which covers only Western European letters.

### Card backs

Both sides of a card carry its label, `No. 12 · 3A7`: the card's number and a code of
three letters. Fronts and backs that got mixed up find each other again: sort both piles
by number and check the code. The code also tells apart cards of two decks that share a
number. Apart from the QR code and the label, every front looks the same, so fronts give
nothing away.

The back shows the photo in a thin mat, beside or above a panel with the year, artist
and title. The text never covers the photo. The panel takes the room the photo doesn't
need: a tall photo sits beside the answer, and a wide one above it, on cards of any size
and shape.

The back takes its colours from the photo: a deep shade of its main colour for the panel
and the mat, and a light tint for the year (grey for a black-and-white photo). The mat
keeps the photos of neighbouring cards apart when they are printed edge to edge, and a
cut a little off the line still looks even. Printing warns about photos too small for
their place (under 150 dpi): they print blurry.

### Smart cropping

A photo rarely has the shape of its place on the card, so some of it is cut off. With
`picture_crop: center` (the default), the middle stays, which can cut through people.

With `picture_crop: smart`, the builder looks for the people first and keeps them whole.
It uses two detectors from the [OpenCV Zoo](https://github.com/opencv/opencv_zoo): YuNet
for faces (MIT license), and YOLOX-S for whole people, also those turned away (Apache 2.0
license). When not everyone fits, it leaves someone out rather than cut through them;
bigger, nearer people count more.

- **Private**: the detectors run on your computer, and the photos never leave it. The
  first print with `smart` downloads the two model files (36 MB) into `cache_dir/models`
  and checks their SHA-256.
- **Speed**: the first print looks at each photo for about half a second, so about 3
  minutes for 300 photos. What it finds is kept in `cache_dir/people`, by the photo's
  content. Later prints are quick and crop the same, even when photos are renamed or
  moved.
- **When it crops a photo badly**: crop the photo yourself to the part you want, save it
  under the same name and print the card again.

### Photo prints

A photo lab can print the cards. For example, four 7.5 × 5 cm cards fit on each 10 × 15
cm print:

```yaml
card_w_cm: 7.5
card_h_cm: 5
page: grid
rows: 2
cols: 2
margin_mm: 0
spacing_mm: 0
corner_radius_mm: 0
output_format: jpg
picture_crop: smart
```

Order the `page-NN-front.jpg` and `page-NN-back.jpg` files as borderless 10 × 15 prints.

Labs print "10 × 15" on 10.2 × 15.2 cm paper (4 × 6 inches) and enlarge to fill it, so up
to a millimetre or so is cut off at the edges. The mat round the photos and the margin
round the text leave room for that.

Photo paper is printed on one side only, so:

- **Glue** each back print onto the back of its front print, turned over the long edge
  (`duplex: long-edge`, the default). The top left card's back is the bottom left card on
  the back print. Line up the edges of the two prints, let the glue dry, then cut along
  the grey lines on the fronts.
- Or set `duplex: none`, cut fronts and backs apart, and glue each front to the back with
  the same label.

### Rules of the game

`rules` makes the rules of the game as one A4 page per language, French and English,
ready to print and to keep with the cards:

```bash
uv run hitstar-extended rules --version v1           # <output_dir>/<deck>/v1/rules-fr.pdf and rules-en.pdf
uv run hitstar-extended rules                        # the draft's: <output_dir>/<deck>/draft/
uv run hitstar-extended rules --version v1 --lang en # English only
```

The deck's name is the game's title. Below it the page says how many cards the version
has, from which years, and how many songs come from each decade. It names no song.
Printing the cards again leaves the rules in place. After renaming the deck or the
version, make the rules again: they show the old name.

<p align="center">
  <img src="docs/images/rules-en.jpg" width="380" alt="The rules page: a purple and orange header with the game's name and a vinyl record, the number of cards, the years and the version, coloured boxes for what you need, setup, your turn, winning and variations, and a bar chart of songs per decade">
</p>

## Player website

```bash
uv run hitstar-extended-server                            # listens on 0.0.0.0:8000
uv run hitstar-extended-server --host 127.0.0.1 --port 8000
```

It answers only these addresses; everything else is 404:

- `GET /c/<code>`: the player page. It shows "Card N", the play/pause button, a progress
  bar and **Reveal**.
- `GET /c/<code>/audio`: the song, with its tags (title, artist, cover art) removed, so
  nothing in the file gives the song away. Ogg Vorbis and Opus songs come as M4A (AAC).
  Seeking works.
- `POST /c/<code>/reveal`: the year, artist and title, and the card's photo. The page
  fetches them only when the player taps Reveal.

Before Reveal, the phone's lock screen shows "Music card N", not the song.

**Phones.** MP3, M4A (AAC) and FLAC play on iPhone and Android as they are. iPhones play
Ogg Vorbis and Opus only from iOS 18.4 on, so those songs reach the phones as M4A (AAC,
192 kbit/s).

The scan converts new Ogg songs into `cache_dir` in advance, so no phone waits. It uses
all processor cores, at about 6 seconds per 4-minute song and core. If a converted copy
is missing, for example after you deleted the cache, the player converts the song when
its card is first played; the page shows "Loading…" meanwhile.

## Keeping printed cards working

A QR code holds `<base_url>/c/<code>`, where the code is a random string the database
knows. A printed card keeps working as long as:

1. **`base_url` still reaches the server.** Use a domain you control and never change it.
   If you must change it, keep the old domain forwarding `/c/...` to the new one (an HTTP
   redirect), or every printed card stops working.
2. **The server has the same database.** It maps codes to cards. Back it up: copy
   `cards.db` while no scan or print is running; for MariaDB, use `mariadb-dump`.
3. **The music is in `music_folders`.** Cards remember each song by its path inside the
   music folder (for example `ABBA/Gold/Dancing Queen.m4a`), so the whole folder can
   move: change `music_folders`.
   - If you move or rename songs inside it, run `scan` again, for any deck: the cards of
     every deck follow the files.
   - `scan` and `list` show the cards whose song file is missing: they can't play.
4. **The photos are in `pictures_folder`.** Cards remember their photo relative to that
   folder (for example `2000/IMG_2041.jpg`). Without it, Reveal shows the text only.

The cache folder (`cache_dir`) holds nothing you need to keep.

## Running the player on a server

You make and print the cards on your computer; a server on the internet only plays them.
These steps are for Debian or Ubuntu with nginx. Run them as your normal user, not as
root. The program goes into `/opt/hitstar-extended`, its data into
`/var/opt/hitstar-extended`.

**1. Install, once.**

```bash
sudo apt install -y git rsync nginx certbot python3-certbot-nginx
curl -LsSf https://astral.sh/uv/install.sh | sh        # then log out and in again
sudo mkdir -p /opt/hitstar-extended /var/opt/hitstar-extended
sudo chown "$USER": /opt/hitstar-extended /var/opt/hitstar-extended
mkdir -p /var/opt/hitstar-extended/music /var/opt/hitstar-extended/pictures /var/opt/hitstar-extended/data
git clone <this repository's address> /opt/hitstar-extended
cd /opt/hitstar-extended
uv sync --locked --no-dev
```

**2. Settings,** in `/opt/hitstar-extended/config.yaml` (git ignores it). The server
doesn't print, so it needs only these. Keep `base_url` exactly as on your computer.

```yaml
music_folders:
  - /var/opt/hitstar-extended/music
pictures_folder: /var/opt/hitstar-extended/pictures
db_path: /var/opt/hitstar-extended/data/cards.db
base_url: https://cards.example.com
```

**3. Copy the deck,** from your computer to the server (here `SERVER`). Do it the first
time and after every change to the deck. Copy the music first and the database last, so
new cards find their songs.

```bash
rsync -a ~/Music/ SERVER:/var/opt/hitstar-extended/music/
rsync -a --delete ~/Pictures/ SERVER:/var/opt/hitstar-extended/pictures/
rsync -a data/cards.db SERVER:/var/opt/hitstar-extended/data/
ssh SERVER 'cd /opt/hitstar-extended && .venv/bin/hitstar-extended list | tail -n 1'
```

- The last line should say "Every card's song file is there: all cards can play."
- The music folder on the server may hold other music too, with the same folders inside
  it as yours (`Artist/Album/song.m4a`). In that case, don't add `--delete` to the music
  line: it would delete that music.
- The player reads the database on every request, so it needs no restart.
- Make and change cards only on your computer. Each copy replaces the database on the
  server. Don't run `scan` there: without `pick_songs`, it would make cards for all the
  music there.
- A deck made with `--picture-folder` remembers that folder's full path. If its photos
  are somewhere else on the server, run `.venv/bin/hitstar-extended deck pictures DECK
  FOLDER` there after each copy.

**4. The service.** The `Protect…` lines let the player read everything but write only
to `/var/opt/hitstar-extended`. It writes only its cache, `data/cache`: copies of the
songs it has played.

```bash
sudo tee /etc/systemd/system/hitstar-extended.service >/dev/null <<EOF
[Unit]
Description=hitstar-extended player
After=network.target

[Service]
User=$USER
WorkingDirectory=/opt/hitstar-extended
ExecStart=/opt/hitstar-extended/.venv/bin/hitstar-extended-server --host 127.0.0.1 --port 8000
Restart=on-failure
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/var/opt/hitstar-extended
PrivateTmp=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now hitstar-extended
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/c/test   # 404: it runs
```

**5. HTTPS with nginx and Let's Encrypt.** Point your domain at the server, and open
ports 80 and 443 (`sudo ufw allow 'Nginx Full'` if ufw is active). certbot adds HTTPS
and the redirect from http, and renews the certificate by itself.

```bash
sudo tee /etc/nginx/sites-available/hitstar-extended >/dev/null <<'EOF'
server {
    listen 80;
    listen [::]:80;
    server_name cards.example.com;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF
sudo ln -s /etc/nginx/sites-available/hitstar-extended /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx --redirect -d cards.example.com
```

With Caddy instead of nginx, this Caddyfile is enough, and Caddy gets the certificate itself:

```
cards.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

**6. Updates.**

```bash
cd /opt/hitstar-extended && git pull && uv sync --locked --no-dev && sudo systemctl restart hitstar-extended
```

The log: `journalctl -u hitstar-extended`.

**Sharing a database.** With MariaDB, the builder and the server can share one database
instead of copying `cards.db`. Each of them finds the songs in its own `music_folders`.

## MariaDB instead of SQLite

Create an empty database with `utf8mb4` and a user for it, then set in `config.yaml`:

```yaml
db_backend: mariadb
db_socket: /run/mysqld/mysqld.sock   # or db_host and db_port
db_user: cards
db_password: secret
db_name: hitstar_extended
```

The tables are created on first use. The driver (PyMySQL) comes with `uv sync`.

## Privacy and security

- **Your photos and songs stay with you,** on your computer and your server. Smart
  cropping runs on your computer. The only download it makes is its two model files,
  once.
- **Cards can't be guessed.** Each QR code holds a random code of 128 bits. The player
  answers only the three addresses of a card; everything else is 404.
- **The player page asks search engines not to index it,** sends no referrer, and loads
  nothing from other sites. Its Content Security Policy enforces that.
- **The builder has no web pages.** It is a command line on your computer. Don't make the
  database or the config file reachable from the web.
- **Anyone with a card can play its song.** Use music you may play to your guests, and
  don't post photos of the QR codes online.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Development

```bash
uv sync                                              # includes pytest, Playwright and Ruff
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/playwright-browsers \
    uv run playwright install --only-shell chromium  # browser for the player tests
scripts/fetch-mariadb.sh                             # optional: MariaDB for the MariaDB tests
uv run pytest
uv run ruff check                                    # lint
```

- `scripts/fetch-mariadb.sh` downloads Ubuntu 24.04's MariaDB server packages with
  `apt-get download` and unpacks them into `.tools/mariadb`. It needs no root and installs
  nothing.
- The tests start that MariaDB on a socket in `.tools/mariadb`, give each test a fresh
  database, and stop it at the end. Without it the MariaDB tests are skipped; every
  database test also runs on SQLite.
- The player tests start the server, drive Chromium at phone size, save screenshots in
  `.proof/` and stop the server.
- The smart cropping tests need its model files. The first run downloads them into
  `.tools/cache/models` (36 MB), and skips those tests when it can't.
- The tests only read `test-data/`. Its songs and pictures are made up.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to propose changes, and
[CHANGELOG.md](CHANGELOG.md) for what changed in each release.

## Acknowledgements

- Smart cropping uses [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)
  and [YOLOX](https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_yolox)
  from the OpenCV Zoo.
- Built with [FastAPI](https://fastapi.tiangolo.com), [mutagen](https://github.com/quodlibet/mutagen),
  [Pillow](https://python-pillow.org), [ReportLab](https://www.reportlab.com/opensource/),
  [qrcode](https://github.com/lincolnloop/python-qrcode),
  [pypdfium2](https://github.com/pypdfium2-team/pypdfium2), [OpenCV](https://opencv.org)
  and [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg).

## License

[MIT](LICENSE).

hitstar-extended is an independent project. It is not affiliated with or endorsed by any
game publisher or music service.
