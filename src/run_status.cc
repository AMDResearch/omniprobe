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

#include <errno.h>
#include <fcntl.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>

namespace run_status {

namespace {

// Length of the well-formed UTF-8 sequence starting at s[i], or 0 if it is not one.
size_t utf8Length(const std::string& s, size_t i)
{
    const unsigned char c = s[i];
    size_t n;
    uint32_t cp;
    if (c >= 0xc2 && c <= 0xdf) { n = 2; cp = c & 0x1f; }
    else if (c >= 0xe0 && c <= 0xef) { n = 3; cp = c & 0x0f; }
    else if (c >= 0xf0 && c <= 0xf4) { n = 4; cp = c & 0x07; }
    else return 0;
    if (i + n > s.size())
        return 0;
    for (size_t k = 1; k < n; k++) {
        const unsigned char cc = s[i + k];
        if ((cc & 0xc0) != 0x80)
            return 0;
        cp = (cp << 6) | (cc & 0x3f);
    }
    // Overlong forms, UTF-16 surrogates, beyond U+10FFFF.
    if ((n == 3 && cp < 0x800) || (n == 4 && (cp < 0x10000 || cp > 0x10ffff)) || (cp >= 0xd800 && cp <= 0xdfff))
        return 0;
    return n;
}

// A JSON string. Paths and messages are bytes, not necessarily UTF-8; a byte
// that does not start a well-formed UTF-8 sequence becomes U+FFFD, so the
// file is always valid UTF-8.
std::string quote(const std::string& s)
{
    std::string out = "\"";
    for (size_t i = 0; i < s.size();) {
        const unsigned char c = s[i];
        if (c >= 0x80) {
            const size_t n = utf8Length(s, i);
            if (n == 0) {
                out += "\\ufffd";
                i++;
            } else {
                out.append(s, i, n);
                i += n;
            }
            continue;
        }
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
        i++;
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
    // One write: with O_APPEND on a local file system it lands whole, after
    // every earlier record of every process. Should it come back short, write
    // the rest; should that fail, end the line so the next record starts on
    // its own (the cut record is skipped by readers).
    size_t done = 0;
    while (done < line.size()) {
        ssize_t n = ::write(fd, line.data() + done, line.size() - done);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0) {
            if (done > 0)
                (void)!::write(fd, "\n", 1);
            break;
        }
        done += n;
    }
    ::close(fd);
}

std::string kerneldbObjdump()
{
    const char* rocm = std::getenv("ROCM_PATH");
    return std::string(rocm ? rocm : "/opt/rocm") + "/llvm/bin/llvm-objdump";
}

} // namespace run_status
