#include "haptics.hpp"
#include <array>
#include <cmath>
#include <iostream>
#include <map>
#include <stdexcept>
#include <vector>
#include <unistd.h>
using namespace n8;
static void expect(bool value,const std::string& why){if(!value)throw std::runtime_error(why);}

// A DRV2605L at the signal level: it decodes start, stop, address, data and acknowledge
// bits from the two lines, so these tests cover the software I2C as well as the driver.
struct Chip {
 std::mutex mutex;
 std::array<uint8_t,256> reg{};std::vector<std::pair<uint8_t,uint8_t>> writes;
 bool scl=true,sda=true,pull=false,present=true,motor=true,stuck=false,wrong_pins=false;
 enum {IDLE,ADDRESS,REGISTER,WRITE,READ} phase=IDLE;int bits=0,pointer=0,drop=0,refused=0;uint8_t shift=0;bool acknowledging=false;
 Chip(){reset();}
 void reset(){reg={};reg[0x00]=0xE0;reg[0x01]=0x40;reg[0x16]=0x3E;reg[0x17]=0x8C;}
 bool line(){return sda&&!pull&&!stuck;}
 void store(uint8_t value){
  writes.push_back({uint8_t(pointer),value});reg[pointer]=value;
  if(pointer==0x0C&&(value&1)&&(reg[1]&7)==7){reg[0x0C]=0;reg[0]=motor?0xE0:0xE8;}
 }
 void update(bool c,bool d){
  const bool before=sda,rising=c&&!scl,falling=!c&&scl;const bool steady=c&&scl;scl=c;sda=d;
  if(!present)return;
  if(steady&&before!=d){ // SDA moving while SCL is high is a start or a stop.
   phase=d?IDLE:ADDRESS;bits=0;shift=0;acknowledging=false;pull=false;return;
  }
  if(phase==IDLE)return;
  if(rising&&!acknowledging&&phase!=READ)shift=uint8_t(shift<<1|d),bits++;
  if(rising&&!acknowledging&&phase==READ)bits++;
  if(!falling)return;
  if(acknowledging){
   acknowledging=false;pull=false;bits=0;
   if(phase==READ)pull=!(shift&0x80);
   return;
  }
  if(phase==READ){
   if(bits<8){shift=uint8_t(shift<<1);pull=!(shift&0x80);}else{pull=false;phase=IDLE;}
   return;
  }
  if(bits<8)return;
  if(drop>0){drop--;refused++;phase=IDLE;return;} // Lose one byte, as after a long pause.
  if(phase==ADDRESS){
   if(shift>>1!=0x5A){phase=IDLE;return;}
   if(shift&1){phase=READ;shift=reg[pointer];if(pointer==0)reg[0]&=0xF0;}else phase=REGISTER;
  }else if(phase==REGISTER){pointer=shift;phase=WRITE;}
  else store(shift);
  acknowledging=true;pull=true;
 }
};
struct SimWire:Wire {
 Chip& chip;bool swapped;SimWire(Chip& c,bool s):chip(c),swapped(s){}
 void set(bool clock,bool high){std::lock_guard<std::mutex> l(chip.mutex);if(chip.wrong_pins)return;chip.update(clock?high:chip.scl,clock?chip.sda:high);}
 bool get(bool clock){std::lock_guard<std::mutex> l(chip.mutex);return clock?chip.scl:chip.line();}
 void scl(bool h) override{set(!swapped,h);}
 void sda(bool h) override{set(swapped,h);}
 bool scl() override{return get(!swapped);}
 bool sda() override{return get(swapped);}
};
static const json CONFIG={{"enabled",true},{"left",{{"scl","L_SCL"},{"sda","L_SDA"}}},{"right",{{"scl","R_SCL"},{"sda","R_SDA"}}},
 {"motor",{{"rated_voltage_rms",1.8},{"overdrive_voltage_peak",2.6},{"resonance_hz",200}}}};
