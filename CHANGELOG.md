# Changelog

All notable changes are listed here. Version numbers follow
[Semantic Versioning](https://semver.org).

## 1.1.1 (2026-12-26)

- **Decks share the songs**: a `scan` for one deck also finds the songs of the other
  decks again when their files have moved. Before, the other decks' cards stayed silent
  until a scan for each of them.
- A new card for a song that another deck already plays no longer switches that song to
  the new card's file. Deleting that copy afterwards silences no card.
- With `pick_songs`, the scan report counts the songs that have no card *in this deck*.
  Songs whose cards are all in other decks count too.

## 1.1.0 (2026-12-21)

- **Picking songs from a big library**: `scan` and `batch` take `--only PATTERN` (by
  artist, album or title) and `--since DATE` (by the day of the file).
- **New setting `pick_songs`**: with `true`, a song gets a card only when you pick it with
  `--only`, `--since` or `--folder`. A `scan` without a pick finds moved songs again and
  makes no cards. The default is `false`: every song gets a card, as before.
- **Patterns** for songs and photos ignore upper and lower case. They match a file's name
  or its path inside the folder, and its full path only when they start with `/`. Before,
  `--exclude '*Music*'` also matched everything in a folder called `Music`.

## 1.0.0 (2026-12-18)

The first public release.

- **Card builder** (`hitstar-extended`): scans tagged music (MP3, M4A, FLAC, Ogg Vorbis,
  Opus), recognises songs by their audio, and makes one card per song, with a random
  number and a random QR code.
  - The year comes from the original release date when the file has one.
  - The scan report lists every file it skipped, and why.
- **Card backs** with your photos: from the song's year or from anywhere in the photo
  folder, spread evenly over the deck.
  - The colours come from the photo.
  - Optional smart cropping keeps people whole. It uses YuNet and YOLOX-S, run on your
    computer.
- **Printing** to a PDF and JPG pages: A4, Letter, or a page sized to the card grid.
  - Duplex placement without mirror writing, test sheets, and photo-lab prints.
  - The card's number and a three-letter code on both sides.
  - The `output_dir` setting chooses where print runs go.
- **Decks and versions**: several decks; versions that freeze a printed set; deleting and
  restoring cards; identical reprints of lost cards.
  - Names may have spaces and accents. Renaming a deck or a version renames its print
    folder too, and never changes a QR code.
  - The `deck` setting names the deck that commands use when they name none.
- **Rules of the game** (`rules`): one A4 page in French and one in English. The deck's
  name is the game's title, and the page shows the version's number of cards, its years
  and a chart of songs per decade.
- **Player website** (`hitstar-extended-server`): play and pause, seeking, and Reveal.
  - Songs are served without their tags.
  - Ogg songs reach iPhones as M4A.
  - Strict security headers.
- **Songs and photos are remembered by their path inside their folders**, so both can move
  to another computer.
- **Databases**: SQLite, or MariaDB.
