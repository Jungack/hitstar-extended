# Security policy

## Reporting a vulnerability

Please don't open a public issue. Report the problem privately on GitHub: open the
repository's **Security** tab and choose **Report a vulnerability**. Describe what an
attacker could do, and the steps that show it.

This is a hobby project, maintained in spare time. Reports are answered as soon as
possible.

## Supported versions

Only the latest release gets fixes.

## What matters most

Two parts face the internet, both served by one program (`hitstar-extended serve`).

The player website: the card page, its audio and Reveal. Examples of serious problems
there:

- reading songs, photos or other files that don't belong to a card;
- finding or guessing card codes;
- running code in the player's page;
- changing anything through the player's addresses: they only read, though the program
  may write for the admin page.

The admin page under `/admin/`, behind a password. Examples of serious problems there:

- getting in without the password, or guessing it faster than the login allows;
- making a logged-in browser change something from another site's page;
- listing, reading, playing or changing files outside the library folders;
- running code in the admin page, for example through a song's tags or a file's name;
- reaching the page without a password (`admin_login: false`) from the internet.

The database, the password file and `config.yaml` are meant to stay private.
