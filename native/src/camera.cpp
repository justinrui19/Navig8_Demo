// Camera initialization adapted from LuckfoxTECH's RKMPI examples.
// Rockchip interfaces remain subject to their upstream licenses; see THIRD-PARTY.md.
#include "camera.hpp"
#include "detector.hpp"
#include "sample_comm.h"
#include <stdexcept>
#include <iostream>
#include <cstring>
#include <mutex>
#include <map>
#include <cmath>
namespace n8 {
static void ck(int rc,const char* s){if(rc!=RK_SUCCESS)throw std::runtime_error(std::string(s)+" failed: "+std::to_string(rc));}
struct Camera::Impl {
 struct HeldFrame {VIDEO_FRAME_INFO_S value;explicit HeldFrame(const VIDEO_FRAME_INFO_S&v):value(v){}~HeldFrame(){RK_MPI_VI_ReleaseChnFrame(0,0,&value);}};
 int w,h,bitrate=2048;std::atomic<bool> running{true},streaming{true};bool isp=false,sys=false,vi=false,dev=false,venc=false;
 std::thread capture,encode;std::function<void(Frame)> frame_cb;std::function<void(json,std::vector<uint8_t>)> video_cb;
 std::mutex meta_mutex;std::map<uint64_t,json> meta;uint64_t counter=0;unsigned debug_count=0;
 bool dma_frames=false;
 Impl(int width,int height,decltype(frame_cb) f,decltype(video_cb) v):w(width),h(height),frame_cb(f),video_cb(v){}
 void init(){
  ck(SAMPLE_COMM_ISP_Init(0,RK_AIQ_WORKING_MODE_NORMAL,RK_FALSE,"/oem/usr/share/iqfiles"),"ISP init");isp=true;ck(SAMPLE_COMM_ISP_Run(0),"ISP run");
  ck(RK_MPI_SYS_Init(),"SYS init");sys=true;
  VI_DEV_ATTR_S da{};int rc=RK_MPI_VI_GetDevAttr(0,&da);if(rc==RK_ERR_VI_NOT_CONFIG)ck(RK_MPI_VI_SetDevAttr(0,&da),"VI dev attr");else ck(rc,"VI get attr");
  ck(RK_MPI_VI_EnableDev(0),"VI enable dev");dev=true;VI_DEV_BIND_PIPE_S bp{};bp.u32Num=1;bp.PipeId[0]=0;ck(RK_MPI_VI_SetDevBindPipe(0,&bp),"VI bind pipe");
  VI_CHN_ATTR_S a{};a.stIspOpt.u32BufCount=4;a.stIspOpt.enMemoryType=VI_V4L2_MEMORY_TYPE_DMABUF;a.stSize.u32Width=w;a.stSize.u32Height=h;a.enPixelFormat=RK_FMT_YUV420SP;a.enCompressMode=COMPRESS_MODE_NONE;a.u32Depth=2;
  ck(RK_MPI_VI_SetChnAttr(0,0,&a),"VI attr");ck(RK_MPI_VI_EnableChn(0,0),"VI enable channel");vi=true;
  VENC_CHN_ATTR_S e{};e.stVencAttr.enType=RK_VIDEO_ID_AVC;e.stVencAttr.enPixelFormat=RK_FMT_YUV420SP;e.stVencAttr.u32Profile=66;e.stVencAttr.u32PicWidth=w;e.stVencAttr.u32PicHeight=h;e.stVencAttr.u32VirWidth=w;e.stVencAttr.u32VirHeight=h;e.stVencAttr.u32StreamBufCnt=3;e.stVencAttr.u32BufSize=w*h;
  e.stRcAttr.enRcMode=VENC_RC_MODE_H264CBR;e.stRcAttr.stH264Cbr.u32BitRate=bitrate;e.stRcAttr.stH264Cbr.u32Gop=25;
  e.stRcAttr.stH264Cbr.u32SrcFrameRateNum=25;e.stRcAttr.stH264Cbr.u32SrcFrameRateDen=1;e.stRcAttr.stH264Cbr.fr32DstFrameRateNum=25;e.stRcAttr.stH264Cbr.fr32DstFrameRateDen=1;
  e.stGopAttr.enGopMode=VENC_GOPMODE_NORMALP;
  ck(RK_MPI_VENC_CreateChn(0,&e),"VENC create");venc=true;VENC_RECV_PIC_PARAM_S recv{};recv.s32RecvPicNum=-1;ck(RK_MPI_VENC_StartRecvFrame(0,&recv),"VENC start");
  capture=std::thread([this]{capture_loop();});encode=std::thread([this]{encode_loop();});
 }
 void capture_loop(){
  while(running){VIDEO_FRAME_INFO_S v{};if(RK_MPI_VI_GetChnFrame(0,0,&v,200)!=RK_SUCCESS)continue;
   bool transferred=false;
   try{int64_t dequeue=now_us(),original=v.stVFrame.u64PTS;bool valid=original>0&&std::abs(dequeue-original)<5000000;int64_t pts=valid?original:dequeue;uint64_t id=++counter;
    if(streaming){
     {std::lock_guard<std::mutex> l(meta_mutex);meta[v.stVFrame.u64PTS]={{"frame_id",id},{"capture_pts_us",pts},{"dequeue_pts_us",dequeue},{"timestamp_source",valid?"camera":"dequeue"},{"width",w},{"height",h}};while(meta.size()>80)meta.erase(meta.begin());}
     // SendFrame retains the media buffer; release this VI reference on every path.
     int send_rc=RK_MPI_VENC_SendFrame(0,&v,20);
     if(send_rc!=RK_SUCCESS&&counter<10)std::cerr<<"VENC send failed "<<send_rc<<std::endl;
     auto* src=static_cast<uint8_t*>(RK_MPI_MB_Handle2VirAddr(v.stVFrame.pMbBlk));
     int sw=v.stVFrame.u32VirWidth,sh=v.stVFrame.u32VirHeight;
     if(!src||sw<w||sh<h)throw std::runtime_error("Invalid NV12 camera stride");
     Frame f;f.id=id;f.pts=pts;f.dequeue_pts=dequeue;f.timestamp_source=valid?"camera":"dequeue";
     if(dma_frames){
      f.dma_fd=RK_MPI_MB_Handle2Fd(v.stVFrame.pMbBlk);if(f.dma_fd<0)throw std::runtime_error("Camera DMA descriptor unavailable");
      auto owner=std::make_shared<HeldFrame>(v);transferred=true;f.owner=owner;
      f.dma_width_stride=sw;f.dma_height_stride=sh;f.pixels=cv::Mat(h+h/2,w,CV_8UC1,src,sw);
     }else{
      f.pixels.create(h+h/2,w,CV_8UC1);
      for(int y=0;y<h;y++)std::memcpy(f.pixels.ptr(y),src+y*sw,w);
      for(int y=0;y<h/2;y++)std::memcpy(f.pixels.ptr(h+y),src+sw*sh+y*sw,w);
     }
     frame_cb(std::move(f));
    }
   }catch(const std::exception&e){std::cerr<<"capture: "<<e.what()<<std::endl;}
   if(!transferred)RK_MPI_VI_ReleaseChnFrame(0,0,&v);
  }
 }
 void encode_loop(){
  while(running){VENC_PACK_S packs[8]{};VENC_STREAM_S s{};s.pstPack=packs;s.u32PackCount=8;if(RK_MPI_VENC_GetStream(0,&s,200)!=RK_SUCCESS)continue;
   try{std::vector<uint8_t> bytes;uint64_t pts=packs[0].u64PTS;for(unsigned k=0;k<s.u32PackCount;k++){auto&p=packs[k];auto* b=static_cast<uint8_t*>(RK_MPI_MB_Handle2VirAddr(p.pMbBlk));uint64_t capacity=RK_MPI_MB_GetSize(p.pMbBlk);if(b&&p.u32Len){
     // This firmware's Handle2VirAddr resolves the pack's valid data address.
     // u32Offset is ring bookkeeping, not an extra offset into that address.
     if(p.u32Len>capacity)throw std::runtime_error("Encoded packet exceeds media block");
     bytes.insert(bytes.end(),b,b+p.u32Len);
    }}
    json header;{std::lock_guard<std::mutex> l(meta_mutex);auto it=meta.find(pts);if(it!=meta.end()){header=it->second;meta.erase(meta.begin(),std::next(it));}if(debug_count++<5)std::cerr<<"ENCODE pts="<<pts<<" packs="<<s.u32PackCount<<" bytes="<<bytes.size()<<" match="<<!header.is_null()<<" first_meta="<<(meta.empty()?0:meta.begin()->first)<<std::endl;}
    if(!header.is_null()&&!bytes.empty()&&streaming){header["kind"]="video";header["codec"]="h264";video_cb(std::move(header),std::move(bytes));}
   }catch(const std::exception&e){std::cerr<<"encode: "<<e.what()<<std::endl;}
   RK_MPI_VENC_ReleaseStream(0,&s);
  }
 }
 ~Impl(){running=false;if(capture.joinable())capture.join();if(encode.joinable())encode.join();if(venc){RK_MPI_VENC_StopRecvFrame(0);RK_MPI_VENC_DestroyChn(0);}if(vi)RK_MPI_VI_DisableChn(0,0);if(dev)RK_MPI_VI_DisableDev(0);if(isp)SAMPLE_COMM_ISP_Stop(0);if(sys)RK_MPI_SYS_Exit();}
};
Camera::Camera(int w,int h,std::function<void(Frame)> f,std::function<void(json,std::vector<uint8_t>)> v,bool dma_frames,int bitrate_kbps):p(new Impl(w,h,f,v)){p->dma_frames=dma_frames;p->bitrate=std::clamp(bitrate_kbps,512,2048);p->init();}
Camera::~Camera()=default;
void Camera::stop_capture(){p->running=false;if(p->capture.joinable())p->capture.join();if(p->encode.joinable())p->encode.join();}
void Camera::keyframe(){if(p->venc)RK_MPI_VENC_RequestIDR(0,RK_TRUE);}
void Camera::set_streaming(bool enabled){p->streaming=enabled;if(enabled)keyframe();}
}
