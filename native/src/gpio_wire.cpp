#include "haptics.hpp"
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <fcntl.h>
#include <linux/gpio.h>
#include <sys/ioctl.h>
#include <unistd.h>

// Open-drain GPIO lines through the kernel's /dev/gpiochipN interface.
namespace n8 {
namespace {
class Line {
 int fd=-1;
 public:
 explicit Line(const std::string& name){
  // GPIO1_D3 is bank 1, group D (3), pin 3: line 3 * 8 + 3.
  int bank=-1,pin=-1,length=0;char group=0;
  if(std::sscanf(name.c_str(),"GPIO%d_%c%d%n",&bank,&group,&pin,&length)!=3||length!=int(name.size())||bank<0||bank>4||group<'A'||group>'D'||pin<0||pin>7)
   throw std::runtime_error("Invalid pin name "+name);
  const std::string label="gpio"+std::to_string(bank);
  for(int n=0;n<16&&fd<0;n++){
   const int chip=open(("/dev/gpiochip"+std::to_string(n)).c_str(),O_RDWR|O_CLOEXEC);if(chip<0)continue;
   gpiochip_info info{};
   if(ioctl(chip,GPIO_GET_CHIPINFO_IOCTL,&info)==0&&label==info.label){
    gpiohandle_request request{};request.lineoffsets[0]=(group-'A')*8+pin;request.lines=1;request.default_values[0]=1;
    request.flags=GPIOHANDLE_REQUEST_OUTPUT|GPIOHANDLE_REQUEST_OPEN_DRAIN;
    std::strncpy(request.consumer_label,"navig8-motor",sizeof(request.consumer_label)-1);
    const int result=ioctl(chip,GPIO_GET_LINEHANDLE_IOCTL,&request),reason=errno;close(chip);
    if(result<0)throw std::runtime_error("Cannot use "+name+": "+std::strerror(reason));
    fd=request.fd;
   }else close(chip);
  }
  if(fd<0)throw std::runtime_error("Cannot find the GPIO bank for "+name);
 }
 ~Line(){if(fd>=0)close(fd);}
 Line(const Line&)=delete;Line& operator=(const Line&)=delete;
 void set(bool high){
  gpiohandle_data data{};data.values[0]=high;
  if(ioctl(fd,GPIOHANDLE_SET_LINE_VALUES_IOCTL,&data)<0)throw std::runtime_error("GPIO write failed");
  // Hold each level for at least 3 us, within the 400 kHz I2C limit. usleep is far too coarse.
  const auto until=std::chrono::steady_clock::now()+std::chrono::microseconds(3);while(std::chrono::steady_clock::now()<until){}
 }
 bool get(){
  gpiohandle_data data{};if(ioctl(fd,GPIOHANDLE_GET_LINE_VALUES_IOCTL,&data)<0)throw std::runtime_error("GPIO read failed");
  return data.values[0]!=0;
 }
};
class GpioWire:public Wire {
 Line clock,data;
 public:
 GpioWire(const std::string& scl_pin,const std::string& sda_pin):clock(scl_pin),data(sda_pin){}
 void scl(bool high) override{clock.set(high);}
 void sda(bool high) override{data.set(high);}
 bool scl() override{return clock.get();}
 bool sda() override{return data.get();}
};
}
std::unique_ptr<Wire> open_gpio_wire(const std::string& scl,const std::string& sda){return std::make_unique<GpioWire>(scl,sda);}
}
