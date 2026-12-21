#!/bin/sh
# Starts the nightly batch locally with the jar the build left in APP/BATCH/target.
exec java -jar "$(dirname "$0")/../APP/BATCH/target/ledger-batch-1.0.0.jar" "$@"
