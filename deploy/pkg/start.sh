#!/usr/bin/env bash
# Foreground start for panel hosts (set this as the startup command, or just use: python -m lannerbot.main)
cd "$(dirname "$0")"
exec python -m lannerbot.main
