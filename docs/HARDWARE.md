# Hardware

![Wiring diagram](wiring.png)

## Parts

| Part | Quantity | Purpose |
| --- | --- | --- |
| Luckfox Pico Max (Rockchip RV1106, 256 MB RAM) | 1 | Runs the camera, detector and warning policy |
| SC3336 camera module | 1 | Video input, connected by ribbon cable to the board's camera connector |
| microSD card | 1 | Holds the application and recordings |
| PKCELL LP552530 battery, 3.7 V, 350 mAh | 2 | Power, connected in parallel |
| IP5306 charging module | 1 | Charges the batteries over USB-C and supplies the boosted output |
| Slide switch | 1 | Switches the module's output |
| DRV2605L haptic driver | 2 | One per motor |
| LRA vibration motor | 2 | Left and right haptic output |

## Connections

| From | To |
| --- | --- |
| Both battery positives | IP5306 `BAT` |
| Both battery negatives | Ground bus |
| IP5306 `OUT` | Slide switch |
| Slide switch | Board pin 39, and `VIN` on both DRV2605L drivers |
| Ground bus | IP5306 `GND`, board pin 8, and `GND` on both DRV2605L drivers |
| Board pins 9 and 10 | I²C lines of the first DRV2605L |
| Board pins 25 and 26 | I²C lines of the second DRV2605L |
| Each DRV2605L output | One LRA motor |
| SC3336 ribbon cable | Board camera connector |

Each DRV2605L has its own I²C pair because the chip has a fixed address and two cannot share one bus.

Before connecting the batteries:

- Check that both cells are at the same voltage. Cells at different voltages push current into each other when joined in parallel.
- Check polarity at the IP5306 `BAT` and `GND` pads.
- Turn the slide switch off before connecting the board's own USB-C port, so the two supplies do not feed each other.

## Board software environment

| Item | Version |
| --- | --- |
| Operating system | Buildroot 2023.02.6, Linux 5.10.110, uClibc 1.0.31 |
| NPU kernel driver | 0.8.2 |
| NPU runtime | 1.6.0, installed privately with the application |
| Connection to computer | ADB over USB-C |

The application runs from the SD card and does not replace firmware or system libraries.

## Haptic output

The application calculates a strength and pulse pattern for the left and right channels and sends them with each decision. The viewer displays them. Sending those values to the DRV2605L drivers over I²C is not implemented in this release.
