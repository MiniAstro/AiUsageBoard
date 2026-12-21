#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .build
xcrun swiftc -D BETA -D BETA_TEST -parse-as-library Sources/{Board,Forecast,Currency,Names}.swift Beta/{Inputs,Collector,Checks}.swift -o .build/native-check
TZ=Asia/Seoul .build/native-check
