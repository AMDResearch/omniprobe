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


// Aggregation of attributed sites, and the text and JSON reports.

#include "sim_import.h"

#include <algorithm>
#include <fstream>
#include <numeric>
#include <regex>
#include <set>
#include <stdexcept>

namespace simimport {

namespace {

const char* aggName(Agg a) { return a == Agg::Sum ? "sum" : a == Agg::Max ? "max" : "min"; }

std::string hex(uint64_t v)
{
    char buf[24];
    snprintf(buf, sizeof(buf), "0x%llx", static_cast<unsigned long long>(v));
    return buf;
}

double scalar(const Value& v) { return std::accumulate(v.begin(), v.end(), 0.0); }

json valueJson(const Value& v)
{
    auto num = [](double d) -> json {
        if (d == static_cast<double>(static_cast<int64_t>(d))) return static_cast<int64_t>(d);
        return d;
    };
    if (v.size() == 1) return num(v[0]);
    json a = json::array();
    for (double d : v) a.push_back(num(d));
    return a;
}

struct SiteAgg {
    uint64_t pc = 0;
    std::string kind;
    std::string pc_is;               // "elf_vaddr" or "absolute"
    std::string attribution = "ok";
    const InstrInfo* instr = nullptr;
    std::map<std::string, Value> metrics;
    std::map<std::string, std::string> attrs;
    uint64_t records = 0;
    int group = -1;
};

struct KernelAgg {
    std::string kernel, symbol, code_object, code_target;
    std::vector<uint64_t> dispatch_ids;
    uint64_t incomplete = 0, workgroups = 0, workgroups_observed = 0;
    std::map<std::pair<uint64_t, std::string>, SiteAgg> sites;
    std::map<std::pair<std::pair<uint64_t, std::string>, std::pair<uint64_t, std::string>>, uint64_t> pairs;
};

struct UnionFind {
    std::map<std::pair<uint64_t, std::string>, std::pair<uint64_t, std::string>> parent;
    std::pair<uint64_t, std::string> find(const std::pair<uint64_t, std::string>& k)
    {
        auto it = parent.find(k);
        if (it == parent.end()) { parent[k] = k; return k; }
        if (it->second == k) return k;
        auto r = find(it->second);
        parent[k] = r;
        return r;
    }
    void unite(const std::pair<uint64_t, std::string>& a, const std::pair<uint64_t, std::string>& b)
    {
        auto ra = find(a), rb = find(b);
        if (ra != rb) parent[ra] = rb;
    }
};

const char* statusName(Attributor::Match::Status s)
{
    switch (s) {
    case Attributor::Match::Matched: return "matched";
    case Attributor::Match::NoMatch: return "no_match";
    case Attributor::Match::Ambiguous: return "ambiguous";
    case Attributor::Match::NoImage: return "no_image";
    }
    return "?";
}

// The HIP runtime's copy/fill kernels. ROCclr compiles them from OpenCL C source it carries
// (libamdhip64 contains the source and no AMDGPU code object), so no file can match them.
bool isRuntimeBlit(const std::string& kernel) { return kernel.rfind("__amd_rocclr_", 0) == 0; }

std::string normKernel(std::string n)
{
    if (n.rfind("void ", 0) == 0) n = n.substr(5);
    n = n.substr(0, n.find('('));
    while (!n.empty() && n.back() == ' ') n.pop_back();
    return n;
}

std::string baseName(const std::string& f) { return f.substr(f.rfind('/') + 1); }

// Omniprobe MemoryAnalysis JSON (docs/usage.md), global accesses summed per kernel and source line.
struct OpLine { double used = 0, needed = 0, excess = 0; std::set<std::string> isa; };
struct OpKernel { uint64_t dispatches = 0; std::map<std::pair<std::string, uint32_t>, OpLine> lines; };

std::map<std::string, OpKernel> loadOmniprobe(const std::string& path, size_t& records)
{
    std::ifstream f(path);
    if (!f) throw std::runtime_error("cannot open " + path);
    json d;
    try {
        d = json::parse(f);
    } catch (const json::parse_error& e) {
        throw std::runtime_error(path + ": invalid JSON: " + e.what());
    }
    if (d.is_object()) d = json::array({d});
    if (!d.is_array()) throw std::runtime_error(path + ": expected Omniprobe MemoryAnalysis JSON (an array of dispatches)");
    std::map<std::string, OpKernel> out;
    records = d.size();
    for (const auto& r : d) {
        if (!r.contains("kernel") || !r.contains("accesses"))
            throw std::runtime_error(path + ": a record lacks kernel or accesses; is this MemoryAnalysis output?");
        OpKernel& k = out[normKernel(r["kernel"].get<std::string>())];
        ++k.dispatches;
        for (const auto& a : r["accesses"]) {
            if (a.value("memory_space", "") != "global") continue;
            OpLine& l = k.lines[{baseName(a.value("source_file", "")), a.value("line", 0u)}];
            l.used += a.value("cache_lines_used", 0.0);
            l.needed += a.value("cache_lines_needed", 0.0);
            l.excess += a.value("excess_cache_lines", 0.0);
            if (!a.value("isa_instruction", "").empty()) l.isa.insert(a["isa_instruction"].get<std::string>());
        }
    }
    return out;
}

} // namespace

json buildReport(const Input& in, Attributor& attr, const Options& opt)
{
    std::string rank = opt.rank_by.empty() ? in.rank_by : opt.rank_by;
    if (!rank.empty() && !in.metric(rank)) throw std::runtime_error("--rank-by: no metric " + rank);
    std::optional<std::regex> kre;
    if (!opt.kernel_regex.empty()) kre.emplace(opt.kernel_regex);

    std::map<std::string, KernelAgg> kernels;
    json unattributed = json::object();
    std::map<std::string, OpKernel> op;
    size_t op_records = 0;
    std::set<std::string> op_matched;
    if (!opt.omniprobe_json.empty()) {
        if (!in.metric("misses"))
            throw std::runtime_error("--omniprobe-json compares L2 misses with cache_lines_used; " + in.schema +
                                     " has no misses metric");
        op = loadOmniprobe(opt.omniprobe_json, op_records);
    }
    std::set<std::string> referenced;
    std::set<std::string> blit_hashes;   // code objects that ran the HIP runtime's own kernels

    for (const auto& d : in.dispatches) {
        if (kre && !std::regex_search(d.kernel_name, *kre)) continue;
        std::string reason;
        std::string identity = "none";
        std::string target = d.code_target;   // the image's e_flags stand in when the record has none
        const Attributor::Match* m = nullptr;
        if (d.co_hash.empty()) {
            reason = "no_code_identity";
        } else {
            referenced.insert(d.co_hash);
            auto img = in.images.find(d.co_hash);
            if ((target.empty() || target == "unknown") && img != in.images.end())
                target = targetOfElf(img->second);
            m = &attr.match(d.co_hash, img == in.images.end() ? nullptr : &img->second, target);
            identity = m->status == Attributor::Match::Matched ? attr.candidatePath(m->candidate)
                                                                : "co_hash:" + d.co_hash;
            if (m->status != Attributor::Match::Matched)
                reason = m->status == Attributor::Match::NoImage ? "image_missing"
                         : m->status == Attributor::Match::NoMatch
                             ? (isRuntimeBlit(d.kernel_name) ? "runtime_blit_kernel" : "no_matching_code_object")
                             : "ambiguous_code_object";
            if (isRuntimeBlit(d.kernel_name)) blit_hashes.insert(d.co_hash);
        }
        KernelAgg& k = kernels[d.kernel_name + '\x1f' + identity];
        if (k.kernel.empty()) {
            k.kernel = d.kernel_name;
            k.symbol = d.kernel_symbol;
            k.code_object = identity;
            k.code_target = target;
        }
        k.dispatch_ids.push_back(d.id);
        if (!d.complete) ++k.incomplete;
        k.workgroups += d.workgroups;
        k.workgroups_observed += d.workgroups_observed;

        std::vector<std::pair<uint64_t, std::string>> keys;
        for (const auto& s : d.sites) {
            bool identified = !d.co_hash.empty();
            uint64_t pc = identified ? s.pc - d.code_load_bias : s.pc;
            std::pair<uint64_t, std::string> key{pc, s.kind};
            keys.push_back(key);
            SiteAgg& a = k.sites[key];
            if (a.records == 0) {
                a.pc = pc;
                a.kind = s.kind;
                a.pc_is = identified ? "elf_vaddr" : "absolute";
                a.attribution = reason.empty() ? "ok" : reason;
                if (reason.empty()) {
                    std::string why;
                    a.instr = attr.lookup(m->candidate, pc, target, why);
                    if (!a.instr) a.attribution = why;
                }
                a.attrs = s.attrs;
            } else {
                for (const auto& [n, v] : s.attrs) {
                    auto it = a.attrs.find(n);
                    if (it == a.attrs.end() || it->second != v) a.attrs[n] = it == a.attrs.end() ? v : "*varies*";
                }
            }
            ++a.records;
            for (const auto& [n, v] : s.metrics) combine(in.metric(n)->agg, a.metrics[n], v);
        }
        for (const auto& p : d.pairs)
            if (keys[p[0]] != keys[p[1]]) k.pairs[{keys[p[0]], keys[p[1]]}] += p[2];
    }

    json out;
    out["schema"] = "omniprobe.sim_import.v1";
    out["tool"] = {{"name", "omniprobe-sim-import"}};
    out["input"] = {{"path", in.path}, {"schema", in.schema}, {"plugin", in.plugin}, {"reader", in.reader},
                    {"dispatch_records", in.dispatches.size()}, {"summary", in.summary},
                    {"context", in.context}, {"warnings", in.warnings}};
    json metrics = json::array();
    for (const auto& m : in.metrics) {
        json j = {{"name", m.name}, {"agg", aggName(m.agg)}, {"unit", m.unit}, {"desc", m.desc}};
        if (!m.buckets.empty()) j["buckets"] = m.buckets;
        metrics.push_back(j);
    }
    out["metrics"] = metrics;
    out["rank_by"] = rank;

    json cos = json::array();
    std::set<std::string> hashes = referenced;
    for (const auto& [h, b] : in.images) hashes.insert(h);
    for (const auto& h : hashes) {
        auto img = in.images.find(h);
        json j = {{"hash", h}, {"size", img == in.images.end() ? 0 : img->second.size()},
                  {"referenced", referenced.count(h) > 0}};
        if (referenced.count(h)) {
            const auto& m = attr.match(h, img == in.images.end() ? nullptr : &img->second, "");
            j["status"] = statusName(m.status);
            if (m.status == Attributor::Match::NoMatch && blit_hashes.count(h))
                j["label"] = "HIP runtime blit kernels (ROCclr builds them at run time; no file holds them)";
            j["files"] = m.files;
            if (m.status == Attributor::Match::Matched) j["nonexec_bytes_differing"] = m.nonexec_bytes_differing;
        } else {
            j["status"] = "unused";
        }
        cos.push_back(j);
    }
    out["code_objects"] = cos;

    auto rankOf = [&](const std::map<std::string, Value>& ms) {
        auto it = ms.find(rank);
        return it == ms.end() ? 0.0 : scalar(it->second);
    };
    auto metricsJson = [&](const std::map<std::string, Value>& ms) {
        json j = json::object();
        for (const auto& m : in.metrics)
            if (auto it = ms.find(m.name); it != ms.end()) j[m.name] = valueJson(it->second);
        return j;
    };

    json kout = json::array();
    std::vector<KernelAgg*> korder;
    for (auto& [_, k] : kernels) korder.push_back(&k);
    std::map<KernelAgg*, std::map<std::string, Value>> ktotals;
    for (auto* k : korder)
        for (const auto& [_, s] : k->sites)
            for (const auto& [n, v] : s.metrics) combine(in.metric(n)->agg, ktotals[k][n], v);
    std::stable_sort(korder.begin(), korder.end(),
                     [&](KernelAgg* a, KernelAgg* b) { return rankOf(ktotals[a]) > rankOf(ktotals[b]); });

    for (auto* k : korder) {
        // Sharing groups: connected components of the pair graph.
        UnionFind uf;
        for (const auto& [ab, n] : k->pairs)
            if (n) uf.unite(ab.first, ab.second);
        std::map<std::pair<uint64_t, std::string>, int> gid;
        json groups = json::array();
        for (auto& [key, s] : k->sites) {
            if (!uf.parent.count(key)) continue;
            auto root = uf.find(key);
            if (!gid.count(root)) {
                gid[root] = static_cast<int>(groups.size()) + 1;
                groups.push_back({{"id", gid[root]}, {"members", json::array()}, {"shared", 0}});
            }
            s.group = gid[root];
        }
        for (const auto& [ab, n] : k->pairs)
            if (n) groups[gid[uf.find(ab.first)] - 1]["shared"] = groups[gid[uf.find(ab.first)] - 1]["shared"].get<uint64_t>() + n;

        std::vector<SiteAgg*> sorder;
        for (auto& [_, s] : k->sites) sorder.push_back(&s);
        std::stable_sort(sorder.begin(), sorder.end(),
                         [&](SiteAgg* a, SiteAgg* b) { return rankOf(a->metrics) > rankOf(b->metrics); });
        json sites = json::array();
        struct LineAgg { std::string file; uint32_t line; std::vector<std::string> pcs; std::set<std::string> kinds;
                         std::map<std::string, Value> metrics; std::set<int> groups; };
        std::map<std::pair<std::string, uint32_t>, LineAgg> lines;
        // Sites with no source line (no DWARF, or not attributed): one rollup, so --by line loses nothing.
        std::map<std::string, Value> noline_metrics;
        uint64_t noline_sites = 0;
        for (auto* s : sorder) {
            json j = {{"pc", hex(s->pc)}, {"pc_is", s->pc_is}, {"kind", s->kind}, {"attribution", s->attribution}};
            if (s->instr) {
                j["isa"] = s->instr->isa;
                j["disassembly"] = s->instr->disassembly;
                j["kernel_db_name"] = s->instr->kernel;
                if (!s->instr->source_file.empty()) {
                    j["source_file"] = s->instr->source_file;
                    j["line"] = s->instr->line;
                    j["column"] = s->instr->column;
                    LineAgg& l = lines[{s->instr->source_file, s->instr->line}];
                    l.file = s->instr->source_file;
                    l.line = s->instr->line;
                    l.pcs.push_back(hex(s->pc));
                    l.kinds.insert(s->kind);
                    for (const auto& [n, v] : s->metrics) combine(in.metric(n)->agg, l.metrics[n], v);
                    if (s->group > 0) l.groups.insert(s->group);
                }
            }
            if (!s->instr || s->instr->source_file.empty()) {
                ++noline_sites;
                for (const auto& [n, v] : s->metrics) combine(in.metric(n)->agg, noline_metrics[n], v);
            }
            j["metrics"] = metricsJson(s->metrics);
            if (!s->attrs.empty()) j["attrs"] = s->attrs;
            j["records"] = s->records;
            j["group"] = s->group > 0 ? json(s->group) : json(nullptr);
            if (s->group > 0) {
                std::string where = s->instr && !s->instr->source_file.empty()
                    ? s->instr->source_file.substr(s->instr->source_file.rfind('/') + 1) + ":" + std::to_string(s->instr->line)
                    : hex(s->pc);
                groups[s->group - 1]["members"].push_back({{"pc", hex(s->pc)}, {"kind", s->kind}, {"where", where},
                                                           {rank, valueJson(s->metrics.count(rank) ? s->metrics[rank] : Value{0})}});
            }
            if (s->attribution != "ok") {
                json& u = unattributed[s->attribution];
                if (u.is_null()) u = {{"sites", 0}, {"records", 0}, {rank, 0.0}};
                u["sites"] = u["sites"].get<uint64_t>() + 1;
                u["records"] = u["records"].get<uint64_t>() + s->records;
                u[rank] = u[rank].get<double>() + rankOf(s->metrics);
            }
            sites.push_back(j);
        }
        std::vector<LineAgg*> lorder;
        for (auto& [_, l] : lines) lorder.push_back(&l);
        std::stable_sort(lorder.begin(), lorder.end(),
                         [&](LineAgg* a, LineAgg* b) { return rankOf(a->metrics) > rankOf(b->metrics); });
        // Omniprobe comparison: per dispatch, because the two runs may cover different dispatch counts.
        auto opk = op.find(normKernel(k->kernel));
        json opsum;
        std::set<std::pair<std::string, uint32_t>> op_seen;
        if (opk != op.end()) op_matched.insert(opk->first);
        json ljson = json::array();
        for (auto* l : lorder) {
            json lj = {{"source_file", l->file}, {"line", l->line}, {"pcs", l->pcs},
                       {"kinds", std::vector<std::string>(l->kinds.begin(), l->kinds.end())},
                       {"metrics", metricsJson(l->metrics)},
                       {"groups", std::vector<int>(l->groups.begin(), l->groups.end())}};
            if (opk != op.end()) {
                auto key = std::make_pair(baseName(l->file), l->line);
                auto ol = opk->second.lines.find(key);
                if (ol == opk->second.lines.end()) {
                    lj["omniprobe"] = nullptr;
                } else {
                    op_seen.insert(key);
                    double misses = l->metrics.count("misses") ? scalar(l->metrics["misses"]) : 0.0;
                    double used_pd = ol->second.used / opk->second.dispatches;
                    json oj = {{"lines_used", valueJson({ol->second.used})},
                               {"lines_needed", valueJson({ol->second.needed})},
                               {"excess_cache_lines", valueJson({ol->second.excess})},
                               {"isa", std::vector<std::string>(ol->second.isa.begin(), ol->second.isa.end())},
                               {"reuse_captured", used_pd > 0 ? json(1.0 - (misses / k->dispatch_ids.size()) / used_pd)
                                                              : json(nullptr)}};
                    lj["omniprobe"] = oj;
                }
            }
            ljson.push_back(lj);
        }
        if (opk != op.end()) {
            json only = json::array();
            for (const auto& [key, ol] : opk->second.lines)
                if (!op_seen.count(key) && ol.used > 0)
                    only.push_back({{"source_file", key.first}, {"line", key.second},
                                    {"lines_used", valueJson({ol.used})}, {"excess_cache_lines", valueJson({ol.excess})}});
            opsum = {{"dispatches", opk->second.dispatches}, {"lines_without_simulator_data", only}};
        }

        json kj = {{"kernel", k->kernel}, {"kernel_symbol", k->symbol}, {"code_object", k->code_object},
                   {"code_target", k->code_target}, {"dispatches", k->dispatch_ids.size()},
                   {"dispatch_ids", k->dispatch_ids}, {"incomplete_dispatches", k->incomplete},
                   {"workgroups", k->workgroups}, {"workgroups_observed", k->workgroups_observed},
                   {"totals", metricsJson(ktotals[k])}, {"sites", sites}, {"lines", ljson}, {"groups", groups},
                   {"without_source_line", {{"sites", noline_sites}, {"metrics", metricsJson(noline_metrics)}}}};
        if (!opt.omniprobe_json.empty()) kj["omniprobe"] = opsum;
        kout.push_back(kj);
    }
    out["kernels"] = kout;
    if (!opt.omniprobe_json.empty()) {
        std::vector<std::string> unmatched;
        for (const auto& [name, _] : op)
            if (!op_matched.count(name)) unmatched.push_back(name);
        out["omniprobe"] = {{"path", opt.omniprobe_json}, {"dispatch_records", op_records},
                            {"reuse_captured", "1 - (simulator misses per dispatch) / (Omniprobe cache_lines_used per dispatch), per source line"},
                            {"kernels_without_simulator_data", unmatched}};
    }
    out["unattributed"] = unattributed;
    out["notes"] = attr.notes;
    return out;
}

namespace {

std::string fmtNum(const json& v)
{
    if (v.is_null()) return "-";
    if (v.is_string()) return v.get<std::string>();
    if (!v.is_number() && !v.is_array()) return v.dump();
    if (v.is_array()) return "[" + std::to_string(v.size()) + "]";
    if (v.is_number_integer()) return std::to_string(v.get<int64_t>());
    char buf[32];
    snprintf(buf, sizeof(buf), "%.4g", v.get<double>());
    return buf;
}

std::string shortFile(const std::string& f) { return f.substr(f.rfind('/') + 1); }

void table(std::FILE* out, const std::vector<std::vector<std::string>>& rows)
{
    std::vector<size_t> w;
    for (const auto& r : rows)
        for (size_t i = 0; i < r.size(); ++i) {
            if (w.size() <= i) w.push_back(0);
            w[i] = std::max(w[i], r[i].size());
        }
    for (const auto& r : rows) {
        std::string line = "  ";
        for (size_t i = 0; i < r.size(); ++i) {
            std::string cell = r[i];
            if (i + 1 < r.size()) cell.resize(w[i], ' ');
            line += cell + (i + 1 < r.size() ? "  " : "");
        }
        fprintf(out, "%s\n", line.c_str());
    }
}

} // namespace

void writeText(const json& r, const Options& opt, std::FILE* out)
{
    const std::string rank = r["rank_by"].get<std::string>();
    std::vector<std::string> cols = {rank};
    for (const auto& m : r["metrics"])
        if (m["name"] != rank && !m.contains("buckets") && cols.size() < 6) cols.push_back(m["name"]);

    const json& in = r["input"];
    fprintf(out, "\n=== Simulator results: %s (%s) ===============\n", in["schema"].get<std::string>().c_str(),
            in["reader"].get<std::string>().c_str());
    fprintf(out, "input: %s, %zu dispatch record(s)%s\n", in["path"].get<std::string>().c_str(),
            in["dispatch_records"].get<size_t>(), in["summary"].is_null() ? ", no summary record" : "");
    for (const auto& c : in["context"]) {
        if (c.value("record", "") == "l2" && c.contains("sets") && c.contains("ways") && c.contains("line") &&
            c.value("size_bytes", json()).is_number_unsigned())
            fprintf(out, "context: L2 '%s' %s sets x %s ways x %s B = %s KiB (simulator-reported)\n",
                    c.value("name", "").c_str(), fmtNum(c["sets"]).c_str(), fmtNum(c["ways"]).c_str(),
                    fmtNum(c["line"]).c_str(), std::to_string(c.value("size_bytes", 0) / 1024).c_str());
        else if (c.value("record", "") != "plugin")
            fprintf(out, "context: %s\n", c.dump().c_str());
    }
    for (const auto& c : r["code_objects"]) {
        std::string st = c["status"];
        std::string files;
        for (const auto& f : c.value("files", json::array())) files += (files.empty() ? "" : ", ") + f.get<std::string>();
        fprintf(out, "code object %s: %s%s%s%s\n", c["hash"].get<std::string>().c_str(), st.c_str(),
                files.empty() ? "" : " -> ", files.c_str(),
                c.contains("label") ? (" (" + c["label"].get<std::string>() + ")").c_str() : "");
    }
    for (const auto& w : in["warnings"]) fprintf(out, "warning: %s\n", w.get<std::string>().c_str());
    for (const auto& n : r["notes"]) fprintf(out, "note: %s\n", n.get<std::string>().c_str());

    for (const auto& k : r["kernels"]) {
        fprintf(out, "\n--- %s: %s dispatch(es)", k["kernel"].get<std::string>().c_str(),
                fmtNum(k["dispatches"]).c_str());
        for (const auto& c : cols) fprintf(out, ", %s %s", c.c_str(), fmtNum(k["totals"].value(c, json())).c_str());
        if (k["incomplete_dispatches"].get<uint64_t>()) fprintf(out, ", %s incomplete", fmtNum(k["incomplete_dispatches"]).c_str());
        if (k["workgroups_observed"] != k["workgroups"])
            fprintf(out, ", sampled %s of %s workgroups", fmtNum(k["workgroups_observed"]).c_str(), fmtNum(k["workgroups"]).c_str());
        fprintf(out, "\n  code object: %s\n", k["code_object"].get<std::string>().c_str());

        std::vector<std::vector<std::string>> rows;
        int n = 0;
        if (opt.by == "line") {
            const bool cmp = k.contains("omniprobe");
            std::vector<std::string> h = {"#", "source"};
            h.insert(h.end(), cols.begin(), cols.end());
            if (cmp) h.insert(h.end(), {"lines_used(op)", "reuse_captured"});
            h.insert(h.end(), {"kinds", "pcs", "group"});
            rows.push_back(h);
            for (const auto& l : k["lines"]) {
                if (++n > opt.top) break;
                std::vector<std::string> row = {std::to_string(n), shortFile(l["source_file"]) + ":" + fmtNum(l["line"])};
                for (const auto& c : cols) row.push_back(fmtNum(l["metrics"].value(c, json())));
                if (cmp) {
                    const json& o = l.value("omniprobe", json());
                    row.push_back(o.is_null() ? "-" : fmtNum(o["lines_used"]));
                    char buf[16] = "-";
                    if (!o.is_null() && o["reuse_captured"].is_number())
                        snprintf(buf, sizeof(buf), "%.3f", o["reuse_captured"].get<double>());
                    row.push_back(buf);
                }
                std::string kinds, pcs, grp;
                for (const auto& x : l["kinds"]) kinds += (kinds.empty() ? "" : ",") + x.get<std::string>();
                for (const auto& x : l["pcs"]) pcs += (pcs.empty() ? "" : ",") + x.get<std::string>();
                for (const auto& x : l["groups"]) grp += (grp.empty() ? "G" : ",G") + std::to_string(x.get<int>());
                row.insert(row.end(), {kinds, pcs, grp.empty() ? "-" : grp});
                rows.push_back(row);
            }
            const json& nl = k["without_source_line"];
            if (nl["sites"].get<uint64_t>() > 0) {
                std::vector<std::string> row = {"-", "(no source line: " + fmtNum(nl["sites"]) + " sites, see --by pc)"};
                for (const auto& c : cols) row.push_back(fmtNum(nl["metrics"].value(c, json())));
                if (cmp) row.insert(row.end(), {"-", "-"});
                row.insert(row.end(), {"-", "-", "-"});
                rows.push_back(row);
            }
        } else {
            std::vector<std::string> h = {"#", "pc", "kind"};
            h.insert(h.end(), cols.begin(), cols.end());
            h.insert(h.end(), {"source", "instruction", "group"});
            rows.push_back(h);
            for (const auto& s : k["sites"]) {
                if (++n > opt.top) break;
                std::vector<std::string> row = {std::to_string(n), s["pc"], s["kind"].get<std::string>().empty() ? "-" : s["kind"].get<std::string>()};
                for (const auto& c : cols) row.push_back(fmtNum(s["metrics"].value(c, json())));
                std::string src = s.contains("source_file") ? shortFile(s["source_file"]) + ":" + fmtNum(s["line"]) + ":" + fmtNum(s["column"])
                                  : s["attribution"] == "ok" ? "(no source line)" : "(" + s["attribution"].get<std::string>() + ")";
                row.push_back(src);
                row.push_back(s.value("disassembly", "-"));
                row.push_back(s["group"].is_null() ? "-" : "G" + fmtNum(s["group"]));
                rows.push_back(row);
            }
        }
        table(out, rows);
        if (static_cast<size_t>(opt.top) < (opt.by == "line" ? k["lines"].size() : k["sites"].size()))
            fprintf(out, "  ... %zu more (--top, or -t json for all)\n",
                    (opt.by == "line" ? k["lines"].size() : k["sites"].size()) - opt.top);
        for (const auto& g : k["groups"]) {
            std::string members;
            for (const auto& m : g["members"]) members += (members.empty() ? "" : ", ") + m["where"].get<std::string>() + " (" + m["pc"].get<std::string>() + ")";
            fprintf(out, "  G%s: %s share cache lines (%s line overlaps); the split of %s between them depends on scheduling\n",
                    fmtNum(g["id"]).c_str(), members.c_str(), fmtNum(g["shared"]).c_str(), rank.c_str());
        }
    }
    if (!r["unattributed"].empty()) {
        fprintf(out, "\n--- unattributed sites\n");
        for (const auto& [reason, u] : r["unattributed"].items())
            fprintf(out, "  %s: %s site(s), %s record(s), %s %s\n", reason.c_str(), fmtNum(u["sites"]).c_str(),
                    fmtNum(u["records"]).c_str(), rank.c_str(), fmtNum(u[rank]).c_str());
    }
    fprintf(out, "=== End of simulator results ===============\n");
}

} // namespace simimport
