#!/usr/bin/env bash
#
# Usage: build.sh <tt.py> <apps folder> <platform> <apps> <output folder>
# Description: Builds apps for one platform with "tt app build" and copies their packages to the output folder.
#     The apps are comma separated folder names. Paths are relative to the current folder.
#     The first app is built alone, as it installs the SDK and the container image of a cross-compiled platform.
#     The others are built in parallel, one per processor. The output of each app is shown when all are done.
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
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

# Writes the output of the app to $logs/<app>.log, and creates $logs/<app>.failed when it fails
build_app() {
    local app=$1
    local start=$SECONDS
    if (cd "$apps_dir/$app" && python "$tt" app build -a "$platform" && cp build/*.app "$output/") > "$logs/$app.log" 2>&1; then
        echo "$app: built in $((SECONDS - start))s"
    else
        touch "$logs/$app.failed"
        echo "$app: failed after $((SECONDS - start))s"
    fi
}
export -f build_app
export tt apps_dir platform output logs

app_list=(${apps//,/ })
jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
echo "Building ${#app_list[@]} apps for $platform, $jobs at a time"
build_app "${app_list[0]}"
if [ ${#app_list[@]} -gt 1 ]; then
    printf '%s\n' "${app_list[@]:1}" | xargs -P "$jobs" -I {} bash -c 'build_app "$1"' _ {}
fi

failed=()
for app in "${app_list[@]}"; do
    echo "::group::$app ($platform)"
    cat "$logs/$app.log"
    echo "::endgroup::"
    if [ -e "$logs/$app.failed" ]; then
        echo "::error::Building $app for $platform failed"
        failed+=("$app")
    fi
done

if [ ${#failed[@]} -gt 0 ]; then
    echo "Failed for $platform: ${failed[*]}"
    exit 1
fi
