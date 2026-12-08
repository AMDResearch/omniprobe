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


#include "sim_import.h"

#include <cstring>
#include <fstream>
#include <iostream>

using namespace simimport;

static void usage(std::FILE* f)
{
    fprintf(f,
        "usage: omniprobe-sim-import [options] RESULTS.jsonl\n"
        "\n"
        "Attributes per-PC simulator results (rocjitsu plugin JSONL) to ISA instructions\n"
        "and, where the code object has DWARF, to source lines. Needs no GPU.\n"
        "\n"
        "  --binary FILE     application or library whose .hip_fatbin holds the code (repeatable)\n"
        "  --co FILE         code-object file: raw ELF or offload bundle (repeatable)\n"
        "  --target GFX      processor for disassembly when the records carry no code_target\n"
        "  -t, --format F    text (default) or json\n"
        "  -o, --output FILE write the report here instead of stdout\n"
        "  --by pc|line      text view: one row per instruction (default) or per source line\n"
        "  --top N           rows per kernel in the text view (default 20)\n"
        "  --kernel REGEX    only dispatches whose kernel name matches\n"
        "  --rank-by METRIC  order by this metric instead of the schema's default\n"
        "  --omniprobe-json FILE  Omniprobe MemoryAnalysis -t json output of the same program: adds\n"
        "                    per line cache_lines_used and reuse_captured = 1 - misses/lines_used\n"
        "                    (per dispatch; l2-miss input only)\n"
        "  --list-schemas    print the schemas this importer reads, and exit\n"
        "  -h, --help\n"
        "\n"
        "Input format: docs/simulator-results-envelope.md. Exit status: 0 on success,\n"
        "1 on bad input, 2 on usage errors.\n");
}

int main(int argc, char** argv)
{
    Options opt;
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto need = [&](const char* what) -> std::string {
            if (i + 1 >= argc) {
                fprintf(stderr, "omniprobe-sim-import: %s needs %s\n", a.c_str(), what);
                exit(2);
            }
            return argv[++i];
        };
        if (a == "-h" || a == "--help") { usage(stdout); return 0; }
        else if (a == "--list-schemas") {
            for (const auto& [s, r] : knownSchemas()) printf("%-45s %s\n", s.c_str(), r.c_str());
            return 0;
        }
        else if (a == "--binary") opt.binaries.push_back(need("a file"));
        else if (a == "--co") opt.code_objects.push_back(need("a file"));
        else if (a == "--target") opt.target = need("a processor name");
        else if (a == "-t" || a == "--format") opt.format = need("text or json");
        else if (a == "-o" || a == "--output") opt.output = need("a file");
        else if (a == "--by") opt.by = need("pc or line");
        else if (a == "--kernel") opt.kernel_regex = need("a regular expression");
        else if (a == "--rank-by") opt.rank_by = need("a metric name");
        else if (a == "--omniprobe-json") opt.omniprobe_json = need("a file");
        else if (a == "--top") {
            std::string v = need("a number");
            char* end = nullptr;
            long n = strtol(v.c_str(), &end, 10);
            if (*end || n <= 0) { fprintf(stderr, "omniprobe-sim-import: --top needs a positive number\n"); return 2; }
            opt.top = static_cast<int>(n);
        }
        else if (!a.empty() && a[0] == '-') {
            fprintf(stderr, "omniprobe-sim-import: unknown option %s\n", a.c_str());
            usage(stderr);
            return 2;
        }
        else opt.inputs.push_back(a);
    }
    if (opt.inputs.size() != 1 || (opt.format != "text" && opt.format != "json") ||
        (opt.by != "pc" && opt.by != "line")) {
        usage(stderr);
        return 2;
    }

    try {
        Input in = readInput(opt.inputs[0]);
        Attributor attr;
        if (!opt.target.empty()) attr.setTargetOverride(opt.target);
        for (const auto& b : opt.binaries) attr.addCandidateFile(b, true);
        for (const auto& c : opt.code_objects) attr.addCandidateFile(c, false);
        if (opt.binaries.empty() && opt.code_objects.empty())
            attr.notes.push_back("no --binary or --co given: sites are reported by address only");
        json report = buildReport(in, attr, opt);

        std::FILE* out = stdout;
        if (!opt.output.empty()) {
            out = fopen(opt.output.c_str(), "w");
            if (!out) { fprintf(stderr, "omniprobe-sim-import: cannot write %s: %s\n", opt.output.c_str(), strerror(errno)); return 1; }
        }
        if (opt.format == "json") {
            std::string s = report.dump(1);
            fwrite(s.data(), 1, s.size(), out);
            fputc('\n', out);
        } else {
            writeText(report, opt, out);
        }
        if (fflush(out) != 0 || (out != stdout && fclose(out) != 0)) {
            fprintf(stderr, "omniprobe-sim-import: write failed: %s\n", strerror(errno));
            return 1;
        }
    } catch (const std::exception& e) {
        fprintf(stderr, "omniprobe-sim-import: %s\n", e.what());
        return 1;
    }
    return 0;
}
