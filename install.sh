#!/bin/sh
# Installs Local Coder for the current user on Linux or Mac. Run again to update.
set -e
from=$(cd "$(dirname "$0")" && pwd)
to="$HOME/.local/share/local-coder"
if [ "$1" = "--uninstall" ]; then
    rm -rf "$to" "$HOME/.local/bin/local-coder" "$HOME/.local/share/applications/local-coder.desktop"
    echo "Removed. Settings and the 3D studio are still in $HOME/.local-coder"
    exit 0
fi
command -v python3 >/dev/null || { echo "Install Python 3.9 or newer first."; exit 1; }
command -v ollama >/dev/null || echo "Note: install Ollama too, from https://ollama.com/download"
mkdir -p "$to" "$HOME/.local/bin" "$HOME/Local Coder"
[ "$from" = "$to" ] || cp -R "$from"/. "$to"/
printf '#!/bin/sh\nexec python3 "%s/coder.py" "$@"\n' "$to" > "$HOME/.local/bin/local-coder"
chmod +x "$HOME/.local/bin/local-coder"
if [ "$(uname)" = "Linux" ]; then
    mkdir -p "$HOME/.local/share/applications"
    printf '[Desktop Entry]\nType=Application\nName=Local Coder\nExec="%s" "%s" --window\nIcon=utilities-terminal\nTerminal=true\nCategories=Development;\n' \
        "$HOME/.local/bin/local-coder" "$HOME/Local Coder" > "$HOME/.local/share/applications/local-coder.desktop"
fi
echo "Installed. Start it from your menu, or with: $HOME/.local/bin/local-coder \"$HOME/Local Coder\""
echo "For 3D models, physics and landscapes, run once: $HOME/.local/bin/local-coder --install-studio"
