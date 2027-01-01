#pragma once
#include <nlohmann/json.hpp>
#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>

// Drives one vibration motor per side through a DRV2605L on its own pair of pins.
// Register names, values and equations are from the TI DRV2605L datasheet (SLOS854D).
namespace n8 {
using json = nlohmann::json;

// One side of a Policy decision. Times are in microseconds on the monotonic clock.
struct Pulse {
 float strength=0; int on_ms=0,off_ms=0; bool twice=false; int64_t anchor=0,expires=0;
 static Pulse from(const json& channel);
};

// Turns a stream of decisions into an on/off level for the motor.
class PulsePlayer {
 Pulse current; int64_t started=0;
 bool finishing_double(int64_t now) const;
 public:
 void request(const Pulse& next,int64_t now);
 void clear(){current={};}
 float level(int64_t now) const;
};

// Two open-drain lines: true releases the line, false pulls it low.
class Wire {
 public:
 virtual ~Wire()=default;
 virtual void scl(bool high)=0;
 virtual void sda(bool high)=0;
 virtual bool scl()=0;
 virtual bool sda()=0;
};
using WireFactory=std::function<std::unique_ptr<Wire>(const std::string& scl,const std::string& sda)>;
std::unique_ptr<Wire> open_gpio_wire(const std::string& scl,const std::string& sda);

// I2C in software, because header pins 25 and 26 have no hardware I2C controller.
class SoftI2c {
 Wire& wire;
 void release_clock();
 void start();
 void stop();
 bool send(uint8_t value);
 uint8_t receive();
 void address(uint8_t device,uint8_t reg);
 public:
 explicit SoftI2c(Wire& w):wire(w){}
 void recover();
 void write(uint8_t device,uint8_t reg,uint8_t value);
 uint8_t read(uint8_t device,uint8_t reg);
};

// Register values for one linear resonant motor.
struct MotorSpec {
 uint8_t rated=0,clamp=0,drive_time=0;
 static MotorSpec from(const json& motor);
};

class Drv2605 {
 std::unique_ptr<Wire> wire; SoftI2c bus;
 void set(uint8_t reg,uint8_t value);
 uint8_t get(uint8_t reg);
 public:
 explicit Drv2605(std::unique_ptr<Wire> w);
 // Returns false when the motor could not be calibrated. It can still be driven.
 bool start(const MotorSpec& spec);
 void drive(float strength);
 void verify();
 void off();
};

class Motor {
 std::string name,scl,sda; WireFactory open; MotorSpec spec;
 mutable std::mutex mutex; PulsePlayer player; std::string state="starting",error;
 std::atomic<bool> run{true}; std::thread thread;
 void report(const std::string& next,const std::string& why={});
 void loop();
 public:
 Motor(std::string side,const json& pins,MotorSpec motor,WireFactory factory);
 ~Motor();
 void request(const Pulse& pulse);
 bool ready() const;
 json status() const;
};

class Haptics {
 std::unique_ptr<Motor> left,right;
 public:
 Haptics(const json& config,WireFactory factory=open_gpio_wire);
 void request(const json& channels);
 void quiet();
 // True when at least one motor is being driven.
 bool ready() const;
 json status() const;
};

// Command-line helpers used by board-runner.sh. Both return a process exit code.
int test_motors(const json& config,WireFactory factory=open_gpio_wire);
int stop_motors(const json& config,WireFactory factory=open_gpio_wire);
}
