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


// Reads rocjitsu plugin JSONL into the envelope-1 model. Envelope schemas
// describe themselves in a "plugin" header record; schemas written before the
// envelope are read by adapters that supply the same information.

#include "sim_import.h"

#include <algorithm>
#include <fstream>
#include <functional>
#include <set>
#include <stdexcept>

namespace simimport {

namespace {

struct Error : std::runtime_error {
    Error(const std::string& path, size_t line, const std::string& what)
        : std::runtime_error(path + ":" + std::to_string(line) + ": " + what) {}
};

uint64_t parseHex(const json& v, const char* field)
{
    if (!v.is_string())
        throw std::runtime_error(std::string(field) + " must be a hex string");
    const std::string& s = v.get_ref<const std::string&>();
    if (s.size() < 3 || s[0] != '0' || (s[1] != 'x' && s[1] != 'X'))
        throw std::runtime_error(std::string(field) + " must start with 0x: " + s);
    if (s.size() > 18 || s.find_first_not_of("0123456789abcdefABCDEF", 2) != std::string::npos)
        throw std::runtime_error(std::string(field) + " is not a 64-bit hex number: " + s);
    return std::stoull(s.substr(2), nullptr, 16);
}

std::vector<uint8_t> base64Decode(const std::string& in)
{
    static int8_t table[256];
    static bool init = false;
    if (!init) {
        for (int i = 0; i < 256; ++i) table[i] = -1;
        const char* a = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        for (int i = 0; i < 64; ++i) table[static_cast<uint8_t>(a[i])] = static_cast<int8_t>(i);
        init = true;
    }
    std::vector<uint8_t> out;
    out.reserve(in.size() * 3 / 4);
    uint32_t acc = 0;
    int bits = 0;
    for (char c : in) {
        if (c == '=') break;
        int8_t v = table[static_cast<uint8_t>(c)];
        if (v < 0) throw std::runtime_error("invalid base64");
        acc = (acc << 6) | static_cast<uint32_t>(v);
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            out.push_back(static_cast<uint8_t>((acc >> bits) & 0xff));
        }
    }
    return out;
}

uint64_t fnv1a64(const std::vector<uint8_t>& b)
{
    uint64_t h = 0xcbf29ce484222325ull;
    for (uint8_t c : b) { h ^= c; h *= 0x100000001b3ull; }
    return h;
}

std::string hex16(uint64_t v)
{
    char buf[17];
    snprintf(buf, sizeof(buf), "%016llx", static_cast<unsigned long long>(v));
    return buf;
}

Agg parseAgg(const std::string& s)
{
    if (s == "sum") return Agg::Sum;
    if (s == "max") return Agg::Max;
    if (s == "min") return Agg::Min;
    throw std::runtime_error("unknown aggregation '" + s + "' (sum, max, min)");
}

uint64_t getU64(const json& rec, const char* field, uint64_t dflt = 0)
{
    auto it = rec.find(field);
    if (it == rec.end() || it->is_null()) return dflt;
    if (!it->is_number_unsigned())
        throw std::runtime_error(std::string(field) + " must be an unsigned integer");
    return it->get<uint64_t>();
}

std::string getStr(const json& rec, const char* field, const std::string& dflt = "")
{
    auto it = rec.find(field);
    if (it == rec.end() || it->is_null()) return dflt;
    if (!it->is_string()) throw std::runtime_error(std::string(field) + " must be a string");
    return it->get<std::string>();
}

// Per-schema behaviour. An adapter turns one record into envelope form; the
// envelope reader is the identity on records but needs a header first.
struct Reader {
    std::string name;
    std::string plugin;
    std::vector<MetricDecl> metrics;          // fixed table for adapters
    std::string rank_by;
    bool pc_is_decimal = false;               // pre-envelope memory_behavior/precision
    std::function<void(json&)> fixDispatch;   // field renames into envelope names
    std::function<void(json&)> fixSite;
};

MetricDecl sum(const char* n, const char* unit, const char* desc) { return {n, Agg::Sum, unit, desc, {}}; }

std::map<std::string, Reader> makeAdapters()
{
    std::map<std::string, Reader> r;

    Reader l2;
    l2.name = "adapter:l2_miss.v1";
    l2.plugin = "l2_miss";
    l2.metrics = {sum("misses", "L2 allocations", "L2 misses issued by this instruction"),
                  sum("hits", "requests", "L2 hits"),
                  sum("bypasses", "requests", "uncached (UC) requests that bypassed the L2"),
                  sum("evictions", "lines", "lines this instruction's misses evicted"),
                  sum("touched_lines", "lines", "distinct L2 lines touched, summed over dispatches"),
                  sum("missed_lines", "lines", "distinct L2 lines missed, summed over dispatches")};
    l2.rank_by = "misses";
    l2.fixDispatch = [](json& d) {
        if (d.contains("id") && !d.contains("dispatch_id")) d["dispatch_id"] = d["id"];
        if (d.contains("rows") && !d.contains("sites")) d["sites"] = std::move(d["rows"]);
    };
    r["rocjitsu.l2_miss.v1"] = l2;

    // Written by the hybrid fork before the envelope: no code identity, and
    // ratios/means instead of sums. Means are turned back into sums where the
    // sample count is present; ratios are dropped (derivable from the sums).
    Reader mb;
    mb.name = "adapter:memory_behavior.v1";
    mb.plugin = "memory_behavior";
    mb.metrics = {sum("executions", "wave instructions", "executions of this instruction"),
                  sum("requesting_lanes", "lanes", "lanes that issued a request"),
                  sum("bytes_requested", "bytes", "bytes requested"),
                  sum("lines_touched", "lines", "cache lines touched (global)"),
                  sum("lines_ideal", "lines", "cache lines a fully coalesced access would touch"),
                  sum("lds_accesses", "accesses", "LDS accesses"),
                  sum("lds_bank_ways", "ways", "LDS bank ways (serialisation), summed"),
                  sum("lds_ways_ideal", "ways", "conflict-free LDS ways, summed"),
                  sum("shadow_samples", "samples", "latency-shadow samples"),
                  sum("shadow_instructions_sum", "instructions", "instructions in the shadow, summed over samples"),
                  sum("shadow_arithmetic_sum", "instructions", "arithmetic instructions in the shadow, summed over samples")};
    mb.rank_by = "lines_touched";
    mb.pc_is_decimal = true;
    mb.fixDispatch = [](json& d) {
        if (d.contains("kernel") && !d.contains("kernel_name")) d["kernel_name"] = d["kernel"];
    };
    mb.fixSite = [](json& s) {
        // Means become sums only when the sample count is there; without it they are dropped.
        for (const char* m : {"shadow_instructions", "shadow_arithmetic"})
            if (s.contains(m)) {
                if (s.contains("shadow_samples"))
                    s[std::string(m) + "_sum"] = s[m].get<double>() * s["shadow_samples"].get<double>();
                s.erase(m);
            }
        s.erase("coalescing_ratio");
        s.erase("lds_conflict_ratio");
        for (const char* b : {"is_load"})
            if (s.contains(b) && s[b].is_boolean()) s[b] = s[b].get<bool>() ? "true" : "false";
    };
    r["rocjitsu.memory_behavior.v1"] = mb;

    Reader pr;
    pr.name = "adapter:precision.v1";
    pr.plugin = "precision";
    pr.metrics = {sum("executions", "wave instructions", "executions"),
                  sum("values", "values", "floating-point results inspected"),
                  sum("nan", "values", "NaN results"),
                  sum("inf", "values", "infinite results"),
                  sum("zero", "values", "zero results"),
                  sum("subnormal", "values", "subnormal results"),
                  sum("saturated", "values", "saturated results"),
                  {"max_abs", Agg::Max, "", "largest finite magnitude", {}},
                  {"min_abs", Agg::Min, "", "smallest non-zero magnitude", {}}};
    pr.rank_by = "nan";
    pr.pc_is_decimal = true;
    pr.fixDispatch = mb.fixDispatch;
    r["rocjitsu.precision.v1"] = pr;
    return r;
}

const std::map<std::string, std::string> rejected = {
    {"rocjitsu.instruction_mix.v1", "keyed by mnemonic, not by PC; nothing to attribute"},
};

} // namespace

