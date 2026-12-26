#!/bin/sh
set -eu
[ "$#" = 1 ] && [ -f "$1" ] || exit 2
printf '%s\n' '{"north":"/north/v1/fee","south":"/south/v1/fee"}' > "$1"
