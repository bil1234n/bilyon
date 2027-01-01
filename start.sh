#!/usr/bin/env sh
# Bilyon on your own computer: database, demo data and server. See backend/start.py.
set -e
cd "$(dirname "$0")/backend"
PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "The first time, this downloads uv (astral.sh), which fetches Python and everything else Bilyon needs (about 150 MB)."
  printf "Go on? [y/N] "; read -r yes; [ "$yes" = y ] || [ "$yes" = Y ] || exit 1
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
exec uv run --no-project --python 3.12 --with-requirements requirements.lock --with "pixeltable-pgserver==0.7.2" python start.py "$@"
