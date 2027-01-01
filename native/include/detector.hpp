#pragma once
#include "policy.hpp"
#include "rknn_api.h"
#include <opencv2/core.hpp>
namespace n8 {
class Detector {
 rknn_context ctx=0; rknn_tensor_attr input{}; rknn_tensor_mem* in_mem=nullptr;
 std::vector<rknn_tensor_attr> attrs;std::vector<rknn_tensor_mem*> out_mem;
 json manifest;std::vector<std::string> labels;std::vector<int> app_ids;
 cv::Mat staging;uint64_t preprocessing_checks=0,preprocessing_mismatches=0;
 uint64_t preprocessing_bytes=0,preprocessing_error_sum=0;int preprocessing_max_error=0;
 std::vector<Detection> infer(int width,int height,float ratio,int px,int py,int64_t start);
 public:
 int size=0;double inference_ms=0,preprocess_ms=0,postprocess_ms=0;
 explicit Detector(const std::string& path,const json& spec);
 ~Detector();
 std::vector<Detection> run(const cv::Mat& rgb);
 std::vector<Detection> run_nv12(int fd,const uint8_t*address,int width,int height,int wstride,int hstride);
 bool dma_camera() const{return manifest.value("camera_preprocessing",std::string("opencv"))=="rga-dma";}
 json preprocessing_report() const{return {{"camera_backend",dma_camera()?"rga-dma":"opencv"},{"checks",preprocessing_checks},{"bytes",preprocessing_bytes},{"mismatched_bytes",preprocessing_mismatches},{"absolute_error_sum",preprocessing_error_sum},{"max_error",preprocessing_max_error}};}
 json describe() const;
};
int64_t now_us();
}
