#include "detector.hpp"
#include "camera.hpp"
#include "recorder.hpp"
#include "haptics.hpp"
#include <opencv2/highgui/highgui.hpp>
#include <opencv2/imgproc.hpp>
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <poll.h>
#include <unistd.h>
#include <signal.h>
#include <fstream>
#include <iostream>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <optional>

using namespace n8;
static std::atomic<bool> alive{true};
static void stop(int){alive=false;}
static json load(const std::string&p){std::ifstream f(p);if(!f)throw std::runtime_error("Cannot read "+p);json j;f>>j;return j;}
static std::vector<uint8_t> read_bytes(const std::string&p){std::ifstream f(p,std::ios::binary);return {std::istreambuf_iterator<char>(f),{}};}
class Server {
 int listener=-1;std::atomic<int> client{-1};std::atomic<bool> run{true};std::thread thread;
 std::mutex mutex;std::deque<std::vector<uint8_t>> queue;std::deque<json> commands;bool waiting_key=true;
 public:
 std::function<void()> on_connect;
 std::function<void(const json&,const std::vector<uint8_t>&)> recording_sink;
 explicit Server(int port){listener=socket(AF_INET,SOCK_STREAM,0);int one=1;setsockopt(listener,SOL_SOCKET,SO_REUSEADDR,&one,sizeof(one));sockaddr_in a{};a.sin_family=AF_INET;a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);a.sin_port=htons(port);if(bind(listener,(sockaddr*)&a,sizeof(a))||listen(listener,2))throw std::runtime_error("Cannot listen on board port");}
 void start(){thread=std::thread([this]{loop();});}
 void finish(){run=false;shutdown(listener,SHUT_RDWR);if(client>=0)shutdown(client,SHUT_RDWR);if(thread.joinable())thread.join();}
 ~Server(){finish();close(listener);}
 bool connected(){return client>=0;}
 void send(json h,std::vector<uint8_t>b={}){
  h["protocol_version"]=1;bool key=false;for(size_t i=0;i+4<b.size();i++)if(b[i]==0&&b[i+1]==0&&(b[i+2]==1||(b[i+2]==0&&b[i+3]==1))){int offset=b[i+2]==1?3:4;if(i+offset<b.size()&&(b[i+offset]&31)==5)key=true;}
  if(h.value("kind","")=="video")h["keyframe"]=key;
  if(recording_sink)recording_sink(h,b);
  if(!connected())return;
  std::string s=h.dump();std::vector<uint8_t> packet(8+s.size()+b.size());uint32_t a=htonl(s.size()),c=htonl(b.size());memcpy(packet.data(),&a,4);memcpy(packet.data()+4,&c,4);memcpy(packet.data()+8,s.data(),s.size());if(!b.empty())memcpy(packet.data()+8+s.size(),b.data(),b.size());
  bool request=false;{std::lock_guard<std::mutex> l(mutex);if(queue.size()>=48){queue.clear();waiting_key=true;request=true;}if(h.value("kind","")=="video"&&waiting_key&&!key){request=true;}else{if(key)waiting_key=false;queue.push_back(std::move(packet));}}
  if(request&&on_connect)on_connect();
 }
 std::optional<json> command(){std::lock_guard<std::mutex>l(mutex);if(commands.empty())return {};auto c=commands.front();commands.pop_front();return c;}
 private:
 void loop(){std::vector<uint8_t> pending,incoming;size_t sent=0;int current=-1;
  while(run){pollfd p[2]={{listener,POLLIN,0},{current,short(POLLIN|(pending.empty()?0:POLLOUT)),0}};
   {std::lock_guard<std::mutex> l(mutex);if(pending.empty()&&!queue.empty()){pending=std::move(queue.front());queue.pop_front();sent=0;p[1].events|=POLLOUT;}}
   poll(p,2,20);
   if(p[0].revents&POLLIN){int next=accept(listener,nullptr,nullptr);if(next>=0){if(current>=0)close(current);current=next;int one=1;setsockopt(current,IPPROTO_TCP,TCP_NODELAY,&one,sizeof(one));client=current;pending.clear();incoming.clear();{std::lock_guard<std::mutex>l(mutex);queue.clear();waiting_key=true;}if(on_connect)on_connect();}}
   bool failed=(p[1].revents&(POLLERR|POLLHUP|POLLNVAL))!=0;
   if(current>=0&&(p[1].revents&POLLIN)){uint8_t b[8192];int n=recv(current,b,sizeof(b),MSG_DONTWAIT);if(n<=0){if(n==0||errno!=EAGAIN)failed=true;}else{incoming.insert(incoming.end(),b,b+n);if(incoming.size()>65536)failed=true;while(incoming.size()>=8&&!failed){uint32_t h,payload;memcpy(&h,incoming.data(),4);memcpy(&payload,incoming.data()+4,4);h=ntohl(h);payload=ntohl(payload);if(h>32768||payload!=0){failed=true;break;}if(incoming.size()<8+h)break;try{json c=json::parse(incoming.begin()+8,incoming.begin()+8+h);std::lock_guard<std::mutex>l(mutex);if(commands.size()<16)commands.push_back(c);}catch(...){failed=true;}incoming.erase(incoming.begin(),incoming.begin()+8+h);}}}
   if(current>=0&&(p[1].revents&POLLOUT)&&!pending.empty()){int n=::send(current,pending.data()+sent,pending.size()-sent,MSG_DONTWAIT|MSG_NOSIGNAL);if(n>0){sent+=n;if(sent==pending.size())pending.clear();}else if(errno!=EAGAIN)failed=true;}
   if(failed&&current>=0){close(current);current=-1;client=-1;pending.clear();incoming.clear();std::lock_guard<std::mutex>l(mutex);queue.clear();}
  }if(current>=0)close(current);client=-1;
 }
};
int main(int argc,char**argv){
 signal(SIGINT,stop);signal(SIGTERM,stop);signal(SIGPIPE,SIG_IGN);
 std::string root=".",fixture,output,batch,image_dir;int repeat=1,port=9000;bool no_camera=false,field_mode=false,motor_test=false,motor_stop=false;
 for(int i=1;i<argc;i++){std::string a=argv[i];if(a=="--root"&&i+1<argc)root=argv[++i];else if(a=="--fixture"&&i+1<argc)fixture=argv[++i];else if(a=="--batch"&&i+1<argc)batch=argv[++i];else if(a=="--image-dir"&&i+1<argc)image_dir=argv[++i];else if(a=="--output"&&i+1<argc)output=argv[++i];else if(a=="--repeat"&&i+1<argc)repeat=std::max(1,atoi(argv[++i]));else if(a=="--port"&&i+1<argc)port=atoi(argv[++i]);else if(a=="--no-camera")no_camera=true;else if(a=="--field")field_mode=true;else if(a=="--test-motors")motor_test=true;else if(a=="--stop-motors")motor_stop=true;else{std::cerr<<"Unknown argument "<<a<<std::endl;return 2;}}
 try{
  json haptic_config=json::object();{std::ifstream f(root+"/haptics.json");if(f)f>>haptic_config;}
  if(motor_test)return test_motors(haptic_config);
  if(motor_stop)return stop_motors(haptic_config);
  json manifest=load(root+"/model.json");Detector detector(root+"/model.rknn",manifest);json calibration=json::object();{std::ifstream f(root+"/calibration.json");if(f)f>>calibration;}Policy policy(calibration);
  if(!batch.empty()){
   if(output.empty())throw std::runtime_error("Batch mode requires --output");
   if(image_dir.empty())image_dir=root+"/assets";
   std::ofstream log(output);if(!log)throw std::runtime_error("Cannot create batch output");
   unsigned processed=0,errors=0;
   for(auto& item:load(batch)){
    json row={{"key",item.at("key")}};
    try{std::string file=item.at("file");if(file.find("..")!=std::string::npos||file.find('/')!=std::string::npos)throw std::runtime_error("Batch file must be a basename");
     auto bgr=cv::imread(image_dir+"/"+file);if(bgr.empty())throw std::runtime_error("Image decode failed");cv::Mat rgb;cv::cvtColor(bgr,rgb,cv::COLOR_BGR2RGB);
     auto detections=detector.run(rgb);json objects=json::array();for(auto&d:detections)objects.push_back({{"class_name",d.name},{"confidence",d.confidence},{"box",{d.box.x1,d.box.y1,d.box.x2,d.box.y2}}});
     row["detections"]=objects;row["width"]=rgb.cols;row["height"]=rgb.rows;row["inference_ms"]=detector.inference_ms;row["preprocess_ms"]=detector.preprocess_ms;row["postprocess_ms"]=detector.postprocess_ms;processed++;
    }catch(const std::exception&e){row["error"]=e.what();errors++;}
    log<<row.dump()<<'\n';if((processed+errors)%25==0)log.flush();
   }
   log<<json({{"kind","summary"},{"processed",processed},{"errors",errors},{"model",detector.describe()},{"on_device",true},{"backend","rknn-int8-native-rv1106"}}).dump()<<'\n';return errors?1:0;
  }
  if(!fixture.empty()){
   auto bgr=cv::imread(fixture);if(bgr.empty())throw std::runtime_error("Cannot decode fixture JPEG");cv::Mat rgb;cv::cvtColor(bgr,rgb,cv::COLOR_BGR2RGB);json frames=json::array();
   for(int i=0;i<repeat+3;i++){auto start=now_us();auto ds=detector.run(rgb);auto result=policy.step(ds,start,rgb.cols,rgb.rows,false);result["inference_ms"]=detector.inference_ms;result["preprocess_ms"]=detector.preprocess_ms;result["postprocess_ms"]=detector.postprocess_ms;if(i>=3)frames.push_back(result);}
   json report={{"model",detector.describe()},{"frames",frames},{"on_device",true}};if(output.empty())std::cout<<report.dump(2)<<std::endl;else{std::ofstream f(output);f<<report.dump(2);}return 0;
  }
  json field=json::object();if(field_mode){field=load(root+"/field.json");if(!field.value("enabled",false)||no_camera)throw std::runtime_error("Field recording is not armed or camera is unavailable");}
  std::string boot;{std::ifstream f("/proc/sys/kernel/random/boot_id");f>>boot;}boot=boot.substr(0,8);
  std::string session=(field_mode?"field-"+boot+"-":"")+std::to_string(now_us());Server server(port);std::mutex fm;std::condition_variable cv;std::optional<Frame> latest;std::atomic<int> source{0};std::atomic<uint64_t> generation{0};std::string asset,asset_identifier;std::mutex source_mutex;
  json assets=json::array();{std::ifstream f(root+"/assets.json");if(f)f>>assets;}
  bool metric_enabled=!field_mode||field.value("ranging_mode",std::string("advisory"))=="fixed_mount";
  json hello_message={{"kind","hello"},{"protocol_version",1},{"session_id",session},{"board","Luckfox Pico Max / RV1106"},{"camera_available",!no_camera},{"model",detector.describe()},{"assets",assets},{"calibration",calibration},{"ranging_mode",metric_enabled?"fixed_mount":"advisory"},{"field_mode",field_mode},{"simulation_only",!haptic_config.value("enabled",false)}};
  hello_message["encoder"]={{"codec","h264"},{"width",960},{"height",540},{"fps",25},{"bitrate_kbps",field_mode?std::clamp(field.value("video_bitrate_kbps",1024),512,2048):2048},{"gop",25}};
  hello_message["recorder_layout_version"]=2;
  if(field_mode)hello_message["field_recording_settings"]=field;
  std::unique_ptr<SessionRecorder> recorder;
  if(field_mode){std::string path=field.value("recording_directory",std::string("/mnt/sdcard/navig8/recordings"));if(path!="/mnt/sdcard/navig8/recordings")throw std::runtime_error("Unexpected field recording directory");recorder.reset(new SessionRecorder(path,session,hello_message,field));server.recording_sink=[&](const json&h,const std::vector<uint8_t>&b){recorder->push(h,b);};}
  std::unique_ptr<Camera> camera;
  auto send_locked=[&](json h,std::vector<uint8_t>b){h["session_id"]=session;h["source"]=source==0?"live":"board-image";h["source_generation"]=generation.load();server.send(std::move(h),std::move(b));};
  auto packet=[&](json h,std::vector<uint8_t>b){std::lock_guard<std::mutex>l(source_mutex);if(h.value("kind","")=="video"&&source!=0)return;send_locked(std::move(h),std::move(b));};
  if(!no_camera)camera.reset(new Camera(960,540,[&](Frame f){std::lock_guard<std::mutex>l(fm);latest=std::move(f);cv.notify_one();},packet,detector.dma_camera(),field_mode?std::clamp(field.value("video_bitrate_kbps",1024),512,2048):2048));
  Haptics motors(haptic_config);
  auto hello=[&]{server.send(hello_message);if(camera)camera->keyframe();};server.on_connect=hello;server.start();
  std::thread worker([&]{uint64_t seen_generation=~uint64_t(0),image_id=0;int64_t last_stats=now_us();unsigned count=0;double sum=0;
   while(alive){try{
    if(generation!=seen_generation){policy.reset();motors.quiet();seen_generation=generation;}
    Frame frame;std::vector<uint8_t> image_bytes;std::string current_asset;
    if(source==0){std::unique_lock<std::mutex>l(fm);cv.wait_for(l,std::chrono::milliseconds(200),[&]{return latest.has_value()||!alive;});if(!latest)continue;frame=std::move(*latest);latest.reset();}
    else{std::lock_guard<std::mutex>l(source_mutex);current_asset=asset_identifier;if(asset.empty()){usleep(100000);continue;}cv::Mat bgr=cv::imread(root+"/assets/"+asset);if(bgr.empty())throw std::runtime_error("Cannot decode registered asset");cv::cvtColor(bgr,frame.pixels,cv::COLOR_BGR2RGB);frame.rgb=true;frame.id=++image_id;frame.pts=frame.dequeue_pts=now_us();image_bytes=read_bytes(root+"/assets/"+asset);}
    if(generation!=seen_generation)continue;
    int image_width=frame.pixels.cols,image_height=frame.rgb?frame.pixels.rows:frame.pixels.rows*2/3;
    auto begin=now_us();cv::Mat rgb;if(frame.rgb)rgb=frame.pixels;else if(frame.dma_fd<0)cv::cvtColor(frame.pixels,rgb,cv::COLOR_YUV2RGB_NV12);auto color_done=now_us();
    auto ds=frame.dma_fd>=0?detector.run_nv12(frame.dma_fd,frame.pixels.data,image_width,image_height,frame.dma_width_stride,frame.dma_height_stride):detector.run(rgb);
    // Source changes may occur during inference. Publish only while holding
    // the same source lock used by switching, after checking the generation.
    std::unique_lock<std::mutex>publish_lock(source_mutex);
    if(generation!=seen_generation)continue;
    auto result=policy.step(ds,frame.pts,image_width,image_height,source==0&&metric_enabled);auto done=now_us();
    // Only the live camera moves the motors. A test image says nothing about the wearer's surroundings.
    if(source==0)motors.request(result["haptics"]);
    result["haptic_output"]=motors.status();result["simulation_only"]=!motors.ready();
    result["kind"]="state";result["frame_id"]=frame.id;result["capture_pts_us"]=frame.pts;result["decision_pts_us"]=done;result["timestamp_source"]=frame.timestamp_source;result["width"]=image_width;result["height"]=image_height;result["asset_id"]=current_asset;result["preprocessing"]=detector.preprocessing_report();
    if(recorder)result["field_recording"]=recorder->status();
    result["timings"]={{"inference_ms",detector.inference_ms},{"preprocess_ms",detector.preprocess_ms},{"queue_wait_ms",(begin-frame.dequeue_pts)/1000.},{"color_ms",(color_done-begin)/1000.},{"postprocess_ms",detector.postprocess_ms},{"capture_to_decision_ms",(done-frame.pts)/1000.}};
    send_locked(result,{});
    if(frame.rgb)send_locked({{"kind","image"},{"frame_id",frame.id},{"capture_pts_us",frame.pts},{"width",rgb.cols},{"height",rgb.rows},{"asset_id",current_asset},{"codec","jpeg"}},std::move(image_bytes));
    count++;sum+=detector.inference_ms;if(done-last_stats>1000000){send_locked({{"kind","stats"},{"board_pts_us",done},{"decision_fps",count*1e6/double(done-last_stats)},{"inference_ms",sum/count}},{});last_stats=done;count=0;sum=0;}
    publish_lock.unlock();
    if(frame.rgb)usleep(100000);
   }catch(const std::exception&e){packet({{"kind","error"},{"message",e.what()}},{});usleep(100000);}}
  });
  std::cout<<"NAVIG8_READY port="<<port<<std::endl;
  while(alive){if(auto command=server.command()){try{std::string op=command->value("op","");if(op=="hello")hello();else if(op=="keyframe"){if(camera)camera->keyframe();}else if(op=="source"){
     std::string mode=command->value("mode","live"),id=command->value("asset_id","");if(mode=="live"&&no_camera)throw std::runtime_error("Camera unavailable in test-only mode");
     std::lock_guard<std::mutex>source_lock(source_mutex);
     bool found=false;for(auto&a:assets)if(a.value("id","")==id&&a.value("file","").find('/')==std::string::npos&&a.value("file","").find("..") ==std::string::npos){asset=a["file"].get<std::string>();asset_identifier=id;found=true;}
     if(mode!="live"&&!found)throw std::runtime_error("Unknown asset");source=mode=="live"?0:1;generation++;{std::lock_guard<std::mutex>l(fm);latest.reset();}if(camera)camera->set_streaming(source==0);send_locked({{"kind","source_changed"},{"mode",mode},{"asset_id",id}},{});
    }else if(op=="field_finish"){if(recorder)recorder->stop("user_stopped");}
    else if(op=="stop")alive=false;else throw std::runtime_error("Unknown command");
   }catch(const std::exception&e){packet({{"kind","error"},{"message",e.what()}},{});}}
   usleep(10000);
  }server.finish();cv.notify_all();worker.join();if(camera)camera->stop_capture();{std::lock_guard<std::mutex>l(fm);latest.reset();}camera.reset();if(recorder)recorder->stop();return 0;
 }catch(const std::exception&e){std::cerr<<"NAVIG8_FATAL "<<e.what()<<std::endl;return 1;}
}
