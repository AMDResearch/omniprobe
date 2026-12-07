/******************************************************************************
Copyright (c) 2026 Advanced Micro Devices, Inc. All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
*******************************************************************************/

#include "inc/run_status.h"

#include <fcntl.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>

namespace run_status {

namespace {

std::string quote(const std::string& s)
{
    std::string out = "\"";
    for (unsigned char c : s) {
        switch (c) {
        case '"':  out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default:
            if (c < 0x20) {
                char buf[8];
                snprintf(buf, sizeof(buf), "\\u%04x", c);
                out += buf;
            } else {
                out += static_cast<char>(c);
            }
        }
    }
    return out + "\"";
}

} // namespace

record::record(const std::string& event)
{
    text_ = "{\"v\": 1, \"event\": " + quote(event) + ", \"pid\": " + std::to_string(getpid());
}

record& record::str(const std::string& key, const std::string& value)
{
    text_ += ", " + quote(key) + ": " + quote(value);
    return *this;
}

record& record::null(const std::string& key)
{
    text_ += ", " + quote(key) + ": null";
    return *this;
}

record& record::num(const std::string& key, uint64_t value)
{
    text_ += ", " + quote(key) + ": " + std::to_string(value);
    return *this;
}

record& record::boolean(const std::string& key, bool value)
{
    text_ += ", " + quote(key) + (value ? ": true" : ": false");
    return *this;
}

record& record::counts(const std::string& key, const std::map<std::string, uint64_t>& value)
{
    text_ += ", " + quote(key) + ": {";
    const char* sep = "";
    for (const auto& [name, count] : value) {
        text_ += sep + quote(name) + ": " + std::to_string(count);
        sep = ", ";
    }
    text_ += "}";
    return *this;
}

void record::write() const
{
    const char* path = std::getenv("OMNIPROBE_STATUS_FILE");
    if (path == nullptr || *path == '\0')
        return;
    const std::string line = text_ + "}\n";
    int fd = ::open(path, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0644);
    if (fd < 0)
        return;
    // One write: O_APPEND makes it atomic with respect to other appenders.
    ssize_t n = ::write(fd, line.data(), line.size());
    (void)n;
    ::close(fd);
}

std::string kerneldbObjdump()
{
    const char* rocm = std::getenv("ROCM_PATH");
    return std::string(rocm ? rocm : "/opt/rocm") + "/llvm/bin/llvm-objdump";
}

} // namespace run_status
