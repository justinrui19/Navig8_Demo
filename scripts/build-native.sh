#!/usr/bin/env bash
# Cross-compile the board application on x86_64 Linux or WSL 2, then run the host tests.
set -euo pipefail
task_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
task_build="${NAVIG8_BUILD_ROOT:-$task_root/build/cmake}"
export LUCKFOX_SDK_PATH="${LUCKFOX_SDK_PATH:-$task_root/external/luckfox-pico}"
mkdir -p "$task_build/sdk-libs"
vendor_lib="$task_root/external/Luckfox-Pico-docs/Code/luckfox_pico_rkmpi_example/lib/uclibc"
# Git checkouts on Windows materialize upstream symlinks as text files.
# Resolve those in the Linux build directory without editing the checkout.
for lib in "$vendor_lib"/*.so* "$vendor_lib"/*.a; do
 name="$(basename -- "$lib")"
 if [ "$name" = librockchip_mpp.so ] || [ "$name" = librockchip_mpp.so.1 ]; then
  ln -sf "$vendor_lib/librockchip_mpp.so.0" "$task_build/sdk-libs/$name"
 else
  ln -sf "$lib" "$task_build/sdk-libs/$name"
 fi
done
cmake -S "$task_root/native" -B "$task_build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_TOOLCHAIN_FILE="$task_root/native/toolchain.cmake" -DVENDOR_LIB_DIR="$task_build/sdk-libs"
cmake --build "$task_build" -j 2
mkdir -p "$task_root/build/native"
cp "$task_build/navig8" "$task_root/build/native/navig8"
cp "$task_build/rknn-probe" "$task_root/build/native/rknn-probe"
cp "$task_build/policy-tests" "$task_root/build/native/policy-tests"
cmake -S "$task_root/native" -B "${task_build}-host" -DCMAKE_BUILD_TYPE=Release
cmake --build "${task_build}-host" -j 2
ctest --test-dir "${task_build}-host" --output-on-failure
