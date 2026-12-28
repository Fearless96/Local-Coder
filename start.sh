#!/bin/sh
# Usage: ./start.sh [project folder]
exec python3 "$(dirname "$0")/coder.py" "$@"
