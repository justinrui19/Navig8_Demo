#include "recorder.hpp"
#include <arpa/inet.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <dirent.h>
#include <fcntl.h>
#include <unistd.h>
#include <chrono>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace n8 {
static int64_t tick(){return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
static void sync_directory(const std::string& path){int fd=open(path.c_str(),O_RDONLY|O_DIRECTORY);if(fd<0)throw std::runtime_error("Cannot open recording directory for flush");int result=fsync(fd);if(!result)result=syscall(SYS_syncfs,fd);close(fd);if(result)throw std::runtime_error("Recording filesystem flush failed");}
static void directory(const std::string& path){struct stat s{};if(lstat(path.c_str(),&s)==0){if(!S_ISDIR(s.st_mode))throw std::runtime_error("Recording root is not a directory");return;}if(mkdir(path.c_str(),0755))throw std::runtime_error("Cannot create recording directory");sync_directory(path.substr(0,path.find_last_of('/')));}
static uint64_t bytes_in(const std::string& path,int depth=0){
 uint64_t sum=0;DIR*d=opendir(path.c_str());if(!d)return 0;
 while(auto*e=readdir(d)){std::string name=e->d_name;if(name=="."||name=="..")continue;struct stat s{};std::string p=path+"/"+name;if(lstat(p.c_str(),&s))continue;if(S_ISREG(s.st_mode))sum+=s.st_size;else if(S_ISDIR(s.st_mode)&&depth==0)sum+=bytes_in(p,1);}
 closedir(d);return sum;
}
static void write_all(int fd,const void*data,size_t size){auto*p=static_cast<const uint8_t*>(data);while(size){ssize_t n=write(fd,p,size);if(n<0&&errno==EINTR)continue;if(n<=0)throw std::runtime_error("SD recording write failed");p+=n;size-=n;}}
static void manifest(const std::string& path,const json& value){
 std::string raw=value.dump(2),temp=path+".tmp";int fd=open(temp.c_str(),O_WRONLY|O_CREAT|O_TRUNC,0644);if(fd<0)throw std::runtime_error("Cannot write recording manifest");
 try{write_all(fd,raw.data(),raw.size());if(fsync(fd))throw std::runtime_error("Manifest flush failed");close(fd);fd=-1;if(rename(temp.c_str(),path.c_str()))throw std::runtime_error("Manifest rename failed");sync_directory(path.substr(0,path.find_last_of('/')));}catch(...){if(fd>=0)close(fd);throw;}
}
SessionRecorder::SessionRecorder(std::string directory_path,std::string session_id,json hello,json settings):root(std::move(directory_path)),session(std::move(session_id)),metadata(std::move(hello)),config(std::move(settings)){
 queue_limit=std::clamp(config.value("queue_mib",4),1,8)*1024*1024;
 health={{"enabled",true},{"state","waiting_for_keyframe"},{"session_id",session},{"segments",0},{"bytes_written",0}};
 directory(root);thread=std::thread([this]{loop();});
}
SessionRecorder::~SessionRecorder(){stop();}
void SessionRecorder::push(const json& h,const std::vector<uint8_t>& payload){
 std::string kind=h.value("kind","");if(kind!="video"&&kind!="state"&&kind!="stats"&&kind!="error"&&kind!="source_changed")return;
 std::lock_guard<std::mutex> lock(mutex);if(!accepting)return;
 size_t size=h.dump().size()+payload.size()+16;
 if(size>4194304+65536||queued+size>queue_limit){accepting=false;stopping=true;stop_reason="queue_overflow";health["state"]="stopping";health["error"]=stop_reason;ready.notify_one();return;}
 queue.push_back({tick(),h,payload,size});queued+=size;ready.notify_one();
}
void SessionRecorder::stop(const std::string& reason){
 {std::lock_guard<std::mutex> lock(mutex);if(!stopping)stop_reason=reason;accepting=false;stopping=true;}ready.notify_one();if(thread.joinable())thread.join();
}
json SessionRecorder::status()const{std::lock_guard<std::mutex> lock(mutex);auto result=health;result["queued_bytes"]=queued;return result;}
void SessionRecorder::loop(){
 int fd=-1;std::string folder;json current;unsigned segment=0;int64_t began=0,last_sync=0,last_space=0;uint64_t written=0,total=bytes_in(root);bool waiting=true;
 const int64_t segment_us=std::clamp(config.value("segment_seconds",60),10,300)*1000000LL;
 const uint64_t reserve=uint64_t(std::clamp(config.value("reserve_mib",100),32,1024))*1024*1024;
 const uint64_t budget=uint64_t(std::clamp(config.value("max_total_mib",256),16,8192))*1024*1024;
 const int64_t limit_us=std::clamp(config.value("max_minutes",90),1,240)*60000000LL;
 auto publish=[&](const std::string& state){std::lock_guard<std::mutex> lock(mutex);health["state"]=state;health["segments"]=segment;health["bytes_written"]=written;health["current_segment"]=folder;};
 auto packet=[&](int64_t stamp,const json& h,const std::vector<uint8_t>& data){
  std::string raw=h.dump();if(raw.size()>65536||data.size()>4194304)throw std::runtime_error("Invalid recording packet size");
  uint8_t time_bytes[8];for(int i=0;i<8;i++)time_bytes[i]=uint64_t(stamp)>>(56-i*8);uint32_t lengths[2]={htonl(raw.size()),htonl(data.size())};
  write_all(fd,time_bytes,8);write_all(fd,lengths,8);write_all(fd,raw.data(),raw.size());if(!data.empty())write_all(fd,data.data(),data.size());
  auto count=raw.size()+data.size()+16;written+=count;total+=count;current["bytes"]=current.value("bytes",uint64_t(0))+count;current["last_arrival_pts_us"]=stamp;
 };
 auto finish=[&](const std::string& reason,bool complete){
  if(fd<0)return;if(fsync(fd))throw std::runtime_error("Recording flush failed");close(fd);fd=-1;
  current["complete"]=complete;current["stop_reason"]=reason;current["duration_s"]=(current.value("last_arrival_pts_us",began)-began)/1e6;
  // Keep the media's FAT directory entry stable across finalization. A clean
  // close is represented by metadata, without renaming the large data file.
  manifest(folder+"/manifest.json",current);waiting=true;
 };
 try{
  int64_t first=0;
  for(;;){Item item;
   {std::unique_lock<std::mutex> lock(mutex);ready.wait(lock,[&]{return stopping||!queue.empty();});if(queue.empty()&&stopping)break;item=std::move(queue.front());queue.pop_front();queued-=item.size;}
   if(!first)first=item.stamp;
   if(item.stamp-first>limit_us)throw std::runtime_error("duration_limit");
   if(total+item.size>budget)throw std::runtime_error("recording_budget_reached");
   if(item.stamp-last_space>1000000||last_space==0){struct statvfs space{};if(statvfs(root.c_str(),&space))throw std::runtime_error("Cannot inspect SD free space");if(uint64_t(space.f_bavail)*space.f_frsize<reserve+queue_limit)throw std::runtime_error("low_storage");last_space=item.stamp;}
   std::string kind=item.header.value("kind","");
   if(kind=="source_changed"&&item.header.value("mode","")!="live"){finish("source_changed",true);publish("waiting_for_live_camera");continue;}
   if(item.header.value("source","")!="live")continue;
   const bool key=kind=="video"&&item.header.value("keyframe",false);
   if(fd>=0&&key&&item.stamp-began>=segment_us)finish("segment_boundary",true);
   if(waiting){
    if(!key)continue;
    folder=root+"/"+session+"-"+std::to_string(++segment);if(mkdir(folder.c_str(),0755))throw std::runtime_error("Recording segment already exists or cannot be created");
    sync_directory(root);
    fd=open((folder+"/session.n8").c_str(),O_WRONLY|O_CREAT|O_EXCL,0644);if(fd<0)throw std::runtime_error("Cannot create recording segment");began=last_sync=item.stamp;waiting=false;
    current={{"id",session+"-"+std::to_string(segment)},{"recording_session_id",session},{"segment",segment},{"layout_version",2},{"source","live"},{"origin","device-field"},{"file","session.n8"},{"complete",false},{"started_arrival_pts_us",began},{"model",metadata.value("model",json::object())},{"calibration",metadata.value("calibration",json::object())},{"ranging_mode",metadata.value("ranging_mode","advisory")},{"simulation_only",true},{"clock","board_monotonic; wall clock is not assumed correct"}};
    current["settings"]=config;current["encoder"]=metadata.value("encoder",json::object());
    manifest(folder+"/manifest.json",current);packet(item.stamp,metadata,{});publish("recording");
   }
   packet(item.stamp,item.header,item.payload);
   if(kind=="video")current["video_frames"]=current.value("video_frames",0)+1;
   if(kind=="state"){current["decision_frames"]=current.value("decision_frames",0)+1;if(!item.header.value("simulation_only",true))current["simulation_only"]=false;}
   if(item.stamp-last_sync>=2000000){if(fsync(fd))throw std::runtime_error("Recording flush failed");manifest(folder+"/manifest.json",current);last_sync=item.stamp;publish("recording");}
  }
  std::string reason;{std::lock_guard<std::mutex> lock(mutex);reason=stop_reason;}
  finish(reason,reason!="queue_overflow");publish(reason=="clean_shutdown"||reason=="user_stopped"?"stopped":"incomplete");
 }catch(const std::exception&e){
  std::string reason=e.what();try{finish(reason,false);}catch(...){if(fd>=0)close(fd);}
  std::lock_guard<std::mutex> lock(mutex);accepting=false;stopping=true;queue.clear();queued=0;health["state"]="stopped_with_error";health["error"]=reason;health["bytes_written"]=written;std::cerr<<"NAVIG8_RECORDING_STOPPED "<<reason<<std::endl;
 }
}
}
