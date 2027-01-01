# Navig8

Navig8 is a small battery-powered camera device that detects obstacles in front of a person who is walking and turns them into left and right vibration warnings. It is designed for people who are blind or have low vision. All detection runs on the device itself, on a Luckfox Pico Max board with 256 MB of RAM, with no phone, cloud or internet connection.

![The Navig8 viewer replaying a recorded walk. A vehicle on the right is highlighted and the right vibration channel is active.](docs/viewer.jpg)

*A frame from a walk recorded by the device. The vehicle on the right triggers the right channel only. The poles are detected too, but they are outside the walking path, so they cause no warning.*

**At a glance**

- **91 ms** median from camera capture to warning decision, about 8 decisions per second, measured on the board
- **9 object classes**, using a YOLOv5s network trained for this project and compressed to 8-bit integers for the board's neural processor
- **Distance in metres** from a measured ground calibration, with a 90th-percentile error of 0.14 m between 1.5 m and 3.0 m
- **Runs without a computer**, recording video, detections and warnings to an SD card

**Current status:** detection, tracking, distance, warnings and motor control all run on the device. The two bundled recordings were made before motor control was added, so the viewer labels them as a haptic simulation.

## Try it in two minutes

No hardware is needed. The repository includes two recordings made by the device. You need Python 3.12 or newer and a current version of Chrome or Edge.

```bash
git clone https://github.com/justinrui19/Navig8_Demo.git
cd Navig8_Demo
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

The viewer opens at `http://127.0.0.1:8765` and replays a 3-minute outdoor walk. Every box and warning shown was calculated on the board during the walk, not on your computer.

To see distance estimates, replay the indoor test instead:

```bash
python run.py --session indoor-distance
```

## How it works

```mermaid
flowchart LR
  subgraph board["On the device (C++)"]
    A["Camera<br/>960 × 540, 25 fps"] --> B["Object detector<br/>YOLOv5s, INT8"]
    B --> C["Tracking<br/>Kalman filters"]
    C --> D["Walking path<br/>and distance"]
    D --> E["Left and right<br/>warnings"]
    A --> F["SD card recorder"]
    E --> F
    E --> H["Vibration motors<br/>(two DRV2605L drivers)"]
  end
  E -. USB .-> G["Viewer on a computer<br/>(Python and React)"]
  A -. USB .-> G
```

1. **Detect.** The network finds people, vehicles, cycles, poles and bollards, barriers, bins, benches, chairs and crosswalks.
2. **Track.** Kalman filters follow each object between frames. An object normally has to appear in two of the last three frames before it can cause a warning, which filters out one-frame mistakes.
3. **Decide what matters.** Only obstacles in the walking path cause a warning. A crosswalk gives its own short cue instead. Distance is calculated from the point where the object meets the ground.
4. **Warn.** The left channel means an obstacle on the left, the right channel means one on the right, and both mean one ahead.

| Situation | Strength | Pulse |
| --- | --- | --- |
| Near, under 2 m with the supplied calibration | 90% | 160 ms on, 90 ms off |
| Medium, 2 m to 3 m | 60% | 120 ms on, 380 ms off |
| Distance not available | 35% | 120 ms on, 880 ms off |
| Crosswalk detected | 35% | Two short pulses, then quiet |

## Engineering decisions

- **Always use the newest frame.** The network takes about 80 ms, longer than the 40 ms between camera frames. The detector skips to the latest frame instead of queueing old ones, so delay does not build up.
- **Never invent a distance.** The device reports metres only inside the floor area that was measured during calibration. Anywhere else it reports that distance is unavailable.
- **Do not go quiet as an obstacle gets close.** A very close object's base drops out of the picture, which makes its distance impossible to calculate. The warning stays strong while the tracked object still looks as large as it did when it was near.
- **Keep hold of thin poles.** A few pixels of movement can leave no overlap between a pole's old and new boxes. Poles have a second matching rule based on position, so they are not lost.
- **Learn from incomplete labels.** The bollard dataset labels only some objects in each image. The training loss ignores the unlabelled areas, so the network is not taught that real obstacles are background.
- **Run two identical motor chips.** Both DRV2605L drivers have the same fixed I²C address, so each needs its own bus, and the second pair of pins has no I²C hardware. The application runs I²C in software on ordinary pins, which needs no changes to the board's firmware.
- **Stop vibrating when something fails.** A motor left running would be a false warning. Each warning expires after half a second without a new decision, a driver that resets is set up again, and the motors are switched off if the application crashes. These cases are tested against a simulated driver chip.
- **Survive a power cut.** Switching off the battery is the normal way to end a walk. Recordings are written in 15-second segments and recovered up to the last complete packet.

## Results

Accuracy was measured by running the final network on the board over 1,209 validation images.

| Class | Precision | Recall |
| --- | --- | --- |
| Vehicle | 96.0% | 93.9% |
| Person | 87.8% | 77.3% |
| Cycle | 83.9% | 76.8% |
| Crosswalk | 81.3% | 64.9% |
| Pole/bollard | 67.9% | 52.1% |

Precision is the share of detections that were correct. Recall is the share of real objects that were found. The table covers objects above a minimum size in the image.

| Time on the board | Median | 95th percentile |
| --- | --- | --- |
| Network only | 80.5 ms | 82.8 ms |
| Camera capture to decision | 91.1 ms | 94.4 ms |

The bundled outdoor walk shows the same speed in real use: 1,600 decisions in 192 seconds, with a median of 92 ms from capture to decision.

[docs/MODEL.md](docs/MODEL.md) has the full method, training data and steps to reproduce the network.

## Hardware

The device uses a Luckfox Pico Max (Rockchip RV1106), an SC3336 camera, two 350 mAh lithium batteries with a USB-C charging module, and two DRV2605L vibration drivers with one motor each.

![Wiring diagram](docs/wiring.png)

[docs/HARDWARE.md](docs/HARDWARE.md) has the parts list, every connection and the battery safety checks.

## Repository guide

| Folder | Contents |
| --- | --- |
| [`native/`](native) | C++ application for the board: camera, detector, tracking, warnings, motors and recorder. The warning logic is in [`policy.hpp`](native/include/policy.hpp) and the motor control is in [`haptics.cpp`](native/src/haptics.cpp). |
| [`bridge/`](bridge) | Python server that connects the board or a recording to the viewer |
| [`ui/`](ui) | React viewer |
| [`training/`](training) | Dataset preparation, training, conversion and evaluation scripts |
| [`model/`](model) | The compiled network and its settings |
| [`recordings/`](recordings) | The two bundled recordings |
| [`scripts/`](scripts) | Building, installing on the board and exporting video |
| [`tests/`](tests) | Python tests |
| [`docs/`](docs) | Hardware, model and setup guides |

To run the Python tests:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The C++ tests run as part of the board build. To build the device, install the software and record your own walk, follow [docs/SETUP.md](docs/SETUP.md).

## Credits

The detector starts from pretrained YOLOv5s weights and was trained on Mapillary Vistas, COCO and DORIE. The camera setup code is adapted from Luckfox's examples. [THIRD-PARTY.md](THIRD-PARTY.md) lists all outside software and data with licences. Mapillary Vistas is licensed for non-commercial use, so treat the trained network as non-commercial too.
