#!/bin/zsh
set -eu
cd "${0:A:h}/mobile"
python_bin=/opt/homebrew/bin/python3
[[ -x "$python_bin" ]] || python_bin=/usr/bin/python3
exec "$python_bin" -I -B -S -c 'import sys; sys.path.insert(0, "."); from rehearsal import main; main()' "$@"
