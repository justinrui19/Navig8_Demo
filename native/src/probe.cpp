#include "rknn_api.h"
#include <nlohmann/json.hpp>
#include <opencv2/core.hpp>
#include <opencv2/highgui/highgui.hpp>
#include <opencv2/imgproc.hpp>
#include <algorithm>
#include <chrono>
#include <fstream>
#include <iostream>
#include <vector>
#include <stdexcept>
using json=nlohmann::json;
static void check(int rc,const char* op){if(rc)throw std::runtime_error(std::string(op)+": "+std::to_string(rc));}
static double clock_ms(){return std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now().time_since_epoch()).count();}
static json attribute(const rknn_tensor_attr&a){std::vector<uint32_t>dims(a.dims,a.dims+a.n_dims);return {{"name",a.name},{"dims",dims},{"format",a.fmt},{"type",a.type},{"zero_point",a.zp},{"scale",a.scale},{"size",a.size},{"size_with_stride",a.size_with_stride},{"w_stride",a.w_stride}};}
int main(int argc,char**argv){
 std::string model,image,output,dump;int repeats=20;
 for(int i=1;i<argc;i++){std::string a=argv[i];if(i+1<argc){if(a=="--model")model=argv[++i];else if(a=="--image")image=argv[++i];else if(a=="--output")output=argv[++i];else if(a=="--dump-dir")dump=argv[++i];else if(a=="--repeat")repeats=atoi(argv[++i]);else return 2;}else return 2;}
 if(model.empty()||image.empty()||repeats<1||repeats>1000)return 2;
 rknn_context ctx=0;rknn_tensor_mem*input=nullptr;std::vector<rknn_tensor_mem*>buffers;
 json report={{"on_device",true},{"purpose","Runtime and graph compatibility; not an accuracy result"},{"model_path",model}};int rc=0;
 try{
  check(rknn_init(&ctx,const_cast<char*>(model.c_str()),0,0,nullptr),"rknn_init");
  rknn_input_output_num count{};check(rknn_query(ctx,RKNN_QUERY_IN_OUT_NUM,&count,sizeof(count)),"query IO");
  if(count.n_input!=1||count.n_output>16)throw std::runtime_error("Unexpected IO count");
  rknn_tensor_attr in{};check(rknn_query(ctx,RKNN_QUERY_NATIVE_INPUT_ATTR,&in,sizeof(in)),"native input");
  report["input"]=attribute(in);
  if(in.n_dims!=4||in.fmt!=RKNN_TENSOR_NHWC||in.dims[3]!=3)throw std::runtime_error("Expected RGB NHWC input");
  in.type=RKNN_TENSOR_UINT8;input=rknn_create_mem(ctx,in.size_with_stride);if(!input)throw std::runtime_error("Input memory allocation failed");check(rknn_set_io_mem(ctx,input,&in),"bind input");
  auto bgr=cv::imread(image);if(bgr.empty())throw std::runtime_error("Cannot decode input image");cv::Mat rgb;cv::cvtColor(bgr,rgb,cv::COLOR_BGR2RGB);
  int h=in.dims[1],w=in.dims[2],stride=in.w_stride?in.w_stride:w;float ratio=std::min(float(w)/rgb.cols,float(h)/rgb.rows);int nw=std::round(rgb.cols*ratio),nh=std::round(rgb.rows*ratio);
  cv::Mat target(h,w,CV_8UC3,input->virt_addr,stride*3);target.setTo(cv::Scalar::all(114));cv::resize(rgb,target(cv::Rect((w-nw)/2,(h-nh)/2,nw,nh)),{nw,nh});
  report["outputs"]=json::array();std::vector<rknn_tensor_attr>attrs(count.n_output);
  for(unsigned i=0;i<count.n_output;i++){
   attrs[i].index=i;check(rknn_query(ctx,RKNN_QUERY_NATIVE_NHWC_OUTPUT_ATTR,&attrs[i],sizeof(attrs[i])),"native output");report["outputs"].push_back(attribute(attrs[i]));
   auto*memory=rknn_create_mem(ctx,attrs[i].size_with_stride);if(!memory)throw std::runtime_error("Output allocation failed");buffers.push_back(memory);check(rknn_set_io_mem(ctx,memory,&attrs[i]),"bind output");
  }
  std::vector<double>times;
  for(int i=0;i<repeats+3;i++){auto start=clock_ms();check(rknn_run(ctx,nullptr),"rknn_run");if(i>=3)times.push_back(clock_ms()-start);}
  report["inference_ms"]=times;std::sort(times.begin(),times.end());report["median_ms"]=times[times.size()/2];report["p95_ms"]=times[std::min(times.size()-1,size_t(std::ceil(times.size()*.95)-1))];report["compatible"]=true;
  if(!dump.empty())for(unsigned i=0;i<buffers.size();i++){std::ofstream file(dump+"/output-"+std::to_string(i)+".bin",std::ios::binary);if(!file)throw std::runtime_error("Cannot open tensor dump");file.write(static_cast<const char*>(buffers[i]->virt_addr),attrs[i].size_with_stride);}
 }catch(const std::exception&e){report["compatible"]=false;report["error"]=e.what();rc=1;}
 for(auto*buffer:buffers)rknn_destroy_mem(ctx,buffer);if(input)rknn_destroy_mem(ctx,input);if(ctx)rknn_destroy(ctx);
 if(output.empty())std::cout<<report.dump(2)<<std::endl;else{std::ofstream file(output);file<<report.dump(2);}
 return rc;
}
