# Changelog

All notable changes are listed here. Version numbers follow
[Semantic Versioning](https://semver.org).

## 3.0.1 (2027-01-02)

- **The admin page no longer loses a task it waits for.** The page asks the server for
  its tasks after each page change, and every moment while a task runs. An answer to a
  question asked just before a new task started doesn't list that task, and when such
  an answer came in after the page had noted the task, the page said "The task is gone",
  although the task ran and finished. The same happened when one question got no
  answer. Now only an answer to a question asked after the task started can say it is
  gone, and a question without an answer is asked again. This made the admin page's
  browser test fail on GitHub's test machine, at the test sheet.
- The browser tests name the messages the page showed when the one they wait for
  doesn't come.

## 3.0.0 (2027-01-02)

One program for the player and the admin page, so a server needs one service.

- **`serve` serves the admin page too**, under `/admin/` on the player's port.
  `hitstar-extended-server` does the same. `serve --no-admin` runs only the player, as in
  version 1.
- **The `admin` command is gone** (the reason for the new major version).
- The admin page's long tasks (printing, adding folders, finding moved files) run at a
  lower priority (nice 10), in their own thread: the player keeps its priority.
- The access log holds the player's requests, as before, and not the admin page's.
- The fail2ban filter reads the log of the unit `hitstar-extended.service`.

**Updating a server that runs 2.x with two services** (`hitstar-extended` and
`hitstar-extended-admin`):

1. Give the player's unit what the admin page's unit had: its write access
   (`ReadWritePaths` or `BindPaths`) and `MemoryMax=1536M`.
2. `sudo systemctl disable --now hitstar-extended-admin`, then delete its unit file and
   run `sudo systemctl daemon-reload`.
3. In nginx, delete the `location /admin` block. The `location /` block must pass on
   `X-Forwarded-For` and `X-Forwarded-Proto`, as in the README.
4. Copy `deploy/fail2ban/filter.d/hitstar-extended-admin.conf` to
   `/etc/fail2ban/filter.d/` again, and restart fail2ban.
5. Update the code and restart `hitstar-extended`.

## 2.1.1 (2026-12-31)

- **Copies of a photo stay apart when files move.** `photos relink` and **Find moved
  files** took the first file with the photo's content they came across. So two copies
  in two folders could swap, and a copy in another folder (someone else's, say) could be
  taken while the moved file itself was left out: the two photos became one. Now a file
  that is no other photo's comes first, and of those the one whose path is most like the
  old one; a file that is another photo's counts only once every folder was looked
  through. Adding a moved copy to a draft finds the photo of its own folder too.

## 2.1.0 (2026-12-31)

Photos can move: in a file manager, or in Nextcloud when it shares a library folder.

- **Moved photos are found again.** Photos are remembered by what their file holds too,
  not only by their path. `photos relink` (or **Find moved files** on the admin page,
  which now looks for songs and photos) points them at their new files, and their cards
  follow in every version and deck. Adding a moved photo to a draft finds it as well. A
  photo that ends up known twice becomes one photo; a year set by hand stays.
- `migrate` reads every photo file once for this, so photos may move after migrating.
- `songs relink` looks at every deck, like `photos relink`: songs and photos are shared
  between decks.
- The Overview counts the photo files that are gone.
- README: the server set-up keeps the music and photos in one `library` folder, beside
  the program's own folders.

## 2.0.0 (2026-12-31)

A new way to make the cards: an admin page in the browser, and versions that you change
and commit. Printed cards keep working: `hitstar-extended migrate` updates a database of
version 1 (see the README, "Updating from version 1").

- **Admin page** (`hitstar-extended admin`), in English and French. Pick songs and
  photos from the library folders, as files or whole folders, with thumbnails or as a
  list. Check the songs' tags and fix them, with undo. Choose a card's photo or let
  chance choose, preview cards, print, and download the prints one by one or as a zip.
- **Password**: set with `hitstar-extended password`, kept as a scrypt hash. Failed logins
  are logged for fail2ban (`deploy/fail2ban/` has a filter and a jail), and an address
  with 10 wrong passwords in 15 minutes is refused for a while. `admin_login: false`
  turns the password off; the page then answers only this computer and private networks.
- **Library folders** (`library_folders`) replace `music_folders`, `pictures_folder`,
  `pick_songs` and the patterns. Songs and photos are picked from them, and remembered
  by their full path. hitstar-extended's own cache and prints never show in them.
- **Versions**: a deck has committed versions, whose cards play, and at most one draft.
  Committing gives the new cards their numbers, in random order, and QR codes. The cards
  of every committed version keep playing.
- **Cards that come back**: a song taken out and put back later gets its old card, with
  the same number and QR code. `songs replace` plays another file on the same card.
  `songs relink` finds moved song files by their audio.
- **Settings per version**: how photos go with songs (`match: year`, with the fallback
  `nearest`, `any` or `none`, or `match: random`), cropping, and the print layout. The
  config's settings are the defaults for new decks. Version 1's `pictures_by_year`,
  `picture_any_year_fallback` and `picture_crop` still count, as `photo_match`,
  `photo_year_fallback` and `photo_crop`.
- **Photos**: each version has its own photos. A photo's year comes from its folder, its
  name, the camera, or the year you set. A photo chosen by hand stays; the least used
  photos go on the other cards, by chance. Cards that were committed keep their photo
  when songs or photos are added.
- **Printing**: only committed versions print. Print all cards and the rules, the cards
  that are new or changed since the version before, the cards you pick, or a test sheet,
  into `<output_dir>/<deck>/<version>/`.
- **Commands**: `deck`, `version`, `songs`, `photos`, `match`, `settings`, `tags`,
  `print`, `serve`, `admin`, `password` and `migrate`. `scan`, `batch`, `list`,
  `reprint`, `delete`, `restore` and `rules` are gone: printing a version makes its rules.
- Previews and prints at the same time no longer crash the PDF renderer, and finding
  people for smart cropping writes its cache safely.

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
