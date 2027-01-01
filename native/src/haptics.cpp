#include "haptics.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <pthread.h>
#include <unistd.h>

namespace n8 {
static int64_t tick(){return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}

// ---- Pulse timing ----

Pulse Pulse::from(const json& c){
 Pulse p;p.strength=std::clamp(c.value("strength",0.f),0.f,1.f);p.on_ms=c.value("on_ms",0);p.off_ms=c.value("off_ms",0);
 p.twice=c.value("pattern",std::string("off"))=="double";p.anchor=c.value("anchor_pts_us",int64_t(0));p.expires=c.value("expires_pts_us",int64_t(0));
 if(p.on_ms<=0||p.off_ms<=0)p.strength=0;
 return p;
}
bool PulsePlayer::finishing_double(int64_t now) const {
 return current.twice&&current.strength>0&&now<current.expires&&now-started<(2*current.on_ms+current.off_ms)*1000LL;
}
void PulsePlayer::request(const Pulse& next,int64_t now){
 if(next.strength<=0){
  // A crosswalk cue is short. Let its second pulse play after the request ends.
  if(!finishing_double(now))current=next;
  return;
 }
 // Decisions arrive about 90 ms after capture, so timing starts on arrival. Counting
 // from capture would cut most of the first pulse. A repeated request keeps its
 // rhythm, even when a different obstacle becomes the reason for it.
 const bool same=current.strength==next.strength&&current.on_ms==next.on_ms&&current.off_ms==next.off_ms&&
  current.twice==next.twice&&now<current.expires&&(!next.twice||current.anchor==next.anchor);
 if(!same)started=now;
 current=next;
}
float PulsePlayer::level(int64_t now) const {
 // Expiry stops the motor when decisions stop arriving.
 if(current.strength<=0||now>=current.expires||now<started)return 0;
 const int64_t on=current.on_ms*1000LL,period=on+current.off_ms*1000LL,elapsed=now-started;
 if(current.twice&&elapsed>=period+on)return 0;
 return elapsed%period<on?current.strength:0;
}

// ---- I2C ----

void SoftI2c::release_clock(){
 wire.scl(true);
 for(int n=0;n<100;n++){if(wire.scl())return;usleep(10);}
 throw std::runtime_error("SCL is stuck low. Check the driver's power and wiring");
}
void SoftI2c::start(){wire.sda(true);release_clock();wire.sda(false);wire.scl(false);}
void SoftI2c::stop(){wire.sda(false);release_clock();wire.sda(true);}
bool SoftI2c::send(uint8_t value){
 for(int bit=7;bit>=0;bit--){wire.sda((value>>bit)&1);release_clock();wire.scl(false);}
 wire.sda(true);release_clock();const bool acknowledged=!wire.sda();wire.scl(false);return acknowledged;
}
uint8_t SoftI2c::receive(){
 uint8_t value=0;wire.sda(true);
 for(int bit=0;bit<8;bit++){release_clock();value=uint8_t(value<<1|(wire.sda()?1:0));wire.scl(false);}
 release_clock();wire.scl(false); // Only single bytes are read, so none is acknowledged.
 return value;
}
void SoftI2c::address(uint8_t device,uint8_t reg){
 start();
 if(!send(uint8_t(device<<1))||!send(reg)){stop();throw std::runtime_error("The driver did not answer");}
}
void SoftI2c::recover(){
 // This kernel does not switch a pin to GPIO when it is requested, so prove control of it.
 wire.sda(true);wire.scl(false);const bool controlled=!wire.scl();release_clock();
 if(!controlled)throw std::runtime_error("The pins are assigned to another function. Turn it off in luckfox-config");
 // A transfer cut off by a restart can leave the driver holding SDA.
 for(int n=0;n<9&&!wire.sda();n++){wire.scl(false);release_clock();}
 if(!wire.sda())throw std::runtime_error("SDA is stuck low. Check the driver's power and wiring");
 wire.scl(false);stop();
}
void SoftI2c::write(uint8_t device,uint8_t reg,uint8_t value){
 address(device,reg);const bool acknowledged=send(value);stop();
 if(!acknowledged)throw std::runtime_error("The driver rejected a register write");
}
uint8_t SoftI2c::read(uint8_t device,uint8_t reg){
 address(device,reg);start();
 if(!send(uint8_t(device<<1|1))){stop();throw std::runtime_error("The driver did not answer a read");}
 const uint8_t value=receive();stop();return value;
}

// ---- DRV2605L ----

namespace {
constexpr uint8_t ADDRESS=0x5A;
enum Register:uint8_t {STATUS=0x00,MODE=0x01,RTP_INPUT=0x02,GO=0x0C,RATED_VOLTAGE=0x16,OD_CLAMP=0x17,
 FEEDBACK=0x1A,CONTROL1=0x1B,CONTROL2=0x1C,CONTROL3=0x1D,CONTROL4=0x1E};
constexpr uint8_t REAL_TIME_PLAYBACK=0x05,AUTO_CALIBRATION=0x07,STANDBY=0x40;
constexpr int ATTEMPTS=3;
}
MotorSpec MotorSpec::from(const json& m){
 const double rated=m.at("rated_voltage_rms"),peak=m.at("overdrive_voltage_peak"),hz=m.at("resonance_hz");
 if(!(rated>=.5&&rated<=3.5)||!(peak>=rated&&peak<=5.)||!(hz>=125&&hz<=300))throw std::runtime_error("Motor values in haptics.json are out of range");
 MotorSpec s;
 // Equations 5 and 9, with the 300 us sample time set in CONTROL2.
 s.rated=uint8_t(std::clamp(std::lround(rated*std::sqrt(1-(4*300e-6+300e-6)*hz)/20.58e-3),1L,255L));
 s.clamp=uint8_t(std::clamp(long(peak/21.22e-3),1L,255L));
 // Half of one vibration cycle, in steps of 0.1 ms above 0.5 ms.
 s.drive_time=uint8_t(std::clamp(std::lround((500./hz-.5)/.1),0L,31L));
 return s;
}
Drv2605::Drv2605(std::unique_ptr<Wire> w):wire(std::move(w)),bus(*wire){
 bus.recover();const int id=get(STATUS)>>5;
 if(id!=7&&id!=3)throw std::runtime_error("The device on these pins is not a DRV2605L");
}
// The driver abandons a transfer that pauses for over 4 ms, which a busy board can cause.
void Drv2605::set(uint8_t reg,uint8_t value){
 for(int n=1;;n++){try{bus.write(ADDRESS,reg,value);return;}catch(const std::exception&){if(n==ATTEMPTS)throw;usleep(5000);}}
}
uint8_t Drv2605::get(uint8_t reg){
 for(int n=1;;n++){try{return bus.read(ADDRESS,reg);}catch(const std::exception&){if(n==ATTEMPTS)throw;usleep(5000);}}
}
bool Drv2605::start(const MotorSpec& spec){
 // Automatic calibration, datasheet section 8.5.6. It vibrates the motor for about a second.
 set(MODE,AUTO_CALIBRATION);
 set(FEEDBACK,0x80|2<<4|2<<2|2);        // LRA motor, 3x braking, high loop gain, default sensing gain
 set(RATED_VOLTAGE,spec.rated);set(OD_CLAMP,spec.clamp);
 set(CONTROL1,uint8_t(0x80|spec.drive_time)); // Startup boost
 set(CONTROL2,0xF5);                    // Two-way input, 300 us sample time, recommended blanking
 set(CONTROL3,0x80);                    // Closed loop, signed real-time input
 set(CONTROL4,0x30);                    // 1 s calibration. Bit 0 would burn one-time memory: keep it 0.
 set(GO,1);
 const int64_t deadline=tick()+2000000;
 while(get(GO)&1){if(tick()>deadline){set(GO,0);throw std::runtime_error("Motor calibration did not finish");}usleep(10000);}
 const bool calibrated=!(get(STATUS)&0x08);
 set(RTP_INPUT,0);set(MODE,REAL_TIME_PLAYBACK);
 return calibrated;
}
void Drv2605::drive(float strength){set(RTP_INPUT,uint8_t(std::lround(std::clamp(strength,0.f,1.f)*127)));}
void Drv2605::verify(){
 // After a power dip the driver still answers, but in standby, where it ignores requests.
 if(get(MODE)!=REAL_TIME_PLAYBACK&&get(MODE)!=REAL_TIME_PLAYBACK)throw std::runtime_error("The driver was reset");
 const uint8_t status=get(STATUS);
 if(status&0x02)throw std::runtime_error("The driver is too hot");
 if(status&0x01)throw std::runtime_error("The motor output is short-circuited");
}
void Drv2605::off(){set(RTP_INPUT,0);set(MODE,STANDBY);}

// ---- Motors ----

static std::unique_ptr<Drv2605> connect(const std::string& scl,const std::string& sda,const WireFactory& open){
 // Open-drain lines are safe either way round, so accept swapped SCL and SDA wires.
 try{return std::make_unique<Drv2605>(open(scl,sda));}
 catch(const std::exception& first){
  const std::string reason=first.what();
  try{return std::make_unique<Drv2605>(open(sda,scl));}catch(const std::exception&){throw std::runtime_error(reason);}
 }
}
Motor::Motor(std::string side,const json& pins,MotorSpec motor,WireFactory factory):name(std::move(side)),scl(pins.at("scl").get<std::string>()),sda(pins.at("sda").get<std::string>()),open(std::move(factory)),spec(motor){
 thread=std::thread([this]{loop();});
}
Motor::~Motor(){run=false;if(thread.joinable())thread.join();}
void Motor::request(const Pulse& pulse){std::lock_guard<std::mutex> lock(mutex);player.request(pulse,tick());}
bool Motor::ready() const {std::lock_guard<std::mutex> lock(mutex);return state=="ready"||state=="uncalibrated";}
json Motor::status() const {
 std::lock_guard<std::mutex> lock(mutex);json s={{"state",state}};if(!error.empty())s["error"]=error;return s;
}
void Motor::report(const std::string& next,const std::string& why){
 std::lock_guard<std::mutex> lock(mutex);
 if(next!=state||why!=error){
  // One write per line, because both motor threads log.
  const std::string line="NAVIG8_MOTOR "+name+" "+next+(why.empty()?"":": "+why)+"\n";
  if(::write(STDERR_FILENO,line.data(),line.size())<0){} // Logging must never stop a motor.
 }
 state=next;error=why;
}
void Motor::loop(){
 // Transfers are short and time-sensitive. Without this priority they still work, with more retries.
 sched_param priority{};priority.sched_priority=10;pthread_setschedparam(pthread_self(),SCHED_FIFO,&priority);
 while(run){
  std::unique_ptr<Drv2605> driver;
  try{
   driver=connect(scl,sda,open);
   if(driver->start(spec))report("ready");else report("uncalibrated","Calibration failed. Check the motor's connection");
   float applied=0;int64_t checked=tick();
   while(run){
    const int64_t now=tick();float level;
    {std::lock_guard<std::mutex> lock(mutex);level=player.level(now);}
    if(level!=applied){driver->drive(level);applied=level;}
    if(now-checked>=1000000){driver->verify();checked=now;}
    usleep(5000);
   }
   driver->off();
  }catch(const std::exception& e){
   report("error",e.what());
   if(driver)try{driver->off();}catch(const std::exception&){}
   driver.reset();
   for(int n=0;n<200&&run;n++)usleep(10000);
  }
 }
}
Haptics::Haptics(const json& config,WireFactory factory){
 if(!config.value("enabled",false))return;
 const auto spec=MotorSpec::from(config.at("motor"));
 left=std::make_unique<Motor>("left",config.at("left"),spec,factory);
 right=std::make_unique<Motor>("right",config.at("right"),spec,factory);
}
void Haptics::request(const json& channels){
 if(!left)return;
 left->request(Pulse::from(channels.at("left")));right->request(Pulse::from(channels.at("right")));
}
void Haptics::quiet(){if(left){left->request({});right->request({});}}
bool Haptics::ready() const {return left&&(left->ready()||right->ready());}
json Haptics::status() const {
 if(!left)return {{"enabled",false}};
 return {{"enabled",true},{"left",left->status()},{"right",right->status()}};
}

int test_motors(const json& config,WireFactory factory){
 const auto spec=MotorSpec::from(config.at("motor"));int failures=0;
 for(const std::string side:{"left","right"}){
  std::unique_ptr<Drv2605> driver;
  try{
   driver=connect(config.at(side).at("scl"),config.at(side).at("sda"),factory);
   const bool calibrated=driver->start(spec);failures+=!calibrated;
   std::cout<<side<<": driver found, "<<(calibrated?"motor calibrated":"calibration FAILED, check the motor's connection")<<". Playing three pulses, weak to strong."<<std::endl;
   for(float strength:{.35f,.6f,.9f}){usleep(400000);driver->drive(strength);usleep(400000);driver->drive(0);}
   driver->off();
  }catch(const std::exception& e){
   failures++;std::cout<<side<<": FAILED. "<<e.what()<<std::endl;
   if(driver)try{driver->off();}catch(const std::exception&){}
  }
 }
 return failures?1:0;
}
int stop_motors(const json& config,WireFactory factory){
 if(!config.value("enabled",false))return 0;
 int failures=0;
 for(const char* side:{"left","right"})try{connect(config.at(side).at("scl"),config.at(side).at("sda"),factory)->off();}catch(const std::exception&){failures++;}
 return failures?1:0;
}
}
