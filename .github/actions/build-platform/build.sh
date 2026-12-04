#!/usr/bin/env bash
#
# Usage: build.sh <tt.py> <apps folder> <platform> <apps> <output folder>
# Description: Builds apps for one platform with "tt app build" and copies their packages to the output folder.
#     The apps are comma separated folder names. Paths are relative to the current folder.
#     A failed app doesn't stop the others: the failures are listed at the end, and the exit code is 1 when there are any.
#

# No "set -u": bash 3.2 of macOS treats an empty array as unset

root=$(pwd)
tt="$root/$1"
apps_dir="$root/$2"
platform=$3
apps=$4
mkdir -p "$5"
output=$(cd "$5" && pwd)

failed=()
for app in ${apps//,/ }; do
    echo "::group::$app ($platform)"
    if (cd "$apps_dir/$app" && python "$tt" app build -a "$platform" && cp build/*.app "$output/"); then
        echo "::endgroup::"
    else
        echo "::endgroup::"
        echo "::error::Building $app for $platform failed"
        failed+=("$app")
    fi
done

if [ ${#failed[@]} -gt 0 ]; then
    echo "Failed for $platform: ${failed[*]}"
    exit 1
fi
