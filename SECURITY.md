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

The player website (`hitstar-extended-server`) is the part that faces the internet: the
card page, its audio and Reveal. Examples of serious problems there:

- reading songs, photos or other files that don't belong to a card;
- finding or guessing card codes;
- running code in the player's page.

The builder (`hitstar-extended`) is a command line that the deck's owner runs on their own
computer, with their own files. The database and `config.yaml` are meant to stay private.
