#!/usr/bin/env bash
# Download the pinned upstream sources needed to build and package the board application.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$root/external/include/nlohmann"
cd "$root/external"

checkout() { # directory, repository, commit, path
  if [ ! -d "$1/.git" ]; then git clone --quiet --filter=blob:none --no-checkout "$2" "$1"; fi
  git -C "$1" sparse-checkout set "$4"
  git -C "$1" checkout --quiet "$3"
  echo "$1 at $3"
}
checkout Luckfox-Pico-docs https://github.com/LuckfoxTECH/Luckfox-Pico-docs fbf6a2bc22ebe02125205cfbae431e5e15267dcf Code/luckfox_pico_rkmpi_example
checkout rknn_model_zoo https://github.com/airockchip/rknn_model_zoo 837db8e992815ff8647eadb709f07067f4bc3a71 examples/yolov5/model
checkout luckfox-pico https://github.com/LuckfoxTECH/luckfox-pico e79fd219757ebe534a31a4c566138b053af8ce3b tools/linux/toolchain

curl --fail --silent --show-error --location https://github.com/nlohmann/json/releases/download/v3.11.3/json.hpp --output include/nlohmann/json.hpp
verify() { # sha256, file
  if command -v sha256sum >/dev/null; then echo "$1  $2" | sha256sum -c -; else echo "$1  $2" | shasum -a 256 -c -; fi
}
verify 9bea4c8066ef4a1c206b2be5a36302f8926f7fdc6087af5d20b417d0cf103ea6 include/nlohmann/json.hpp
verify 675525b778ab460157e073e6386f707c2527b310ccd4934114c02322a81a989b Luckfox-Pico-docs/Code/luckfox_pico_rkmpi_example/lib/uclibc/librknnmrt.so
verify fb4914d123d97c440cd127ef0e98d4bdc68cd88e2683657528928b4a34014e16 rknn_model_zoo/examples/yolov5/model/bus.jpg
