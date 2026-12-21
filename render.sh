#!/bin/bash
set -eu
mkdir -p .build "$1"
xcrun swiftc -parse-as-library Sources/Board.swift Sources/Forecast.swift Sources/Currency.swift Sources/Names.swift Sources/Render.swift -o .build/render
directory="$HOME/Library/Application Support/UsageBoard/Menu"
.build/render "$1" "$directory" < "$directory/summary.json"
