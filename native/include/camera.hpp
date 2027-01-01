#pragma once
#include <functional>
#include <memory>
#include <atomic>
#include <thread>
#include <opencv2/core.hpp>
#include "policy.hpp"
namespace n8 {
struct Frame { cv::Mat pixels;std::shared_ptr<void> owner;int dma_fd=-1,dma_width_stride=0,dma_height_stride=0;int64_t pts=0,dequeue_pts=0;uint64_t id=0;bool rgb=false;std::string timestamp_source="camera"; };
class Camera {
 struct Impl;std::unique_ptr<Impl> p;
 public:
 Camera(int width,int height,std::function<void(Frame)> on_frame,std::function<void(json,std::vector<uint8_t>)> on_video,bool dma_frames=false,int bitrate_kbps=2048);
 ~Camera();void stop_capture();void keyframe();void set_streaming(bool enabled);
};
}
