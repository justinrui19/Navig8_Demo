#include "detector.hpp"
#include <opencv2/imgproc.hpp>
#include <chrono>
#include <stdexcept>
#include <iostream>
#include <cstring>
#include "im2d.h"
namespace n8 {
int64_t now_us(){return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
static void check(int rc,const char* op){if(rc!=0)throw std::runtime_error(std::string(op)+": "+std::to_string(rc));}
Detector::Detector(const std::string& path,const json& spec):manifest(spec){
 try {
  if(spec.value("format","")!="yolov5_sigmoid_nhwc")throw std::runtime_error("Unsupported detector output format");
  labels=spec.at("labels").get<std::vector<std::string>>();
  if(labels.empty()||labels.size()>200)throw std::runtime_error("Invalid labels");
  check(rknn_init(&ctx,const_cast<char*>(path.c_str()),0,0,nullptr),"rknn_init");
  rknn_input_output_num count{};check(rknn_query(ctx,RKNN_QUERY_IN_OUT_NUM,&count,sizeof(count)),"query count");
  if(count.n_input!=1||(count.n_output!=3&&count.n_output!=4))throw std::runtime_error("Expected 1 input / 3 or 4 outputs");
  if(spec.at("anchors").size()!=count.n_output)throw std::runtime_error("Manifest anchor/head count mismatch");
  check(rknn_query(ctx,RKNN_QUERY_NATIVE_INPUT_ATTR,&input,sizeof(input)),"input attr");
  if(input.fmt!=RKNN_TENSOR_NHWC||input.n_dims!=4||input.dims[1]!=input.dims[2]||input.dims[3]!=3)throw std::runtime_error("Expected square NHWC RGB input");
  size=input.dims[1];if(size!=spec.at("input_size").get<int>())throw std::runtime_error("Manifest input geometry mismatch");
  staging.create(size,size,CV_8UC3);
  input.type=RKNN_TENSOR_UINT8;input.fmt=RKNN_TENSOR_NHWC;
  in_mem=rknn_create_mem(ctx,input.size_with_stride);if(!in_mem)throw std::runtime_error("Input allocation failed");
  check(rknn_set_io_mem(ctx,in_mem,&input),"bind input");
  attrs.resize(count.n_output);out_mem.resize(count.n_output,nullptr);
  for(unsigned i=0;i<count.n_output;i++){auto&a=attrs[i];a.index=i;check(rknn_query(ctx,RKNN_QUERY_NATIVE_NHWC_OUTPUT_ATTR,&a,sizeof(a)),"output attr");
   if(a.fmt!=RKNN_TENSOR_NHWC||a.type!=RKNN_TENSOR_INT8||a.n_dims!=4||a.dims[3]!=3*(labels.size()+5)||a.w_stride>a.dims[2])throw std::runtime_error("Output layout/class count mismatch");
   out_mem[i]=rknn_create_mem(ctx,a.size_with_stride);if(!out_mem[i])throw std::runtime_error("Output allocation failed");check(rknn_set_io_mem(ctx,out_mem[i],&a),"bind output");
  }
 } catch(...) {for(auto*m:out_mem)if(m)rknn_destroy_mem(ctx,m);if(in_mem)rknn_destroy_mem(ctx,in_mem);if(ctx)rknn_destroy(ctx);ctx=0;throw;}
}
Detector::~Detector(){for(auto*m:out_mem)if(m)rknn_destroy_mem(ctx,m);if(in_mem)rknn_destroy_mem(ctx,in_mem);if(ctx)rknn_destroy(ctx);}
json Detector::describe()const{return {{"name",manifest.value("name","Detector")},{"id",manifest.value("id","unknown")},{"sha256",manifest.value("sha256","")},{"source_checkpoint_sha256",manifest.value("source_checkpoint_sha256","")},{"input_size",size},{"labels",labels},{"trained_classes",manifest.value("trained_classes",json::array())},{"head_count",attrs.size()},{"confidence",manifest.value("confidence",.3f)},{"class_thresholds",manifest.value("class_thresholds",json::object())},{"capabilities",manifest.value("capabilities",json::array())},{"resize_backend",manifest.value("resize_backend",std::string("opencv-cached"))},{"preprocessing_bytes",preprocessing_bytes},{"preprocessing_error_sum",preprocessing_error_sum},{"preprocessing_max_error",preprocessing_max_error},{"preprocessing_checks",preprocessing_checks},{"preprocessing_mismatched_bytes",preprocessing_mismatches},{"validation",manifest.value("validation","unvalidated")}};}
std::vector<Detection> Detector::run(const cv::Mat& rgb){
 const auto start=now_us();float ratio=std::min(float(size)/rgb.cols,float(size)/rgb.rows);
 int w=std::round(rgb.cols*ratio),h=std::round(rgb.rows*ratio),px=(size-w)/2,py=(size-h)/2;
 int stride=input.w_stride?input.w_stride:size;
 if(manifest.value("resize_backend",std::string("opencv-cached"))=="rga")throw std::runtime_error("Virtual-memory RGA input is disabled on this kernel; use the camera DMA path");
 staging.setTo(cv::Scalar::all(manifest.value("padding",114)));
 cv::resize(rgb,staging(cv::Rect(px,py,w,h)),cv::Size(w,h),0,0,cv::INTER_LINEAR);
 if(manifest.value("verify_preprocessing",false)){
  cv::Mat reference(size,size,CV_8UC3,in_mem->virt_addr,stride*3);
  reference.setTo(cv::Scalar::all(manifest.value("padding",114)));cv::resize(rgb,reference(cv::Rect(px,py,w,h)),cv::Size(w,h),0,0,cv::INTER_LINEAR);
  for(int y=0;y<size;y++)for(int x=0;x<size*3;x++){int error=std::abs(int(reference.ptr(y)[x])-int(staging.ptr(y)[x]));if(error)preprocessing_mismatches++;preprocessing_error_sum+=error;preprocessing_max_error=std::max(preprocessing_max_error,error);preprocessing_bytes++;}
  preprocessing_checks++;
  if(preprocessing_mismatches)throw std::runtime_error("Cached preprocessing differs from direct DMA reference");
 }
 if(stride==size)std::memcpy(in_mem->virt_addr,staging.data,size*size*3);
 else for(int y=0;y<size;y++)std::memcpy(static_cast<uint8_t*>(in_mem->virt_addr)+y*stride*3,staging.ptr(y),size*3);
 return infer(rgb.cols,rgb.rows,ratio,px,py,start);
}
std::vector<Detection> Detector::run_nv12(int fd,const uint8_t*address,int width,int height,int wstride,int hstride){
 const auto start=now_us();float ratio=std::min(float(size)/width,float(size)/height);
 int w=std::round(width*ratio),h=std::round(height*ratio),px=(size-w)/2,py=(size-h)/2,stride=input.w_stride?input.w_stride:size;
 if(fd<0||wstride<width||hstride<height)throw std::runtime_error("Invalid camera DMA input");
 auto src=wrapbuffer_fd_t(fd,width,height,wstride,hstride,RK_FORMAT_YCbCr_420_SP);
 auto dst=wrapbuffer_fd_t(in_mem->fd,size,size,stride,size,RK_FORMAT_RGB_888);
 int padding=manifest.value("padding",114);auto status=imfill(dst,{0,0,size,size},0xff000000|(padding<<16)|(padding<<8)|padding);
 if(status!=IM_STATUS_SUCCESS)throw std::runtime_error(std::string("RGA DMA padding: ")+imStrError(status));
 dst.color_space_mode=IM_YUV_TO_RGB_BT601_LIMIT;
 im_opt_t options{};status=improcess(src,dst,{}, {0,0,width,height},{px,py,w,h},{},-1,nullptr,&options,IM_SYNC);
 if(status!=IM_STATUS_SUCCESS)throw std::runtime_error(std::string("RGA DMA NV12 conversion: ")+imStrError(status));
 if(manifest.value("verify_camera_preprocessing",false)&&preprocessing_checks<32){
  cv::Mat packed(height+height/2,width,CV_8UC1),rgb;
  for(int y=0;y<height;y++)std::memcpy(packed.ptr(y),address+y*wstride,width);
  for(int y=0;y<height/2;y++)std::memcpy(packed.ptr(height+y),address+wstride*hstride+y*wstride,width);
  cv::cvtColor(packed,rgb,cv::COLOR_YUV2RGB_NV12);staging.setTo(cv::Scalar::all(padding));
  cv::resize(rgb,staging(cv::Rect(px,py,w,h)),{w,h},0,0,cv::INTER_LINEAR);
  cv::Mat actual(size,size,CV_8UC3,in_mem->virt_addr,stride*3);
  for(int y=0;y<size;y++)for(int x=0;x<size*3;x++){int error=std::abs(int(actual.ptr(y)[x])-int(staging.ptr(y)[x]));if(error)preprocessing_mismatches++;preprocessing_error_sum+=error;preprocessing_max_error=std::max(preprocessing_max_error,error);preprocessing_bytes++;}
  preprocessing_checks++;
 }
 return infer(width,height,ratio,px,py,start);
}
std::vector<Detection> Detector::infer(int width,int height,float ratio,int px,int py,int64_t start){
 auto t=now_us();preprocess_ms=(t-start)/1000.;check(rknn_run(ctx,nullptr),"rknn_run");auto end=now_us();inference_ms=(end-t)/1000.;
 std::vector<Detection> candidates;const float threshold=manifest.value("confidence",.30f);float minimum=threshold;auto thresholds=manifest.value("class_thresholds",json::object());for(auto& value:thresholds.items())minimum=std::min(minimum,value.value().get<float>());
 auto mapping=manifest.value("mapping",json::object());int nc=labels.size(),channels=nc+5;
 for(unsigned branch=0;branch<attrs.size();branch++){
  auto&a=attrs[branch];const auto* raw=static_cast<const int8_t*>(out_mem[branch]->virt_addr);int gh=a.dims[1],gw=a.dims[2];float step=float(size)/gh;
  auto dq=[&](int q){return(q-a.zp)*a.scale;};
  for(int y=0;y<gh;y++)for(int x=0;x<gw;x++)for(int k=0;k<3;k++){
   int off=((y*gw+x)*3+k)*channels;float obj=dq(raw[off+4]);if(obj<minimum)continue;
   int cls=0;int8_t best=-128;for(int c=0;c<nc;c++)if(raw[off+5+c]>best){cls=c;best=raw[off+5+c];}
   float score=obj*dq(best);if(score<minimum)continue;
   std::string name=mapping.value(labels[cls],labels[cls]);if(name=="ignore"||score<thresholds.value(name,threshold))continue;
   float xx=(dq(raw[off])*2-.5f+x)*step,yy=(dq(raw[off+1])*2-.5f+y)*step;
   float ww=std::pow(dq(raw[off+2])*2,2)*manifest["anchors"][branch][k*2].get<float>();
   float hh=std::pow(dq(raw[off+3])*2,2)*manifest["anchors"][branch][k*2+1].get<float>();
   Box box{(xx-ww/2-px)/ratio/width,(yy-hh/2-py)/ratio/height,(xx+ww/2-px)/ratio/width,(yy+hh/2-py)/ratio/height};
   if(box.x2<=0||box.y2<=0||box.x1>=1||box.y1>=1)continue;
   candidates.push_back({box,name,score});
  }
 }
 std::sort(candidates.begin(),candidates.end(),[](auto&a,auto&b){return a.confidence>b.confidence;});if(candidates.size()>200)candidates.resize(200);
 std::vector<Detection> result;for(auto&d:candidates){bool keep=true;for(auto&r:result)if(r.name==d.name&&iou(r.box,d.box)>manifest.value("nms",.45f)){keep=false;break;}if(keep)result.push_back(d);if(result.size()>=50)break;}
 postprocess_ms=(now_us()-end)/1000.;return result;
}
}
