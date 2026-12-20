#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}/mobile"
for runtime in /opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3 ; do
  if [[ -x "$runtime" ]] && "$runtime" -IBS -c 'import sys;sys.exit(sys.version_info[:2] not in ((3,13),(3,14)))'; then
    exec "$runtime" -IBS -c 'import sys;sys.path.insert(0,".");from install4c import main;main()' "$@"
  fi
done
echo "请在 Apple 芯片 Mac 上使用 Python 3.13 或 3.14。"
exit 1
