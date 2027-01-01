#include "policy.hpp"
#include <iostream>
#include <stdexcept>
using namespace n8;
static void expect(bool value,const char* why){if(!value)throw std::runtime_error(why);}
static std::vector<Detection> person(float x){return {{{x-.08f,.2f,x+.08f,.9f},"person",.8f}};}
int main(){
 Policy p;auto a=p.step(person(.35f),1000000,960,540);expect(a["detections"].empty(),"one hit must not confirm");
 a=p.step(person(.35f),1120000,960,540);expect(a["haptics"]["left"]["strength"].get<float>()>.3f,"left hazard missing");expect(a["haptics"]["right"]["strength"]==0,"left must not imply right");expect(a["detections"][0]["range_m"].is_null(),"uncalibrated metres invented");
 a=p.step({},1800000,960,540);expect(a["detections"].empty(),"stale track retained");expect(a["haptics"]["left"]["strength"]==0,"stale haptic retained");
 p.reset();p.step(person(.5f),2000000,960,540);a=p.step(person(.5f),2120000,960,540);expect(a["haptics"]["left"]["strength"]==a["haptics"]["right"]["strength"],"center must activate both");
 p.reset();p.step(person(.95f),3000000,960,540);a=p.step(person(.95f),3120000,960,540);expect(a["haptics"]["right"]["strength"]==0,"background object outside corridor warned");
 std::vector<Detection> cross={{{.2f,.5f,.8f,.95f},"crosswalk",.9f}};
 p.reset();p.step(cross,10000000,960,540);a=p.step(cross,10120000,960,540);expect(a["haptics"]["left"]["pattern"]=="double","crosswalk cue missing");a=p.step(cross,11000000,960,540);expect(a["haptics"]["left"]["strength"]==0,"crosswalk repeats every frame");
 json cal={{"validated",true},{"width",960},{"height",540},{"min_m",.75},{"max_m",3.0},{"homography",{2,0,-1,0,0,1,0,0,1}}};
 Policy c(cal);c.step(person(.5f),20000000,960,540);a=c.step(person(.5f),20120000,960,540);expect(a["detections"][0]["range_m"]==1.0,"ground plane range wrong");expect(a["haptics"]["left"]["band"]=="near","near band missing");expect(!c.calibrated(720,480),"mismatched geometry accepted");
 c.reset();c.step(person(.5f),21000000,960,540,false);a=c.step(person(.5f),21120000,960,540,false);expect(!a["calibrated"].get<bool>()&&a["detections"][0]["range_m"].is_null(),"public image inherited camera calibration");
 c.reset();std::vector<Detection> wide={{{.2f,.2f,.8f,.9f},"pole_bollard",.9f}};c.step(wide,22000000,960,540);a=c.step(wide,22120000,960,540);expect(a["detections"][0]["range_m"].is_null(),"wide pole assembly received unsupported ground contact");
 p.reset();p.step({{{.498f,.2f,.502f,.9f},"pole_bollard",.8f}},23000000,960,540);a=p.step({{{.503f,.21f,.507f,.9f},"pole_bollard",.8f}},23120000,960,540);expect(a["detections"].size()==1,"thin pole jitter broke confirmation");
 p.reset();auto mixed=cross;mixed.push_back(person(.5f)[0]);p.step(mixed,24000000,960,540);a=p.step(mixed,24120000,960,540);expect(a["haptics"]["left"]["pattern"]=="double","advisory suppressed crosswalk cue");
 c.reset();c.step(mixed,25000000,960,540);a=c.step(mixed,25120000,960,540);expect(a["haptics"]["left"]["band"]=="near","crosswalk preempted near hazard");
 cal["image_footprint"]={{.4,.55},{.6,.55},{.6,.95},{.4,.95}};Policy bounded(cal);expect(bounded.in_footprint(.5f,.9f)&&!bounded.in_footprint(.8f,.9f),"measured footprint guard failed");bounded.step(person(.35f),26000000,960,540);a=bounded.step(person(.35f),26120000,960,540);expect(a["detections"][0]["range_m"].is_null(),"range extrapolated outside measured footprint");
 cal["near_warning_m"]=2.0;cal["homography"]={2,0,-1,0,0,1.8,0,0,1};Policy eye_level(cal);eye_level.step(person(.5f),27000000,960,540);a=eye_level.step(person(.5f),27120000,960,540);expect(a["haptics"]["left"]["band"]=="near","mount-specific near threshold ignored");
 for(int n=0;n<6;n++)a=eye_level.step({{{.42f,.15f,.58f,1.02f},"person",.8f}},27300000+n*120000,960,540);
 expect(a["detections"][0]["range_m"].is_null(),"clipped base received invented metres");expect(a["haptics"]["left"]["strength"].get<float>()>.85f&&!a["haptics"]["left"]["range_available"].get<bool>(),"fresh near hazard weakened when ground contact disappeared");
 for(int n=0;n<10;n++)a=eye_level.step({{{.42f,.75f,.58f,1.02f},"person",.8f}},28100000+n*120000,960,540);
 expect(a["haptics"]["left"]["band"]!="near","near urgency persisted after visual support shrank");
 a=eye_level.step({},30500000,960,540);expect(a["haptics"]["left"]["strength"]==0,"visual near urgency outlived fresh tracking");
 for(bool from_right:{false,true}){
  Policy expanding;float x=from_right?.75f:.25f;
  expanding.step(person(x),31000000,960,540);expanding.step(person(x),31120000,960,540);
  Box spanning=from_right?Box{.30f,.2f,.98f,.9f}:Box{.02f,.2f,.70f,.9f};
  for(int n=0;n<12;n++)a=expanding.step({{spanning,"person",.8f}},31300000+n*120000,960,540);
  expect(a["detections"].size()==1&&a["detections"][0]["box"][0].get<float>()<.4f&&a["detections"][0]["box"][2].get<float>()>.6f,"expanding hazard fixture did not span both sides");
  expect(a["haptics"]["left"]["strength"].get<float>()>.3f&&a["haptics"]["right"]["strength"].get<float>()>.3f,"direction hysteresis suppressed one side of a spanning hazard");
 }
 std::cout<<"PASS: confirmation, direction, corridor, expiry, crosswalk rearm, calibrated range, geometry guard\n";
}
