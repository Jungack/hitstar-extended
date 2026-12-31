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
- **An admin page in your browser,** in English and French, behind a password. Pick
  songs and photos from your folders as in a file manager, with thumbnails or as a list.
  Check the songs' tags and fix them. See each card before you print it, and download
  the prints.
- **Decks and versions.** A deck is a game with its own cards. You change its draft,
  then commit the draft as the deck's next version (v1, v2 … or a name such as
  "Christmas"), and its new cards get their numbers and QR codes. The cards of every
  version keep playing, so the set you printed last year still works.
- **Your photos on the back.** Each card gets one of the version's photos: one from the
  song's year, or any photo, spread evenly over the deck by chance. Choose a card's
  photo yourself where you like, and see a preview. The card takes its colours from its
  photo, and the text never covers the photo.
- **Smart cropping.** Optionally, the cards keep the faces and people in each photo
  whole. This runs on your computer.
- **Print at home or at a photo lab.** You get a PDF for a duplex printer (A4, Letter or
  a page sized to your cards), or JPG pages for a photo lab, such as four cards on one
  borderless 10 × 15 cm print. Print a whole version, only its new and changed cards, or
  the cards you pick.
- **No spoilers.** Until someone taps Reveal, the player shows only a play button. The
  song file has its tags removed, and the phone's lock screen says "Music card 12".
- **Cards that last.** Both sides carry the card's number and a three-letter code, so
  fronts and backs that got mixed up find each other again. A song taken out of a deck
  and put back later gets its old card back, with the same number and QR code.
- **Songs are recognised by their audio,** not by file name or tags: a copy of a song is
  the same song, and a song whose file moved is found again.
