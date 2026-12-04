#!/usr/bin/env bash
set -e
nuitka --onefile --assume-yes-for-downloads --output-dir=dist --output-filename=mote daemon.py