struct Bench {
 Chip left,right;bool right_swapped=false;
 WireFactory factory(){return [this](const std::string& scl,const std::string&){
  const bool reversed=scl.find("SDA")!=std::string::npos;
  return std::unique_ptr<Wire>(scl[0]=='L'?new SimWire(left,reversed):new SimWire(right,reversed!=right_swapped));};}
};
static int level(Chip& c){std::lock_guard<std::mutex> l(c.mutex);return (c.reg[1]==0x05)?c.reg[2]:0;}
template<class F> static bool within(int ms,F done){for(int n=0;n<ms;n++){if(done())return true;usleep(1000);}return done();}
static int64_t clock_us(){return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
static json channel(float strength,int on,int off,const char* pattern,int64_t anchor,int64_t life=500000){
 return {{"strength",strength},{"on_ms",on},{"off_ms",off},{"pattern",pattern},{"anchor_pts_us",anchor},{"expires_pts_us",anchor+life}};
}
static const json OFF=channel(0,0,0,"off",0);

static void pulse_timing(){
 const int64_t ms=1000,t=5000*ms;PulsePlayer p;
 auto near=[&](int64_t pts){auto c=channel(.9f,160,90,"repeating",t);c["expires_pts_us"]=pts+500*ms;return Pulse::from(c);};
 p.request(near(t),t+91*ms);
 expect(p.level(t+91*ms)==.9f&&p.level(t+250*ms)==.9f,"first pulse was shortened by detection delay");
 expect(p.level(t+252*ms)==0&&p.level(t+342*ms)==.9f,"near pattern is not 160 ms on, 90 ms off");
 p.request(near(t+120*ms),t+211*ms);expect(p.level(t+252*ms)==0,"a repeated request restarted the rhythm");
 expect(p.level(t+620*ms)==0,"motor ran on after decisions stopped");
 p.request(Pulse::from(OFF),t+300*ms);expect(p.level(t+345*ms)==0,"cleared warning kept vibrating");
 auto cross=Pulse::from(channel(.35f,120,150,"double",t));
 p.request(cross,t);p.request(Pulse::from(OFF),t+200*ms);
 expect(p.level(t+60*ms)>0&&p.level(t+200*ms)==0&&p.level(t+300*ms)>0&&p.level(t+400*ms)==0,"crosswalk cue is not two pulses");
 p.request(cross,t);p.request(near(t),t+50*ms);expect(p.level(t+60*ms)==.9f,"near hazard waited for the crosswalk cue");
 expect(Pulse::from({{"strength",.9},{"on_ms",100},{"off_ms",0}}).strength==0,"a pattern with no pause was accepted");
}
static void registers(){
 Bench b;Drv2605 d(b.factory()("L_SCL","L_SDA"));expect(d.start(MotorSpec::from(CONFIG["motor"])),"calibration failed");
 auto& r=b.left.reg;
 expect(r[0x16]==73&&r[0x17]==122&&r[0x1B]==(0x80|20),"motor values do not match the datasheet equations");
 expect((r[0x1A]&0x80)&&!(r[0x1D]&0x01)&&!(r[0x1D]&0x08),"driver is not in closed-loop LRA mode with signed input");
 for(auto& w:b.left.writes)expect(w.first!=0x1E||!(w.second&1),"one-time memory would have been programmed");
 expect(r[1]==0x05&&r[2]==0,"driver is not idle and ready after starting");
 d.drive(.9f);expect(r[2]==114,"90% strength is wrong");d.drive(2.f);expect(r[2]==127,"strength went past full scale");
 b.left.drop=1;d.drive(.35f);expect(r[2]==44&&b.left.refused==1,"an interrupted transfer was not repeated");
 d.off();expect(r[1]==0x40&&r[2]==0,"driver was not left in standby");
 for(auto change:{json{{"rated_voltage_rms",9}},json{{"resonance_hz",20}},json{{"overdrive_voltage_peak",1}}}){
  json bad=CONFIG["motor"];bad.update(change);bool rejected=false;try{MotorSpec::from(bad);}catch(const std::exception&){rejected=true;}
  expect(rejected,"unsafe motor values were accepted");
 }
}
static void both_sides(){
 Bench b;b.right_swapped=true;
 {
  Haptics h(CONFIG,b.factory());expect(within(1000,[&]{auto s=h.status();return s["left"]["state"]=="ready"&&s["right"]["state"]=="ready";}),"motors did not start, or swapped wires were not handled: "+h.status().dump());
  h.request({{"left",channel(.9f,160,90,"repeating",clock_us())},{"right",OFF}});
  expect(within(100,[&]{return level(b.left)==114;}),"left warning did not reach the left motor");expect(level(b.right)==0,"left warning moved the right motor");
  h.quiet();expect(within(100,[&]{return level(b.left)==0;}),"motor did not stop when asked");
  h.request({{"left",OFF},{"right",channel(.6f,120,380,"repeating",clock_us(),150000)}});
  expect(within(100,[&]{return level(b.right)==76;}),"right warning did not reach the right motor");
  expect(within(300,[&]{return level(b.right)==0;}),"motor did not stop without new decisions");
  {std::lock_guard<std::mutex> l(b.left.mutex);b.left.reset();}
  expect(within(1500,[&]{return h.status()["left"]["state"]=="error";}),"driver reset was not noticed");
  expect(h.ready()&&h.status()["right"]["state"]=="ready","one failed side stopped the other");
  expect(within(3000,[&]{return h.status()["left"]["state"]=="ready";}),"driver was not set up again after a reset");
  h.request({{"left",channel(.9f,160,90,"repeating",clock_us())},{"right",OFF}});within(100,[&]{return level(b.left)==114;});
 }
 expect(b.left.reg[1]==0x40&&b.left.reg[2]==0&&b.right.reg[1]==0x40,"motors were left on at exit");
}
static void faults(){
 auto error=[](auto prepare){Bench b;prepare(b);Haptics h(CONFIG,b.factory());within(1000,[&]{return h.status()["left"]["state"]!="starting";});return h.status()["left"].value("error",std::string());};
 expect(error([](Bench& b){b.left.present=false;})=="The driver did not answer","missing driver not reported");
 expect(error([](Bench& b){b.left.wrong_pins=true;}).find("luckfox-config")!=std::string::npos,"pins owned by another function not reported");
 expect(error([](Bench& b){b.left.stuck=true;}).find("SDA is stuck")!=std::string::npos,"stuck line not reported");
 expect(error([](Bench& b){b.left.motor=false;}).find("Calibration failed")!=std::string::npos,"missing motor not reported");
 Haptics disabled(json{{"enabled",false}},nullptr);disabled.request({});disabled.quiet();expect(!disabled.ready()&&disabled.status()["enabled"]==false,"disabled output is not inert");
 Bench crashed;{Drv2605 d(crashed.factory()("L_SCL","L_SDA"));d.start(MotorSpec::from(CONFIG["motor"]));d.drive(1);}
 expect(level(crashed.left)==127,"crash fixture is not vibrating");expect(stop_motors(CONFIG,crashed.factory())==0&&level(crashed.left)==0,"motor kept vibrating after a crash");
}
int main(){
 pulse_timing();registers();both_sides();faults();
 std::cout<<"PASS: pulse timing, expiry, registers, retry, swapped wires, side isolation, reset recovery, fault reports, stop after crash\n";
}