- **Easy to host.** Two small Python web apps, the player and the admin page, with
  SQLite by default or MariaDB.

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
Printing a version also prints the rules on an A4 page, in French and English, with your
deck's name as the game's name: see [Rules of the game](#rules-of-the-game).

## Contents

- [Quick start](#quick-start)
- [Installation](#installation)
- [Configuration](#configuration)
- [The admin page](#the-admin-page)
- [Decks, versions and cards](#decks-versions-and-cards)
- [Command line](#command-line)
- [Printing](#printing): [card backs](#card-backs), [smart cropping](#smart-cropping), [photo prints](#photo-prints), [rules of the game](#rules-of-the-game)
- [Player website](#player-website)
- [Keeping printed cards working](#keeping-printed-cards-working)
- [Running on a server](#running-on-a-server), [protecting the admin page](#protecting-the-admin-page)
- [Updating from version 1](#updating-from-version-1)
- [MariaDB instead of SQLite](#mariadb-instead-of-sqlite)
- [Privacy and security](#privacy-and-security)
- [Development](#development)

## Quick start

You need Linux and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv
fetches Python 3.12 and everything else. Nothing needs root.

Get the code (the green **Code** button, or `git clone` with its address). Then try it
with the made-up songs and pictures in `test-data/`. Work on a copy of them, because the
admin page can write tags into song files:

```bash
cd hitstar-extended
uv sync
cp -r test-data ~/hitstar-try
cp config.example.yaml config.yaml
```

Change these two settings in `config.yaml`. In `base_url`, use your computer's address
on your Wi-Fi instead of `192.168.1.20` (`hostname -I` shows it):

```yaml
library_folders:
  - ~/hitstar-try
base_url: http://192.168.1.20:8000
```

Choose a password for the admin page (at least 10 characters), and start the page:

```bash
uv run hitstar-extended password
uv run hitstar-extended admin          # then open http://127.0.0.1:8001/admin/
```

On the admin page:

1. Create a deck, for example *Test*, and open its draft.
2. **Songs** → **Add from the library** → open the `hitstar-try` folder → **Add all** on
   the `music` folder → **OK**.
3. **Photos** → **Add from the library** → open the `hitstar-try` folder → **Add all** on
   the `pictures` folder → **OK**.
4. **Overview** lists what to fix before committing. One test song has no year: click
   **Edit tags** on its line and type a year. This writes the year into the file.
5. **Cards & photos** shows which photo goes on which card. **Preview** shows a card as
   it will print.
6. **Overview** → **Commit**. The cards get their numbers and QR codes.
7. **Prints** → **Test sheet** or **All cards and the rules**. Then open `cards.pdf`, or
   download everything as a zip.

To play, start the player in another terminal, and scan a QR code with a phone on the
same Wi-Fi. If the phone can't open the page, the computer's firewall may be blocking
port 8000.

```bash
uv run hitstar-extended serve          # the player, on port 8000
```

The same with commands instead of the admin page:

```bash
uv run hitstar-extended deck create Test
uv run hitstar-extended songs add ~/hitstar-try/music
uv run hitstar-extended photos add ~/hitstar-try/pictures
uv run hitstar-extended version show            # what to fix before committing
uv run hitstar-extended tags set ~/hitstar-try/music/Singles/"Unknown Garage Band - Demo Take 3.mp3" --year 1999
uv run hitstar-extended version commit
uv run hitstar-extended print --test-sheet      # output/Test/v1/test-sheet/cards.pdf
```

When you're ready for your own deck:

1. Delete the `data` and `output` folders. They hold the test deck and the password:
   set the password again.
2. Point `library_folders` at the folders with your music and your photos.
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

Run the program with `uv run hitstar-extended COMMAND`; `.venv/bin/hitstar-extended`
works too. It reads `config.yaml` from the current folder; for another file, pass
`--config FILE` before the command. `hitstar-extended-server` still starts the player,
as in version 1.

## Configuration

`config.example.yaml` explains every setting. The ones you must set:

- `library_folders`: the folders the admin page shows. Songs and photos are picked from
  them, and from nowhere else. Songs can be MP3, M4A (AAC), FLAC, Ogg Vorbis or Opus;
  photos JPEG, PNG, WebP, GIF, BMP or TIFF. Other files don't show, nor do hidden ones
  (names starting with a dot), nor hitstar-extended's own `cache_dir` and `output_dir`.
  The admin page can't change this list: only the config file or the environment can.
- `base_url`: the public address of the player, for example `https://cards.example.com`.
  It is printed into every QR code, so choose it before you print and never change it.
  See [Keeping printed cards working](#keeping-printed-cards-working).

Others you may want:

- `db_path` (default `data/cards.db`) and `output_dir` (default `output`): the database,
  and where prints go.
- `admin_login`: `true` (the default) asks for the password that
  `hitstar-extended password` sets. With `false`, the admin page asks for none, and then
  answers only this computer and private networks (your home network, a VPN): never
  addresses on the internet, even behind a proxy.
- `deck`: the deck that commands use when they name none. Without it, they use the only
  deck there is.
- `photo_match`, `photo_year_fallback`, `photo_crop` and the print layout (`card_w_cm`,
  `card_h_cm`, `page`, `rows`, `cols`, `margin_mm`, `spacing_mm`, `duplex` …): the
  settings that new decks start with. Each version has its own copy, which you change
  on the admin page.

Relative paths count from the config file's folder, and `~` is your home folder.

Every setting can also come from an environment variable `HITSTAR_EXTENDED_<NAME>`, for
example `HITSTAR_EXTENDED_BASE_URL=https://cards.example.com`.
`HITSTAR_EXTENDED_LIBRARY_FOLDERS` takes several folders separated by `:`.

A misspelt setting is an error, and so is a grid that doesn't fit on the page.

## The admin page

```bash
uv run hitstar-extended admin                            # http://127.0.0.1:8001/admin/
uv run hitstar-extended admin --host 0.0.0.0 --port 8001 # reachable from other computers
```

<p align="center">
  <img src="docs/images/admin-cards.jpg" width="820" alt="The admin page: a draft's cards, each with its photo, its year, artist and title, badges such as new or chosen by hand, and the buttons Preview and Choose photo">
</p>

It is the same in English and French: **EN** and **FR** at the top switch.

- **Decks**: every deck, with its latest version and its draft. Create a deck here.
- **A deck**: its versions and its history. Start a new draft, from the latest version
  or from an older one. Rename or delete the deck.
- **Tag changes**: every change the page made to a song file's tags, with **Undo**.

A version has six tabs. A committed version shows the same tabs, but only prints.

- **Overview**: how many cards are new, changed or back since the version before, what
  to fix before committing, and the **Commit** button. A draft can also be discarded.
- **Songs**: the songs in this version, with their tags. Play a song, fix its tags (✎),
  take songs out, or play another file for a card (⇄, for a better copy of the same
  song). **Add from the library** browses the library folders: tick songs or folders,
  or **Add all** for a whole folder. Each song shows its tags, and whether the version
  has it already.
- **Photos**: the same for photos, with thumbnails or as a list (**View**: the list is
  lighter for big folders on a slow connection). Set a photo's year here when no folder
  name, file name or camera date gives it.
- **Cards & photos**: which photo goes on which card. **Choose photo** picks one
  yourself: chance doesn't change it any more (**Let chance choose** gives it back).
  **Draw photos again** lets chance choose again for every other card. **Preview**
  shows both sides of a card as it will print.
- **Settings**: how photos go with songs, and how the cards are printed.
- **Prints**: print the whole version and its rules, only the cards that are new or
  changed since the version before, the cards you tick, or a test sheet. Download the
  files one by one, or each print run as a zip.

Adding folders and printing can take a while: they run as tasks, shown at the bottom of
the page, and you can stop them. Several pages can be open at once: changes to a version
happen one at a time.

## Decks, versions and cards

A **deck** is a game: its own cards, with their own numbers and QR codes. Make one per
family, per party or per decade. The decks share the library: a song can be in several
decks, with a different card in each.

A deck has **versions**:

- **Committed versions** (v1, v2 …, optionally with a name such as "Christmas 2026")
  never change. Their cards play.
- **At most one draft**: the next version, saved as it changes. Its new cards have no
  number or QR code yet: they get them when you commit the draft, in random order, so
  that a number tells nothing about the song. Nothing in a draft plays.
- A new draft starts as a copy of the latest version (or of an older one you choose),
  with its songs, photos, settings and the photos on its cards.

What happens to cards:

- **A card plays as long as a committed version has it.** Taking a song out of the next
  version doesn't silence the cards already printed. Reveal shows the card as the newest
  committed version that has it shows it.
- **A song put back gets its old card back**, with the same number and QR code. The
  admin page marks it *back*, with the version it was last in.
- **Another file for the same card**: ⇄ on the Songs tab (or `songs replace`) plays a
  better copy of a song on the same card. A song is known by its audio: adding a second
  copy of a song adds nothing.
- **Changed** cards: the year, artist, title or photo differs from the version before,
  or a setting that changes how cards look (crop, card size, corners, QR code). Print
  them again: **Prints** → **New and changed cards**.
- **The text on a card** comes from the song's tags when the draft gets the song, and
  stays as committed. Fix tags before committing; a later draft takes the new tags,
  and those cards count as changed.
- **The year** comes from the original release date when the file has one (`TDOR`,
  `ORIGINALDATE` and similar), and otherwise from the release date. So remasters get
  the year of the song.
- A draft can't be committed while a song has no artist, title or year (from 1900 to
  next year), or while a song file is missing or no longer has the same audio.

**Which photo goes on which card.** Each version has a pool of photos: the ones you
added. With `match: year`, a card gets a photo of its song's year when the pool has one,
otherwise one by `year_fallback`: from the nearest year, any photo, or none (the back
shows the text only). With `match: random`, any photo. Among the photos a card may have,
the least used one wins, and chance picks among those, so the photos spread evenly.

- A photo's year comes from (first that has one): the year you set on the admin page or
  with `photos year`; the nearest folder whose name starts with a year (`1985/…`,
  `1985 Holidays/…`); a date in the file name (`IMG_20120714_…`); the date the camera
  saved in the photo.
- **Cards that were committed keep their photo** as long as the settings allow it, so
  adding songs or photos doesn't make you print them again. Cards that were never
  committed are evened out when photos join.
- **A photo you choose** stays whatever the settings, until you take it out of the pool.
- A song put back gets the photo it had, if the pool still has it.

## Command line

Everything the admin page does, as commands. `-d DECK` names a deck; without it,
commands use the `deck` setting, or the only deck there is. A version is `v1`, `1` or
its name. Paths may be files or folders, inside the library folders.

```bash
uv run hitstar-extended deck list                        # decks and their versions
uv run hitstar-extended deck create Party                # a new deck, with an empty draft
uv run hitstar-extended deck rename -d Party "Party 2026"
uv run hitstar-extended deck delete -d "Party 2026" --yes
uv run hitstar-extended deck log -d Party                # what happened to the deck

uv run hitstar-extended version list
uv run hitstar-extended version show [V] [--cards] [--photos]   # default: the draft
uv run hitstar-extended version new [--from V]           # a draft: copy of the latest version
uv run hitstar-extended version commit [--name "Christmas 2026"]
uv run hitstar-extended version discard --yes            # delete the draft
uv run hitstar-extended version rename v2 "Christmas 2026"   # without a name: back to v2

uv run hitstar-extended songs add PATH...                # files, or every song in folders
uv run hitstar-extended songs remove PATH... | --card N
uv run hitstar-extended songs replace CARD FILE          # card number, or the file of its song
uv run hitstar-extended songs relink [FOLDER...]         # find song files that moved
uv run hitstar-extended photos add PATH...
uv run hitstar-extended photos remove PATH...
uv run hitstar-extended photos relink [FOLDER...]        # find photo files that moved
uv run hitstar-extended photos year PATH... --year 1999  # or --year auto
uv run hitstar-extended match set CARD PHOTO             # choose a card's photo
uv run hitstar-extended match auto CARD                  # let chance choose it again
uv run hitstar-extended match shuffle                    # chance again for the others
uv run hitstar-extended settings                         # show the draft's settings
uv run hitstar-extended settings match=random crop=smart # change them

uv run hitstar-extended tags show FILE...
uv run hitstar-extended tags set FILE --artist ABBA --title "Waterloo" --year 1974
uv run hitstar-extended tags history
uv run hitstar-extended tags undo EDIT                   # its number in 'tags history'

uv run hitstar-extended print [V]                        # default: the latest version
uv run hitstar-extended print [V] --changes              # new and changed cards only
uv run hitstar-extended print [V] --cards 3,7,12
uv run hitstar-extended print [V] --test-sheet

uv run hitstar-extended serve [--host 0.0.0.0] [--port 8000]   # the player
uv run hitstar-extended admin [--host 127.0.0.1] [--port 8001] # the admin page
uv run hitstar-extended password                         # set the admin password
uv run hitstar-extended migrate [--check]                # update a version 1 database
```

`tags set` takes `--artist`, `--title`, `--album` and `--year` (from 1900 to next
year); `--album ""` removes the album. Every change is saved with the old tags, so
`tags undo` (or **Undo** on the admin page) writes them back. The cards of drafts take
the new tags at once; committed versions keep the text they were committed with.

`songs relink` and `photos relink` look through folders (default: the library folders)
for the files of every deck that are missing: songs by their audio, photos by what the
file holds. Each one found counts at once for its cards in every version and every deck.
Use them after moving or renaming music or photos. They read only files that can be the
one: for photos, files of the right size. When a photo has copies, a copy that is no other
photo's comes first, and of those the one in the most alike place (same file name, then
folder names): two copies in two folders each go back to their own.

Names of decks and versions may have up to 100 letters (accents and other alphabets
too), digits, spaces and `. _ - ' ’ & ( ) , ! +`. They start with a letter or a digit
and don't end with a space or a dot, because they name folders. A version name can't
look like the automatic names `v1`, `v2` …, or be `draft`, `changes`, `selection`,
`test-sheet`, `batch` or `reprint`: those name other folders of prints.

**Renaming** a deck or a version changes names only: the cards, their numbers and their
QR codes stay, and its folder of prints is renamed too.

## Printing

Only committed versions print: a draft's new cards get their QR codes when it is
committed. Every print run writes one folder:

| Print | Folder |
|---|---|
| all cards and the rules | `<output_dir>/<deck>/<version>/` |
| new and changed cards | `<output_dir>/<deck>/<version>/changes/` |
| selected cards | `<output_dir>/<deck>/<version>/selection/` |
| test sheet | `<output_dir>/<deck>/<version>/test-sheet/` |

`<version>` is the version's name if it has one, or `v1`, `v2` …. Each folder holds:

- `cards.pdf`: page 1 has the fronts of the first sheet, page 2 their backs, and so on;
- with `output_format: jpg` or `both`, also `page-01-front.jpg`, `page-02-back.jpg`, ...;
- `manifest.json`, which lists the cards and the print settings;
- for all cards, also `rules-fr.pdf` and `rules-en.pdf`.

A new print run into the same folder replaces these files. Printing the same cards with
the same settings and photos gives the same files, byte for byte.

1. **Print at 100% / "actual size"**, never "fit to page". Then the cards come out at
   exactly `card_w_cm` × `card_h_cm`. A thin grey line marks each card's edge: cut along it.
2. **Duplex.** Set the printer to print on both sides, turning the sheet over the same
   edge as the `duplex` setting (default `long-edge`). The backs are never mirror
   writing: each back is placed where its front ends up after the sheet is turned.
   - On a portrait page (A4 with the default settings), the backs swap left and right.
   - On a landscape page, they swap top and bottom. For example, with `page: grid` and 2
     columns of 8.5 cm cards, the page is 17 × 16.5 cm: wider than tall.
3. **Print a test sheet first** and hold it against a light. Each card's outline on the
   back should sit on the one on the front, and the back of "No. 1" should show the song
   that the admin page shows for card 1.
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
letters that no installed font has. Without DejaVu, printing falls back to Helvetica,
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
`crop: center` (the default), the middle stays, which can cut through people.

With `crop: smart`, printing looks for the people first and keeps them whole. It uses
two detectors from the [OpenCV Zoo](https://github.com/opencv/opencv_zoo): YuNet for
faces (MIT license), and YOLOX-S for whole people, also those turned away (Apache 2.0
license). When not everyone fits, it leaves someone out rather than cut through them;
bigger, nearer people count more.

- **Private**: the detectors run on your computer, and the photos never leave it. The
  first print with `smart` downloads the two model files (36 MB) into `cache_dir/models`
  and checks their SHA-256.
- **Speed**: the first print looks at each photo for about half a second, so about 3
  minutes for 300 photos (more on a small server). What it finds is kept in
  `cache_dir/people`, by the photo's content. Later prints are quick and crop the same,
  even when photos are renamed or moved.
- **When it crops a photo badly**: crop the photo yourself to the part you want, save it
  under the same name and print the card again, or choose another photo for the card.

### Photo prints

A photo lab can print the cards. For example, four 7.5 × 5 cm cards fit on each 10 × 15
cm print. Set these on the admin page (**Settings**), or as defaults for new decks in
`config.yaml`:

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
photo_crop: smart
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

Printing all cards of a version also makes the rules of the game: one A4 page per
language, `rules-fr.pdf` and `rules-en.pdf`, ready to print and to keep with the cards.

The deck's name is the game's title. Below it the page says how many cards the version
has, from which years, and how many songs come from each decade. It names no song.
After renaming the deck or the version, print again: the rules show the old name.

<p align="center">
  <img src="docs/images/rules-en.jpg" width="380" alt="The rules page: a purple and orange header with the game's name and a vinyl record, the number of cards, the years and the version, coloured boxes for what you need, setup, your turn, winning and variations, and a bar chart of songs per decade">
</p>

## Player website

```bash
uv run hitstar-extended serve                            # listens on 0.0.0.0:8000
uv run hitstar-extended serve --host 127.0.0.1 --port 8000
```

It answers only these addresses; everything else is 404:

- `GET /c/<code>`: the player page. It shows "Card N", the play/pause button, a progress
  bar and **Reveal**.
- `GET /c/<code>/audio`: the song, with its tags (title, artist, cover art) removed, so
  nothing in the file gives the song away. Ogg Vorbis and Opus songs come as M4A (AAC).
  Seeking works.
- `POST /c/<code>/reveal`: the year, artist and title, and the card's photo. The page
  fetches them only when the player taps Reveal.

Before Reveal, the phone's lock screen shows "Music card N", not the song. The player
only reads: the database, the songs and the photos. It writes only its cache.

**Phones.** MP3, M4A (AAC) and FLAC play on iPhone and Android as they are. iPhones play
Ogg Vorbis and Opus only from iOS 18.4 on, so those songs reach the phones as M4A (AAC,
192 kbit/s). The player converts such a song the first time its card is played (about
6 seconds for a 4-minute song; the page shows "Loading…" meanwhile), and keeps the copy
in `cache_dir` for the next time.

## Keeping printed cards working

A QR code holds `<base_url>/c/<code>`, where the code is a random string the database
knows. A printed card keeps working as long as:

1. **`base_url` still reaches the server.** Use a domain you control and never change it.
   If you must change it, keep the old domain forwarding `/c/...` to the new one (an HTTP
   redirect), or every printed card stops working.
2. **The server has the same database.** It maps codes to cards. Back it up: copy
   `cards.db` while nothing changes it; for MariaDB, use `mariadb-dump`.
3. **The song and photo files can be found.** Cards remember each song and photo by its
   full path, and by what the file holds. After moving or renaming files (in a file
   manager, or in Nextcloud for a library folder it shares), run `songs relink` and
   `photos relink`, or **Find moved files** on the admin page's Overview. Adding a moved
   photo to a draft finds it too. The Overview lists the cards whose song file is
   missing (they can't play) and the photo files that are gone (Reveal and prints show
   the text only).

The cache folder (`cache_dir`) holds nothing you need to keep.

## Running on a server

You can run everything on one server: the player for the phones, and the admin page
behind a password, both behind nginx with HTTPS. These steps are for Debian or Ubuntu.
Run them as your normal user, not as root. The program goes into `/opt/hitstar-extended`,
its data into `/var/opt/hitstar-extended`.

**1. Install, once.**

```bash
sudo apt install -y git nginx certbot python3-certbot-nginx
curl -LsSf https://astral.sh/uv/install.sh | sh        # then log out and in again
sudo mkdir -p /opt/hitstar-extended /var/opt/hitstar-extended
sudo chown "$USER": /opt/hitstar-extended /var/opt/hitstar-extended
mkdir -p /var/opt/hitstar-extended/library
git clone <this repository's address> /opt/hitstar-extended
cd /opt/hitstar-extended
uv sync --locked --no-dev
```

**2. Settings,** in `/opt/hitstar-extended/config.yaml` (git ignores it):

```yaml
library_folders:
  - /var/opt/hitstar-extended/library
db_path: /var/opt/hitstar-extended/data/cards.db
output_dir: /var/opt/hitstar-extended/output
base_url: https://cards.example.com
```

Put your music and photos into `library`, in any folders you like (with `rsync`, a
folder Nextcloud shares …), or list folders that already hold them. The program's own
folders (`data`, `output`) stay beside it. Then choose the admin page's password:

```bash
cd /opt/hitstar-extended && .venv/bin/hitstar-extended password
```

**3. The services.** Two of them: the player, which only reads (it writes only its cache
in `data/`), and the admin page, which also writes the database, the prints and the tags
of song files. The `Protect…` lines let each one write nowhere else. If your library
folders are outside `/var/opt/hitstar-extended`, add them to the admin page's
`ReadWritePaths`; keep the unit's name, `hitstar-extended-admin`, which fail2ban looks
for.

```bash
sudo tee /etc/systemd/system/hitstar-extended.service >/dev/null <<EOF
[Unit]
Description=hitstar-extended player
After=network.target

[Service]
User=$USER
WorkingDirectory=/opt/hitstar-extended
ExecStart=/opt/hitstar-extended/.venv/bin/hitstar-extended serve --host 127.0.0.1 --port 8000
Restart=on-failure
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/var/opt/hitstar-extended/data
PrivateTmp=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
sudo tee /etc/systemd/system/hitstar-extended-admin.service >/dev/null <<EOF
[Unit]
Description=hitstar-extended admin page
After=network.target

[Service]
User=$USER
WorkingDirectory=/opt/hitstar-extended
ExecStart=/opt/hitstar-extended/.venv/bin/hitstar-extended admin --host 127.0.0.1 --port 8001
Restart=on-failure
Nice=10
MemoryMax=1536M
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/var/opt/hitstar-extended
PrivateTmp=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now hitstar-extended hitstar-extended-admin
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/c/test   # 404: the player runs
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8001/admin/   # 200: the admin page runs
```

**4. HTTPS with nginx and Let's Encrypt.** Point your domain at the server, and open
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
    location /admin {
        proxy_pass http://127.0.0.1:8001;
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

The admin page is then at `https://cards.example.com/admin/`. It trusts the
`X-Forwarded-For` and `X-Forwarded-Proto` headers only from a proxy on the same
computer: it logs failed logins with the browser's address, and its login cookie is sent
over HTTPS only.

With Caddy instead of nginx, this Caddyfile is enough, and Caddy gets the certificate
itself:

```
cards.example.com {
    reverse_proxy /admin* 127.0.0.1:8001
    reverse_proxy 127.0.0.1:8000
}
```

**5. Updates.**

```bash
cd /opt/hitstar-extended && git pull && uv sync --locked --no-dev && sudo systemctl restart hitstar-extended hitstar-extended-admin
```

The logs: `journalctl -u hitstar-extended -u hitstar-extended-admin`.

### Protecting the admin page

Whoever logs in to the admin page can change decks and write tags into song files, so:

- **The password** is kept as a scrypt hash, never as text. A login lasts 14 days after
  its last use. `hitstar-extended password` sets a new one and logs everyone out.
- **Wrong passwords** are logged as `login failed from <address>`. An address with 10
  wrong passwords in 15 minutes gets no answer to its passwords until those are older.
- **The page** sends its cookie only to `/admin`, only over HTTPS when the page is
  served over HTTPS, and never to other sites; changes need a header that other sites'
  pages can't send. It loads nothing from other sites (Content Security Policy).
- **Files**: the page shows, plays and adds only files in the library folders.

**fail2ban** goes further: after 5 wrong passwords in 10 minutes, the address can't
reach the server's web sites for an hour. That is every site nginx serves on ports 80
and 443, the player too, and for everyone who shares that address, such as your home
network. The files in [`deploy/fail2ban/`](deploy/fail2ban/) set this up; it reads the
admin page's log in the systemd journal.

```bash
sudo apt install -y fail2ban python3-systemd nftables
sudo cp /opt/hitstar-extended/deploy/fail2ban/filter.d/hitstar-extended-admin.conf /etc/fail2ban/filter.d/
sudo cp /opt/hitstar-extended/deploy/fail2ban/jail.d/hitstar-extended-admin.local /etc/fail2ban/jail.d/
sudo nano /etc/fail2ban/jail.d/hitstar-extended-admin.local     # ignoreip: add your VPN or home network
sudo systemctl restart fail2ban
sudo fail2ban-client status hitstar-extended-admin
```

- **Check it**: type a wrong password on the admin page. `journalctl -u
  hitstar-extended-admin` shows `login failed from` with your address (not `127.0.0.1`:
  that would mean the proxy doesn't pass it on), and the status above counts it.
- **Unban an address**: `sudo fail2ban-client set hitstar-extended-admin unbanip
  ADDRESS`. Banned addresses show in the status.
- **Debian 12**: if fail2ban doesn't start and its log says "Have not found any log file
  for sshd jail", the ssh jail that Debian turns on looks for `/var/log/auth.log`, which
  Debian 12 doesn't keep. Debian 13 reads the journal instead; do the same with
  `/etc/fail2ban/jail.d/defaults-debian.local`:
  ```ini
  [DEFAULT]
  banaction = nftables
  banaction_allports = nftables[type=allports]

  [sshd]
  backend = systemd
  journalmatch = _SYSTEMD_UNIT=ssh.service + _COMM=sshd
  ```

**Without a password.** With `admin_login: false`, the admin page asks for no password,
and answers only this computer and private networks (your home network, a VPN): it
refuses addresses on the internet, even behind nginx. To use it from elsewhere without
a password, reach the server first, for example through an SSH tunnel:
`ssh -L 8001:127.0.0.1:8001 SERVER`, then open `http://127.0.0.1:8001/admin/`.

## Updating from version 1

Version 2 keeps every printed card working, but its database is laid out differently.
`migrate` brings a database of version 1 up to date, once:

1. **Back it up**: copy `cards.db` (with MariaDB, `mariadb-dump` the database). `migrate`
   also keeps a copy next to it, `cards.db.before-2.0`.
2. **Update the code**: `git pull && uv sync --locked`. Stop the player while you update:
   the new player can't read the old database.
3. **Keep the settings of version 1 as they are** for now: `music_folders`,
   `pictures_folder` and `picture_excludes` say where version 1 found the songs and
   photos.
4. **See what would happen**: `uv run hitstar-extended migrate --check` lists the decks
   and versions, and the song and photo files it can't find (their cards keep their QR
   codes; they can't play until the files are back).
5. **Migrate**: `uv run hitstar-extended migrate`.
6. **Add `library_folders`**: the folders of your music and photos. `music_folders` and
   `pictures_folder` aren't needed after this. To keep the files somewhere else (in a
   folder Nextcloud shares, for example), move them now, then run `songs relink` and
   `photos relink`: the cards follow.
7. Set the admin page's password, and start the player and the admin page.

What it does:

- Decks keep their names, versions their labels (v1, v2 …), names and dates, and cards
  their numbers, QR codes, text and photos.
- Songs and photos are now remembered by their full path, and by what the file holds
  (every photo file is read once for this), so they can move afterwards.
- A version's photos are the photos in its deck's pictures folder, as in version 1, and
  every photo its cards show.
- Version 1's draft: when it has the same cards as the latest version, it is left out.
  When it has cards that no version has (made by `scan` or `batch`, maybe printed: they
  play), it is committed as the next version, so that they keep playing. Otherwise it
  becomes the deck's draft.
- `pictures_by_year`, `picture_any_year_fallback` and `picture_crop` still count, as
  `photo_match`, `photo_year_fallback` and `photo_crop` (the settings for new decks);
  `pick_songs` and `music_excludes` aren't used any more.

The commands of version 1 (`scan`, `batch`, `list`, `reprint`, `delete`, `restore`,
`rules`) are gone. Instead you add songs and photos to a draft, commit it, and print a
committed version, its changes, or the cards you pick.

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
- **The admin page** asks for a password, and shows only the library folders. See
  [Protecting the admin page](#protecting-the-admin-page). Don't make the database, the
  password file or the config file reachable from the web.
- **Anyone with a card can play its song.** Use music you may play to your guests, and
  don't post photos of the QR codes online.

To report a security problem, see [SECURITY.md](SECURITY.md).

## Development

```bash
uv sync                                              # includes pytest, Playwright and Ruff
PLAYWRIGHT_BROWSERS_PATH=$PWD/.venv/playwright-browsers \
    uv run playwright install --only-shell chromium  # browser for the page tests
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
- The player and admin page tests start the servers, drive Chromium at computer and
  phone size, save screenshots in `.proof/` and stop the servers.
- The smart cropping tests need its model files. The first run downloads them into
  `.tools/cache/models` (36 MB), and skips those tests when it can't.
- The tests only read `test-data/`. Its songs and pictures are made up.

The code: `cli.py` (commands) and `admin.py` with `admin_ui/` (the admin page) use
`decks.py` (decks, versions, cards), `matching.py` (photos on cards), `songs.py`,
`photos.py`, `tags.py` and `files.py` (the library folders); `prints.py` and
`printing.py` print; `server.py` is the player; `migrate.py` updates version 1
databases.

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