void combine(Agg agg, Value& into, const Value& v)
{
    if (into.empty()) { into = v; return; }
    size_t common = std::min(into.size(), v.size());
    for (size_t i = common; i < v.size(); ++i) into.push_back(v[i]);   // longer histogram: take its tail
    for (size_t i = 0; i < common; ++i) {
        switch (agg) {
        case Agg::Sum: into[i] += v[i]; break;
        case Agg::Max: if (v[i] > into[i]) into[i] = v[i]; break;
        case Agg::Min: if (v[i] < into[i]) into[i] = v[i]; break;
        }
    }
}

const MetricDecl* Input::metric(const std::string& name) const
{
    for (const auto& m : metrics)
        if (m.name == name) return &m;
    return nullptr;
}

std::vector<std::pair<std::string, std::string>> knownSchemas()
{
    std::vector<std::pair<std::string, std::string>> out;
    for (const auto& [k, v] : makeAdapters()) out.push_back({k, v.name});
    for (const auto& [k, v] : rejected) out.push_back({k, "rejected: " + v});
    out.push_back({"rocjitsu.<plugin>.v<N> with a plugin header", "envelope 1 (generic)"});
    return out;
}

Input readInput(const std::string& path)
{
    std::ifstream f(path);
    if (!f) throw std::runtime_error("cannot open " + path);

    static const std::map<std::string, Reader> adapters = makeAdapters();
    Input in;
    in.path = path;
    Reader envelope;
    envelope.name = "envelope";
    const Reader* reader = nullptr;
    std::map<uint64_t, size_t> by_id;    // dispatch_id -> index in in.dispatches
    std::set<uint64_t> late_only;        // ids seen only in late records so far

    std::string text;
    size_t lineno = 0;
    while (std::getline(f, text)) {
        ++lineno;
        if (text.find_first_not_of(" \t\r") == std::string::npos) continue;
        json rec;
        try {
            rec = json::parse(text);
        } catch (const json::parse_error& e) {
            throw Error(path, lineno, std::string("invalid JSON: ") + e.what());
        }
        try {
            if (!rec.is_object()) throw std::runtime_error("record is not an object");
            std::string schema = getStr(rec, "schema");
            std::string type = getStr(rec, "record");
            if (schema.empty() || type.empty()) throw std::runtime_error("missing schema or record");
            if (in.schema.empty()) {
                in.schema = schema;
                if (auto r = rejected.find(schema); r != rejected.end())
                    throw std::runtime_error("schema " + schema + " cannot be imported: " + r->second);
                if (auto a = adapters.find(schema); a != adapters.end()) {
                    reader = &a->second;
                    in.plugin = reader->plugin;
                    in.metrics = reader->metrics;
                    in.rank_by = reader->rank_by;
                } else if (type == "plugin") {
                    reader = &envelope;
                } else {
                    throw std::runtime_error("unknown schema " + schema +
                                             " and no plugin header (see --list-schemas)");
                }
                in.reader = reader->name;
            } else if (schema != in.schema) {
                throw std::runtime_error("schema changes from " + in.schema + " to " + schema +
                                         "; one file holds one plugin's output");
            }

            if (type == "plugin") {
                if (reader != &envelope) throw std::runtime_error("plugin header in a pre-envelope schema");
                if (!in.plugin.empty()) throw std::runtime_error("second plugin header");
                in.plugin = getStr(rec, "plugin");
                if (getU64(rec, "envelope", 0) != 1)
                    throw std::runtime_error("unsupported envelope version (this importer reads 1)");
                in.rank_by = getStr(rec, "rank_by");
                if (!rec.contains("metrics") || !rec["metrics"].is_object())
                    throw std::runtime_error("plugin header needs a metrics object");
                for (auto& [name, d] : rec["metrics"].items()) {
                    MetricDecl m;
                    m.name = name;
                    m.agg = parseAgg(getStr(d, "agg", "sum"));
                    m.unit = getStr(d, "unit");
                    m.desc = getStr(d, "desc");
                    if (d.contains("buckets")) m.buckets = d["buckets"].get<std::vector<double>>();
                    in.metrics.push_back(m);
                }
                if (!in.rank_by.empty() && !in.metric(in.rank_by))
                    throw std::runtime_error("rank_by names undeclared metric " + in.rank_by);
                json ctx = {{"record", "plugin"}};
                for (const char* k : {"plugin", "producer", "config"})
                    if (rec.contains(k)) ctx[k] = rec[k];
                in.context.push_back(ctx);
            } else if (reader == &envelope && in.plugin.empty()) {
                throw std::runtime_error("first record of an envelope file must be the plugin header");
            } else if (type == "code_object") {
                std::string hash = getStr(rec, "hash");
                auto bytes = base64Decode(getStr(rec, "bytes"));
                if (getU64(rec, "size", bytes.size()) != bytes.size())
                    throw std::runtime_error("code_object size does not match its bytes");
                if (hex16(fnv1a64(bytes)) != hash)
                    in.warnings.push_back("line " + std::to_string(lineno) + ": code_object hash " + hash +
                                          " is not the FNV-1a of its bytes (" + hex16(fnv1a64(bytes)) + ")");
                in.images[hash] = std::move(bytes);
            } else if (type == "dispatch" || type == "late") {
                if (reader->fixDispatch) reader->fixDispatch(rec);
                Dispatch d;
                d.id = getU64(rec, "dispatch_id");
                if (!rec.contains("dispatch_id")) throw std::runtime_error("dispatch without dispatch_id");
                d.kernel_name = getStr(rec, "kernel_name", "unknown");
                d.kernel_symbol = getStr(rec, "kernel_symbol");
                d.code_target = getStr(rec, "code_target");
                if (rec.contains("code_load_bias")) d.code_load_bias = parseHex(rec["code_load_bias"], "code_load_bias");
                d.co_hash = getStr(rec, "co_hash");
                if (d.code_load_bias == 0) d.co_hash.clear();
                if (!d.co_hash.empty() && !in.images.count(d.co_hash))
                    in.warnings.push_back("line " + std::to_string(lineno) + ": co_hash " + d.co_hash +
                                          " has no earlier code_object record");
                d.complete = rec.value("complete", true);
                d.workgroups = getU64(rec, "workgroups");
                d.workgroups_observed = getU64(rec, "workgroups_observed", d.workgroups);
                if (rec.contains("sites")) {
                    for (auto& s : rec["sites"]) {
                        if (reader->fixSite) reader->fixSite(s);
                        Site site;
                        if (!s.contains("pc")) throw std::runtime_error("site without pc");
                        if (reader->pc_is_decimal && s["pc"].is_number())
                            site.pc = s["pc"].get<uint64_t>();
                        else
                            site.pc = parseHex(s["pc"], "pc");
                        site.kind = getStr(s, "kind");
                        for (auto& [k, v] : s.items()) {
                            if (k == "pc" || k == "kind") continue;
                            const bool numeric_array = v.is_array() &&
                                std::all_of(v.begin(), v.end(), [](const json& e) { return e.is_number(); });
                            if (v.is_number() || numeric_array) {   // [] is a histogram with no entries
                                if (!in.metric(k))
                                    throw std::runtime_error("site field '" + k + "' is not a declared metric");
                                site.metrics[k] = v.is_number() ? Value{v.get<double>()} : v.get<Value>();
                            } else if (v.is_string()) {
                                site.attrs[k] = v.get<std::string>();
                            } else if (v.is_boolean()) {
                                site.attrs[k] = v.get<bool>() ? "true" : "false";
                            } else {
                                throw std::runtime_error("site field '" + k + "' is " + v.type_name() +
                                                         "; expected a number, an array of numbers or a string");
                            }
                        }
                        d.sites.push_back(std::move(site));
                    }
                }
                if (rec.contains("pairs"))
                    for (auto& p : rec["pairs"]) {
                        auto t = p.get<std::array<uint64_t, 3>>();
                        if (t[0] >= d.sites.size() || t[1] >= d.sites.size())
                            throw std::runtime_error("pairs entry points past the sites");
                        d.pairs.push_back(t);
                    }

                auto known = by_id.find(d.id);
                if (known == by_id.end()) {
                    if (type == "late") late_only.insert(d.id);
                    by_id[d.id] = in.dispatches.size();
                    in.dispatches.push_back(std::move(d));
                } else if (type == "late" || late_only.count(d.id)) {
                    if (type == "dispatch") {
                        // The dispatch record came after a late one: its header wins, sites add up.
                        late_only.erase(d.id);
                        std::swap(in.dispatches[known->second], d);   // d now holds the late sites
                    }
                    // Sites keep their identity through the report's (pc, kind) aggregation;
                    // appending is enough. Pairs index the late record's own sites.
                    Dispatch& into = in.dispatches[known->second];
                    size_t base = into.sites.size();
                    for (auto& s : d.sites) into.sites.push_back(std::move(s));
                    for (auto p : d.pairs) into.pairs.push_back({p[0] + base, p[1] + base, p[2]});
                } else {
                    throw std::runtime_error("duplicate dispatch_id " + std::to_string(d.id));
                }
            } else if (type == "summary") {
                in.summary = rec;
            } else {
                in.context.push_back(rec);
            }
        } catch (const Error&) {
            throw;
        } catch (const std::exception& e) {
            throw Error(path, lineno, e.what());
        }
    }
    if (in.schema.empty()) throw std::runtime_error(path + ": no records");
    for (uint64_t id : late_only)
        in.warnings.push_back("late record(s) for dispatch " + std::to_string(id) + " with no dispatch record");
    if (in.rank_by.empty() && !in.metrics.empty()) in.rank_by = in.metrics.front().name;
    if (in.summary.is_null())
        in.warnings.push_back("no summary record: the run did not reach shutdown, or the file is truncated");
    return in;
}

} // namespace simimport
