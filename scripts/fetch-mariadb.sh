#!/bin/sh
# Unpack a throwaway MariaDB server into .tools/mariadb for the MariaDB tests.
# Needs no root: apt-get only downloads the Ubuntu 24.04 packages, dpkg -x unpacks them.
# The tests start the server on a socket in .tools/mariadb and stop it again.
set -eu
cd "$(dirname "$0")/.."
dest=.tools/mariadb
mkdir -p "$dest/debs"
(cd "$dest/debs" && apt-get download mariadb-server-core mariadb-client-core)
rm -rf "$dest/root"
for deb in "$dest"/debs/*.deb; do
    dpkg -x "$deb" "$dest/root"
done
"$dest/root/usr/sbin/mariadbd" --version
