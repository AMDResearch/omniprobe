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

// omniprobe-sim-import: attributes per-PC simulator results (rocjitsu plugin
// JSONL, docs/simulator-results-envelope.md) to ISA instructions and source
// lines through kernelDB, without a GPU.

#pragma once

#include <array>
#include <cstdint>
#include <cstdio>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

namespace simimport {

using json = nlohmann::ordered_json;

enum class Agg { Sum, Max, Min };

struct MetricDecl {
    std::string name;
    Agg agg = Agg::Sum;
    std::string unit;
    std::string desc;
    std::vector<double> buckets;   // histogram bucket edges, empty for scalars
};

// A metric value: one number for a scalar, several for a histogram.
using Value = std::vector<double>;

void combine(Agg agg, Value& into, const Value& v);

struct Site {
    uint64_t pc = 0;               // absolute device address, as recorded
    std::string kind;
    std::map<std::string, Value> metrics;
    std::map<std::string, std::string> attrs;
};

struct Dispatch {
    uint64_t id = 0;
    std::string kernel_name;
    std::string kernel_symbol;
    std::string code_target;
    uint64_t code_load_bias = 0;
    std::string co_hash;           // empty: no code identity
    bool complete = true;
    uint64_t workgroups = 0;
    uint64_t workgroups_observed = 0;
    std::vector<Site> sites;
    std::vector<std::array<uint64_t, 3>> pairs;   // [site i, site j, n]
};

// One input file, normalised to envelope 1 whatever schema it was written in.
struct Input {
    std::string path;
    std::string schema;            // as written, e.g. rocjitsu.l2_miss.v1
    std::string plugin;
    std::string reader;            // "envelope" or the adapter's name
    std::vector<MetricDecl> metrics;
    std::string rank_by;
    std::map<std::string, std::vector<uint8_t>> images;   // co_hash -> loaded image
    std::vector<Dispatch> dispatches;
    json context = json::array();  // records the importer passes through (e.g. l2 geometry)
    json summary;                  // null when the run did not reach shutdown
    std::vector<std::string> warnings;

    const MetricDecl* metric(const std::string& name) const;
};

// Reads and validates one JSONL file. Throws std::runtime_error naming the line.
Input readInput(const std::string& path);

// Processor of an AMDGPU ELF image from its e_flags ("gfx90a"); empty if not one.
std::string targetOfElf(const std::vector<uint8_t>& image);

// The schemas the registry knows, for --list-schemas and error messages.
std::vector<std::pair<std::string, std::string>> knownSchemas();

struct InstrInfo {
    std::string kernel;            // kernelDB's name for the containing kernel
    std::string isa;               // mnemonic
    std::string disassembly;       // full instruction text, comment stripped
    std::string source_file;       // empty without DWARF
    uint32_t line = 0;
    uint32_t column = 0;
};

// Code-object files that may have produced the images, with their PC index.
class Attributor {
public:
    Attributor();
    ~Attributor();
    // A raw ELF code object, or a file holding offload bundles (host binary, .co).
    void addCandidateFile(const std::string& path, bool fromBinary);
    void setTargetOverride(const std::string& target) { target_override_ = target; }

    struct Match {
        enum Status { Matched, NoMatch, Ambiguous, NoImage } status = NoImage;
        int candidate = -1;
        std::vector<std::string> files;          // all matching files
        uint64_t nonexec_bytes_differing = 0;
    };
    // Matches every image once; call after all candidates are added.
    const Match& match(const std::string& co_hash, const std::vector<uint8_t>* image,
                       const std::string& code_target);
    // nullptr when rel cannot be attributed; why is then pc_not_an_instruction or no_target.
    const InstrInfo* lookup(int candidate, uint64_t rel, const std::string& code_target, std::string& why);
    std::string candidatePath(int candidate) const;
    std::vector<std::string> notes;

private:
    struct Candidate;
    std::vector<std::unique_ptr<Candidate>> candidates_;
    std::vector<std::pair<std::string, bool>> pending_files_;   // bundles, extracted per target
    std::map<std::string, Match> matches_;
    std::string target_override_;
    std::string tmpdir_;
    void extractFor(const std::string& target);
    std::map<std::string, bool> extracted_targets_;
    void addElf(const std::string& path, const std::string& label);
};

struct Options {
    std::vector<std::string> inputs;
    std::vector<std::string> binaries;
    std::vector<std::string> code_objects;
    std::string target;
    std::string format = "text";
    std::string output;
    std::string by = "pc";
    std::string kernel_regex;
    std::string omniprobe_json;    // Omniprobe MemoryAnalysis -t json output to compare with
    std::string rank_by;
    int top = 20;
};

json buildReport(const Input& in, Attributor& attr, const Options& opt);
void writeText(const json& report, const Options& opt, std::FILE* out);

} // namespace simimport
