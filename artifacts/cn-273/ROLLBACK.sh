#!/bin/sh
# Только для копии кандидата: сверить её, затем восстановить исходные байты.
set -eu
[ "$#" -eq 1 ] || { echo "usage: $0 <candidate-tree-or-planning_history.py>" >&2; exit 64; }
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -f "$1" ] && [ ! -L "$1" ]; then
    cmp -s "$1" "$here/modified/continuum_next/planning_history.py" || exit 65
    cp "$here/original/continuum_next/planning_history.py" "$1"
    cmp "$1" "$here/original/continuum_next/planning_history.py"
else
    [ -d "$1/continuum_next" ] || exit 66
    cd -- "$1"
    cmp -s continuum_next/planning_history.py "$here/modified/continuum_next/planning_history.py" || exit 65
    git -c core.autocrlf=false apply --reverse --check "$here/source.patch"
    git -c core.autocrlf=false apply --reverse "$here/source.patch"
    cmp continuum_next/planning_history.py "$here/original/continuum_next/planning_history.py"
fi
