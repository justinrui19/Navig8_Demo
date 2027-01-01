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
| Board pin 10 (`GPIO1_D3`) | Left driver `SCL` |
| Board pin 9 (`GPIO1_D2`) | Left driver `SDA` |
| Board pin 25 (`GPIO2_A1`) | Right driver `SCL` |
| Board pin 26 (`GPIO2_A2`) | Right driver `SDA` |
| Each DRV2605L output | One LRA motor |
| SC3336 ribbon cable | Board camera connector |

Each DRV2605L has its own pair of pins because the chip has a fixed address and two cannot share one bus. Swapping `SCL` and `SDA` on a driver does no harm: the software tries both ways round.

Before connecting the batteries:

- Check that both cells are at the same voltage. Cells at different voltages push current into each other when joined in parallel.
- Check polarity at the IP5306 `BAT` and `GND` pads.
- Check the voltage on `SCL` and `SDA`. The DRV2605L breakout pulls both lines up to its `VIN`, and its maker recommends powering `VIN` at the logic level of the connected board. In this wiring `VIN` is the boosted output, about 5 V. Supplying both `VIN` pins from the board's 3.3 V output (pin 36) instead keeps the lines at 3.3 V.
- Turn the slide switch off before connecting the board's own USB-C port, so the two supplies do not feed each other.

## Board software environment

| Item | Version |
| --- | --- |
| Operating system | Buildroot 2023.02.6, Linux 5.10.110, uClibc 1.0.31 |
| NPU kernel driver | 0.8.2 |
| NPU runtime | 1.6.0, installed privately with the application |
| Connection to computer | ADB over USB-C |

The application runs from the SD card and does not replace firmware or system libraries.

## Vibration motors

The board application drives each motor through its DRV2605L. The left and right sides run separately, so a fault on one does not stop the other.

| Step | What happens |
| --- | --- |
| Start | Each driver is identified and then calibrates itself to its motor. Both motors vibrate for about a second. |
| Warning | The driver receives the strength of each pulse and holds the motor at its natural frequency. |
| Every second | The application checks that the driver has not reset, overheated or short-circuited. After a fault it sets the driver up again. |
| No new decision for half a second | The motor stops. |
| Application exit or crash | The motors are switched off. |

Only the live camera moves the motors. Test images and recordings do not.

I²C runs in software on ordinary GPIO pins because pins 25 and 26 have no hardware I²C controller. No device tree change is needed. Pins 9 and 10 can also be used by the board's I2C3 controller, which is off by default and must stay off in `luckfox-config`.

### Settings

`config/haptics.json` sets the pins and the motor's electrical limits:

| Setting | Supplied value | Meaning |
| --- | --- | --- |
| `rated_voltage_rms` | 1.8 V | Voltage at full strength |
| `overdrive_voltage_peak` | 2.6 V | Highest voltage allowed while a pulse starts or stops |
| `resonance_hz` | 200 Hz | Starting estimate of the motor's natural frequency |

The supplied values are cautious ones for small coin-shaped LRA motors. Replace them with the values from your motor's datasheet. Set `enabled` to `false` to turn the motors off.
