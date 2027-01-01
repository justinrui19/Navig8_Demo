#pragma once
#include "policy.hpp"
#include <condition_variable>
#include <deque>
#include <mutex>
#include <thread>

namespace n8 {
// A bounded asynchronous SD writer. It never waits for disk in a capture callback.
class SessionRecorder {
 struct Item {int64_t stamp;json header;std::vector<uint8_t> payload;size_t size;};
 std::string root,session;json metadata,config;
 mutable std::mutex mutex;std::condition_variable ready;std::deque<Item> queue;
 std::thread thread;size_t queued=0,queue_limit;bool accepting=true,stopping=false;
 std::string stop_reason="clean_shutdown";json health;
 void loop();
 public:
 SessionRecorder(std::string directory,std::string session_id,json hello,json settings);
 ~SessionRecorder();
 void push(const json& header,const std::vector<uint8_t>& payload);
 void stop(const std::string& reason="clean_shutdown");
 json status() const;
};
}
