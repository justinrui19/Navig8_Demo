#include "recorder.hpp"
#include <arpa/inet.h>
#include <sys/stat.h>
#include <unistd.h>
#include <dirent.h>
#include <chrono>
#include <fstream>
#include <iostream>
#include <stdexcept>
using namespace n8;
static void expect(bool condition,const char* message){if(!condition)throw std::runtime_error(message);}
static void clean(const std::string& path){DIR*d=opendir(path.c_str());if(!d)return;while(auto*e=readdir(d)){std::string n=e->d_name;if(n=="."||n=="..")continue;std::string p=path+"/"+n;struct stat s{};lstat(p.c_str(),&s);if(S_ISDIR(s.st_mode))clean(p);else unlink(p.c_str());}closedir(d);rmdir(path.c_str());}
int main(){char path[]="/tmp/navig8-recorder-test-XXXXXX";auto*made=mkdtemp(path);expect(made,"mkdtemp failed");std::string root=made;
 try{
  json hello={{"kind","hello"},{"protocol_version",1},{"session_id","test"},{"model",{{"id","synthetic-framing-test"}}}};
  json config={{"queue_mib",1},{"reserve_mib",32},{"max_total_mib",16}};
  json video={{"kind","video"},{"protocol_version",1},{"session_id","test"},{"source","live"},{"keyframe",true},{"capture_pts_us",1000000}};
  {
   SessionRecorder recorder(root,"test",hello,config);
   auto delta=video;delta["keyframe"]=false;recorder.push(delta,{1,2,3});
   recorder.push(video,{0,0,0,1,0x65,1});
   recorder.push({{"kind","state"},{"source","live"},{"capture_pts_us",1000000}},{});
   recorder.stop();expect(recorder.status()["state"]=="stopped","clean stop failed");
  }
  std::ifstream manifest_file(root+"/test-1/manifest.json");json manifest;manifest_file>>manifest;
  expect(manifest["complete"]==true&&manifest["video_frames"]==1&&manifest["decision_frames"]==1,"recording counts or manifest incorrect");
  std::ifstream stream(root+"/test-1/session.n8",std::ios::binary);unsigned count=0;
  while(stream.peek()!=EOF){uint8_t stamp[8];uint32_t sizes[2];stream.read(reinterpret_cast<char*>(stamp),8);stream.read(reinterpret_cast<char*>(sizes),8);auto nh=ntohl(sizes[0]),nb=ntohl(sizes[1]);expect(nh>0&&nh<=65536&&nb<=4194304,"packet bounds broken");std::string raw(nh,' ');stream.read(raw.data(),nh);json h=json::parse(raw);stream.ignore(nb);expect(bool(stream),"truncated clean recording");if(count==0)expect(h["kind"]=="hello","segment metadata missing");if(count==1)expect(h["keyframe"]==true,"segment began with delta frame");count++;}
  expect(count==3,"unexpected recording packet count");
  {
   auto settings=config;settings["segment_seconds"]=10;SessionRecorder recorder(root,"rotation",hello,settings);
   recorder.push(video,{0,0,0,1,0x65});
   for(int n=0;n<100&&recorder.status()["state"]!="recording";n++)std::this_thread::sleep_for(std::chrono::milliseconds(5));
   std::this_thread::sleep_for(std::chrono::milliseconds(10030));
   auto delta=video;delta["keyframe"]=false;recorder.push(delta,{0,0,0,1,0x41});recorder.push(video,{0,0,0,1,0x65});
   recorder.push({{"kind","state"},{"source","live"},{"capture_pts_us",1000000},{"simulation_only",false}},{});recorder.stop();
   std::ifstream first(root+"/rotation-1/manifest.json"),second(root+"/rotation-2/manifest.json");json a,b;first>>a;second>>b;
   expect(a["video_frames"]==2&&b["video_frames"]==1&&a["stop_reason"]=="segment_boundary"&&a["complete"]==true&&b["complete"]==true,"segment rotation cut before a keyframe or lost a frame");
   expect(a["simulation_only"]==true&&b["simulation_only"]==false,"recording does not say whether the motors were driven");
  }
  {
   SessionRecorder recorder(root,"overflow",hello,config);recorder.push(video,{0,0,0,1,0x65});
   for(int n=0;n<100&&recorder.status()["state"]!="recording";n++)std::this_thread::sleep_for(std::chrono::milliseconds(5));
   recorder.push(video,std::vector<uint8_t>(2*1024*1024,1));recorder.stop();
   expect(recorder.status()["error"]=="queue_overflow","unbounded recording queue");
  }
  std::ifstream damaged(root+"/overflow-1/manifest.json");damaged>>manifest;expect(manifest["complete"]==false&&manifest["stop_reason"]=="queue_overflow","incomplete recording mislabelled");
  expect(access((root+"/overflow-1/session.n8").c_str(),F_OK)==0,"recoverable incomplete file missing");
  clean(root);std::cout<<"PASS: asynchronous recording, keyframe start, bounded queue, metadata, recoverable incomplete tail\n";
 }catch(...){clean(root);throw;}
}
