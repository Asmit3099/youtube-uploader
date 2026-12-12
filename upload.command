#!/bin/bash
# Mac/Linux: double-click (Mac) or run ./upload.command to pick a folder and upload.
cd "$(dirname "$0")"
python3 youtube_upload.py "$@"
read -p "Press Enter to close..."
