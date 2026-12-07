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
#pragma once
// Structured run status: JSON lines appended to the file named by
// OMNIPROBE_STATUS_FILE, so that a caller can tell what happened without
// matching log text. Record types and fields: docs/run-status.md.
#include <cstdint>
#include <map>
#include <string>

namespace run_status {

// Builds one record: {"v": 1, "event": <event>, "pid": <pid>, ...fields}.
class record {
public:
    explicit record(const std::string& event);
    record& str(const std::string& key, const std::string& value);
    record& null(const std::string& key);
    record& num(const std::string& key, uint64_t value);
    record& boolean(const std::string& key, bool value);
    record& counts(const std::string& key, const std::map<std::string, uint64_t>& value);
    // Appends the record as one line with a single write(2) to an O_APPEND
    // file, so that records from several processes and threads never
    // interleave. Does nothing if OMNIPROBE_STATUS_FILE is unset or empty.
    void write() const;
private:
    std::string text_;
};

// The llvm-objdump kernelDB runs: $ROCM_PATH/llvm/bin/llvm-objdump, or
// /opt/rocm/llvm/bin/llvm-objdump without ROCM_PATH (kerneldb src/disassemble.cc).
std::string kerneldbObjdump();

} // namespace run_status
