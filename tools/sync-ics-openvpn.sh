#!/usr/bin/env bash
# Keep the viranet engine on the official OpenVPN for Android (schwabe/ics-openvpn) release.
#   tools/sync-ics-openvpn.sh            -> report current base, latest upstream release and submodule versions
#   tools/sync-ics-openvpn.sh --apply    -> apply upstream changes <current tag>..<latest tag> to android/ (3-way),
#                                           move the openvpn/openssl/... submodules to the commits of the new tag
# viranet code lives only in android/main/src/skeleton/{java/ir,assets,res/drawable*,res/xml} and a few marked
# blocks of android/main/build.gradle.kts, so upstream patches apply cleanly; conflicts are left as merge markers.
# Afterwards: run ./gradlew :main:testSkeletonOvpn23DebugUnitTest, build both flavors, test on a phone, open a PR.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
. <(grep -E '^(repo|tag|commit)=' android/UPSTREAM)
latest=$(git ls-remote --tags --refs "$repo" 'v0.7.*' | awk -F/ '{print $3}' | sort -V | tail -1)
echo "base: $tag ($commit)   latest upstream release: $latest"
git submodule status | sed 's/^/  /'
[ "${1:-}" = "--apply" ] || exit 0
[ "$latest" = "$tag" ] && { echo "already on the latest release"; exit 0; }
git diff --quiet && git diff --cached --quiet || { echo "working tree not clean"; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
git clone -q --filter=blob:none --no-checkout "$repo" "$T/u"
newc=$(git -C "$T/u" rev-list -n1 "$latest")
# 1) source changes between the two releases, applied under android/ with a 3-way merge
git -C "$T/u" diff --binary "$commit" "$newc" -- . ':!.gitmodules' ':!main/src/main/cpp/*' > "$T/up.patch" || true
git -C "$T/u" diff "$commit" "$newc" --submodule=short -- main/src/main/cpp | grep -E '^\+Subproject' || true
git apply -3 --directory=android "$T/up.patch" || echo "!! conflicts: resolve the files marked above"
# 2) submodule pointers = exactly what the upstream release uses
git -C "$T/u" ls-tree "$newc" main/src/main/cpp/ | while read -r mode type sha path; do
  [ "$type" = commit ] || continue
  git update-index --cacheinfo "160000,$sha,android/$path"; echo "submodule android/$path -> $sha"
done
git submodule update --init --recursive android/main/src/main/cpp
sed -i "s/^tag=.*/tag=$latest/; s/^commit=.*/commit=$newc/" android/UPSTREAM
echo "done: review 'git status', keep versionCode/versionName of viranet in main/build.gradle.kts, run the tests."
