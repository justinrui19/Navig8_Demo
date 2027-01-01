#pragma once
#include <nlohmann/json.hpp>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <string>
#include <vector>

namespace n8 {
using json = nlohmann::json;
struct Box { float x1=0,y1=0,x2=0,y2=0; };
inline float iou(Box a, Box b) {
 float i=std::max(0.f,std::min(a.x2,b.x2)-std::max(a.x1,b.x1))*std::max(0.f,std::min(a.y2,b.y2)-std::max(a.y1,b.y1));
 float u=(a.x2-a.x1)*(a.y2-a.y1)+(b.x2-b.x1)*(b.y2-b.y1)-i;
 return u>0?i/u:0;
}
struct Detection { Box box; std::string name; float confidence=0; };
// Constant-velocity scalar Kalman filter. Coordinates are normalized image units.
struct Filter {
 float x=0,v=0,p00=.01f,p01=0,p11=.1f;
 void predict(float dt) { x+=v*dt; p00+=2*dt*p01+dt*dt*p11+.002f*dt; p01+=dt*p11; p11+=.02f*dt; }
 void update(float z) { float s=p00+.001f,k0=p00/s,k1=p01/s,e=z-x,a=p00,b=p01; x+=k0*e;v+=k1*e;p00-=k0*a;p01-=k0*b;p11-=k1*b; }
};
struct Track {
 int id=0,hits=0,history=0; int64_t seen=0,last=0; Detection det;
 std::array<Filter,4> f; std::string band="unknown",side="both"; float smooth_z=-1,near_reference_height=0;
};
struct Channel {
 float strength=0; int on=0,off=0,pulses=0; int track=0; int64_t anchor=0;
 std::string reason="",band="none",pattern="off";
 bool range_available=false;
 json as_json(int64_t pts) const {return {{"strength",strength},{"on_ms",on},{"off_ms",off},{"pulses",pulses},{"track_id",track},{"pattern",pattern},{"reason",reason},{"band",band},{"range_available",range_available},{"anchor_pts_us",anchor},{"expires_pts_us",pts+500000}};}
};
class Policy {
 std::vector<Track> tracks; int next_id=1;
 std::array<Channel,2> previous{}; int64_t crosswalk_anchor=-10000000,last_crosswalk=-10000000;
 bool crosswalk_present=false; int64_t crosswalk_seen=-10000000;
 json calibration;
 public:
 explicit Policy(json c=json::object()):calibration(std::move(c)){}
 void reset(){tracks.clear();previous={};crosswalk_present=false;crosswalk_anchor=last_crosswalk=crosswalk_seen=-10000000;}
 bool calibrated(int w,int h) const {return calibration.value("validated",false)&&calibration.value("width",0)==w&&calibration.value("height",0)==h&&calibration.contains("homography");}
 bool in_footprint(float x,float y) const {
  if(!calibration.contains("image_footprint"))return true;
  const auto& polygon=calibration["image_footprint"];if(polygon.size()<3)return false;bool inside=false;
  for(size_t i=0,j=polygon.size()-1;i<polygon.size();j=i++){
   float ax=polygon[j][0].get<float>(),ay=polygon[j][1].get<float>(),bx=polygon[i][0].get<float>(),by=polygon[i][1].get<float>();
   float cross=(x-ax)*(by-ay)-(y-ay)*(bx-ax);
   if(std::abs(cross)<1e-5f&&x>=std::min(ax,bx)-1e-5f&&x<=std::max(ax,bx)+1e-5f&&y>=std::min(ay,by)-1e-5f&&y<=std::max(ay,by)+1e-5f)return true;
   if((ay>y)!=(by>y)&&x<(bx-ax)*(y-ay)/(by-ay)+ax)inside=!inside;
  }return inside;
 }
 std::pair<float,float> project(float x,float y) const {
  const auto& h=calibration.at("homography");
  if(calibration.contains("intrinsics")) {
   auto k=calibration["intrinsics"]; auto d=calibration.value("distortion",std::vector<float>(5,0));
   float xd=(x-k[2].get<float>())/k[0].get<float>(),yd=(y-k[3].get<float>())/k[1].get<float>(),ux=xd,uy=yd;
   d.resize(5,0); for(int j=0;j<5;j++){float r=ux*ux+uy*uy,rad=1+d[0]*r+d[1]*r*r+d[4]*r*r*r; if(std::abs(rad)<.1f)return {NAN,NAN}; float dx=2*d[2]*ux*uy+d[3]*(r+2*ux*ux),dy=d[2]*(r+2*uy*uy)+2*d[3]*ux*uy;ux=(xd-dx)/rad;uy=(yd-dy)/rad;}
   x=ux*k[0].get<float>()+k[2].get<float>();y=uy*k[1].get<float>()+k[3].get<float>();
  }
  float den=h[6].get<float>()*x+h[7].get<float>()*y+h[8].get<float>();
  if(std::abs(den)<1e-6f)return {NAN,NAN};
  return {(h[0].get<float>()*x+h[1].get<float>()*y+h[2].get<float>())/den,(h[3].get<float>()*x+h[4].get<float>()*y+h[5].get<float>())/den};
 }
 json step(std::vector<Detection> detections,int64_t pts,int width,int height,bool live_camera=true) {
  std::sort(detections.begin(),detections.end(),[](auto&a,auto&b){return a.confidence>b.confidence;});
  if(detections.size()>50)detections.resize(50);
  for(auto& t:tracks){float dt=std::clamp(float(pts-t.last)/1e6f,0.f,.4f);for(auto& f:t.f)f.predict(dt);t.det.box={t.f[0].x,t.f[1].x,t.f[2].x,t.f[3].x};t.history=(t.history<<1)&7;t.last=pts;}
  std::vector<int> used;
  for(const auto& d:detections){
   int best=-1;float overlap=.2f;
   for(size_t j=0;j<tracks.size();j++)if(tracks[j].det.name==d.name&&std::find(used.begin(),used.end(),tracks[j].id)==used.end()){float o=iou(tracks[j].det.box,d.box);if(o>overlap){best=int(j);overlap=o;}}
   // A few pixels of lateral jitter can remove all IoU from a thin pole.
   // Keep the fallback narrow and one-to-one so adjacent posts stay distinct.
   if(best<0&&d.name=="pole_bollard"){
    float closest=.02f;
    for(size_t j=0;j<tracks.size();j++)if(tracks[j].det.name==d.name&&std::find(used.begin(),used.end(),tracks[j].id)==used.end()){
     auto a=tracks[j].det.box,b=d.box;float ah=a.y2-a.y1,bh=b.y2-b.y1;
     float vertical=std::max(0.f,std::min(a.y2,b.y2)-std::max(a.y1,b.y1))/std::max(.001f,std::max(ah,bh));
     float distance=std::abs((a.x1+a.x2-b.x1-b.x2)*.5f);
     float tolerance=std::min(.02f,std::max(.006f,1.5f*std::max(a.x2-a.x1,b.x2-b.x1)));
     if(vertical>=.6f&&distance<tolerance&&distance<closest){closest=distance;best=int(j);}
    }
   }
   if(best<0){if(tracks.size()>=50)continue;Track t;t.id=next_id++;t.det=d;t.seen=t.last=pts;t.f[0].x=d.box.x1;t.f[1].x=d.box.y1;t.f[2].x=d.box.x2;t.f[3].x=d.box.y2;tracks.push_back(t);best=int(tracks.size()-1);}
   auto& t=tracks[best];used.push_back(t.id);float z[4]={d.box.x1,d.box.y1,d.box.x2,d.box.y2};for(int k=0;k<4;k++)t.f[k].update(z[k]);t.det=d;t.det.box={t.f[0].x,t.f[1].x,t.f[2].x,t.f[3].x};t.seen=pts;t.hits++;t.history|=1;
  }
  tracks.erase(std::remove_if(tracks.begin(),tracks.end(),[&](auto&t){return pts-t.seen>400000;}),tracks.end());
  std::array<Channel,2> channels{};json objects=json::array();bool confirmed_crosswalk=false;
  const bool cal=live_camera&&calibrated(width,height);
  for(auto& t:tracks){
   auto b=t.det.box;float cx=(b.x1+b.x2)/2;int confirmations=(t.history&1)+((t.history>>1)&1)+((t.history>>2)&1);
   bool confirmed=confirmations>=2||(t.det.confidence>=.85f&&b.y2>.88f&&(b.y2-b.y1)>.45f);
   if(!confirmed)continue;
   float range=-1;bool relevant=false;
   bool plausible_contact=t.det.name!="pole_bollard"||(b.x2-b.x1)*width<std::max(.001f,b.y2-b.y1)*height*.25f;
   if(cal&&in_footprint(cx,b.y2)&&plausible_contact&&b.x1>0&&b.x2<1&&b.y2<.985f&&b.y2>.1f&&t.det.name!="crosswalk"){
    auto p=project(cx,b.y2);if(std::isfinite(p.second)&&p.second>=calibration.value("min_m",.75f)&&p.second<=calibration.value("max_m",3.f)){
     range=p.second;t.smooth_z=t.smooth_z<0?range:.65f*t.smooth_z+.35f*range;range=t.smooth_z;
     auto left=project(b.x1,b.y2),right=project(b.x2,b.y2);
     relevant=std::isfinite(left.first)&&std::isfinite(right.first)&&std::min(left.first,right.first)<.6f&&std::max(left.first,right.first)>-.6f;
    }
   }
   if(range<0){float half=.10f+.22f*std::clamp((b.y2-.30f)/.7f,0.f,1.f);relevant=b.y2>.55f&&b.x2>.5f-half&&b.x1<.5f+half;}
   std::string band="unknown";
   if(range>=0){float near=calibration.value("near_warning_m",1.5f);band=range<near?"near":range<3.f?"medium":"far";if(t.band=="near"&&range<near*1.15f)band="near";if(t.band=="medium"&&range>=near*.85f&&range<3.45f)band="medium";if(t.band=="far"&&range>=2.55f)band="far";}
   std::string urgency_source=range>=0?"calibrated_ground_plane":"advisory";
   if(range>=0)t.near_reference_height=band=="near"?std::max(.001f,b.y2-b.y1):0;
   else if(t.near_reference_height>0){
    // Losing a visible ground contact must not weaken an already near hazard.
    // Retain qualitative urgency only while fresh tracking still supports a
    // comparable or larger apparent object; never synthesize a metric range.
    if(b.y2-b.y1>=t.near_reference_height*.85f){band="near";urgency_source="tracked_visual_proximity";}
    else t.near_reference_height=0;
   }
   t.band=band;
   std::string side=cx<.4f?"left":cx>.6f?"right":"both";
   if(b.x1<.4f&&b.x2>.6f)side="both";
   else{
    if(t.side=="both"&&cx>.37f&&cx<.63f)side="both";
    if(t.side=="left"&&cx<.43f)side="left";
    if(t.side=="right"&&cx>.57f)side="right";
   }
   t.side=side;
   bool fresh=pts-t.seen<=200000;
   if(t.det.name=="crosswalk"){confirmed_crosswalk|=fresh&&b.y2>.4f;relevant=false;}
   json o={{"track_id",t.id},{"class_name",t.det.name},{"confidence",t.det.confidence},{"box",{std::clamp(b.x1,0.f,1.f),std::clamp(b.y1,0.f,1.f),std::clamp(b.x2,0.f,1.f),std::clamp(b.y2,0.f,1.f)}},{"range_m",range>=0?json(std::round(range*10)/10):json(nullptr)},{"range_source",range>=0?"calibrated_ground_plane":"unavailable"},{"urgency_source",urgency_source},{"band",band},{"side",side},{"relevant",relevant},{"tracking",t.seen!=pts}};objects.push_back(o);
   if(!relevant||!fresh)continue;
   Channel c;c.range_available=range>=0;c.strength=band=="near"?.9f:band=="medium"?.6f:.35f;c.on=band=="near"?160:120;c.off=band=="near"?90:band=="medium"?380:880;c.track=t.id;c.reason=t.det.name;c.band=band;c.pattern="repeating";c.anchor=pts;
   for(int k=0;k<2;k++)if((side=="both"||side==(k==0?"left":"right"))&&c.strength>channels[k].strength)channels[k]=c;
  }
  if(confirmed_crosswalk){crosswalk_seen=pts;if(!crosswalk_present&&pts-last_crosswalk>=5000000){crosswalk_anchor=last_crosswalk=pts;}crosswalk_present=true;}
  if(pts-crosswalk_seen>1500000)crosswalk_present=false;
  if(pts-crosswalk_anchor>=0&&pts-crosswalk_anchor<390000&&channels[0].band!="near"&&channels[1].band!="near"){for(auto&c:channels){c.strength=.35f;c.on=120;c.off=150;c.pulses=2;c.pattern="double";c.reason="crosswalk";c.band="context";c.anchor=crosswalk_anchor;}}
  for(int k=0;k<2;k++){auto&c=channels[k];auto&p=previous[k];if(c.pattern=="repeating"&&c.track==p.track&&c.band==p.band&&c.strength==p.strength)c.anchor=p.anchor;}
  previous=channels;
  return {{"detections",objects},{"haptics",{{"left",channels[0].as_json(pts)},{"right",channels[1].as_json(pts)}}},{"calibrated",cal},{"simulation_only",true}};
 }
};
}
