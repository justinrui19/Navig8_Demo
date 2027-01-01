# Setup

The recorded demo needs only the steps in the [README](../README.md). This page covers running on the device.

All commands are run from the `navig8` folder. `python` means the Python in `.venv`.

## 1. Connect the board

1. Install [Android Platform Tools](https://developer.android.com/tools/releases/platform-tools) and make sure `adb` is on your `PATH`. You can instead set `NAVIG8_ADB` to its location.
2. Insert the microSD card. The board must mount it at `/mnt/sdcard` with at least 132 MiB free.
3. Connect the board's USB-C port with a data cable.
4. Check the connection:

```bash
adb devices
adb shell cat /proc/device-tree/model
```

The second command should print `Luckfox Pico Max`. If several ADB devices are attached, set `NAVIG8_SERIAL` to the board's serial number.

## 2. Check the model

The compiled network is `model/model.rknn`. Confirm that it matches its recorded checksum:

```bash
cd model && shasum -a 256 -c SHA256SUMS && cd ..
```

Packaging stops if the file is missing or different.

## 3. Build the board application

Building needs x86_64 Linux, or WSL 2 on Windows, with `git`, `curl`, `cmake`, `make` and `g++`.

```bash
bash scripts/fetch-dependencies.sh
bash scripts/build-native.sh
```

The first command downloads the pinned Luckfox compiler, vendor libraries and headers into `external/` (about 560 MB). The second cross-compiles the application to `build/native/` and runs the C++ tests on the host.

## 4. Install and run

```bash
python scripts/deploy-board.py
python run.py --live
```

`deploy-board.py` packages the application, copies it to the SD card, verifies every checksum on the board, and starts it. The previous version is kept in `/mnt/sdcard/navig8/previous`.

`run.py --live` connects over USB and opens the live view. It starts the application if it is not already running. The board's default camera service is paused while Navig8 runs and restored when it exits.

To stop the application:

```bash
python scripts/deploy-board.py --stop
```

## Test the motors

With the application installed and stopped, run:

```bash
python scripts/deploy-board.py --stop
python scripts/deploy-board.py --test-motors
```

The left motor calibrates and plays three pulses, from weak to strong, and then the right motor does the same. If the sides are reversed, swap `left` and `right` in `config/haptics.json` and install again. The pins and motor settings are described in [HARDWARE.md](HARDWARE.md#vibration-motors).

While the application runs, the device panel in the viewer shows the state of each motor.

## Record a walk without a computer

With the board connected, enable recording at power-on:

```bash
python scripts/field-device.py --arm
```

Then disconnect USB and switch on battery power. Recording begins about 30 seconds after power-on. To finish, switch off battery power, connect USB, and import:

```bash
python run.py --import
```

Select **Check USB device**, then **Import** beside the walk. Importing copies and verifies the files and leaves the originals on the card. A recording that ended with a power cut is recovered up to its last complete packet.

`python scripts/field-device.py --disarm` turns off recording at power-on. Recorder limits are in `config/field.json`: 15-second segments, 256 MiB in total, and 100 MiB of the card always kept free.

## Calibrate distance

Distances are calculated from where an object meets the ground, so the camera must stay fixed. The supplied calibration is for a camera 1.55 m high, tilted 15° down, and is valid from 1.5 m to 3.0 m. Its 90th-percentile error at three separate check points was 0.14 m. Any other mounting needs a new calibration:

1. Run `python run.py --live`, open the device panel at the top right, and choose **Calibrate distance**.
2. Place seven floor markers in the layout shown.
3. Capture a frame and click each marker.
4. Enter the camera height and tilt, then validate and apply.

Four markers fit the ground plane and three check it. Distances appear only inside the measured area. Recordings made while walking do not use this calibration.

## Rebuild the viewer

`ui/dist` is already built. After changing `ui/src`, rebuild it with Node.js 20 or newer:

```bash
cd ui
npx pnpm@10 install
npx pnpm@10 run build
```

## Troubleshooting

| Problem | What to check |
| --- | --- |
| `adb devices` is empty | Use a USB cable that carries data, and connect directly to the computer |
| `Unexpected board identity` | Another device is attached; set `NAVIG8_SERIAL` |
| Viewer stays on "Device offline" | Read `/tmp/navig8/app.log` on the board with `adb shell` |
| `The driver did not answer` | Check power, ground, `SCL` and `SDA` on that side's DRV2605L |
| `The pins are assigned to another function` | Turn off I2C3 in `luckfox-config` on the board |
| `Calibration failed` | Check the two motor wires, and the motor values in `config/haptics.json` |
| Video is blank | Use a current version of Chrome or Edge |
| `address already in use` | Another program uses port 8765; add `--port 8770` |
