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


// Matches simulator code-object images to code-object files and maps
// ELF virtual addresses to kernelDB instructions.

#include "sim_import.h"

#include <elf.h>
#include <fcntl.h>
#include <unistd.h>

#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>

#include "include/kernelDB.h"

namespace simimport {

namespace {

std::vector<uint8_t> readFile(const std::string& path)
{
    std::ifstream f(path, std::ios::binary);
    if (!f) throw std::runtime_error("cannot open " + path);
    return std::vector<uint8_t>(std::istreambuf_iterator<char>(f), {});
}

bool isElf64(const std::vector<uint8_t>& b)
{
    return b.size() >= sizeof(Elf64_Ehdr) && memcmp(b.data(), ELFMAG, SELFMAG) == 0 &&
           b[EI_CLASS] == ELFCLASS64;
}

struct Segment {
    uint64_t vaddr;
    std::vector<uint8_t> bytes;
};

// PT_LOAD segments of an ELF file, executable or not, as file bytes.
void loadSegments(const std::vector<uint8_t>& b, bool exec, std::vector<Segment>& out)
{
    const auto* eh = reinterpret_cast<const Elf64_Ehdr*>(b.data());
    for (unsigned i = 0; i < eh->e_phnum; ++i) {
        if (eh->e_phentsize < sizeof(Elf64_Phdr) || eh->e_phoff > b.size() ||
            i > (b.size() - eh->e_phoff) / eh->e_phentsize)
            throw std::runtime_error("truncated program header");
        uint64_t off = eh->e_phoff + static_cast<uint64_t>(i) * eh->e_phentsize;
        if (sizeof(Elf64_Phdr) > b.size() - off) throw std::runtime_error("truncated program header");
        Elf64_Phdr ph;
        memcpy(&ph, b.data() + off, sizeof(ph));
        if (ph.p_type != PT_LOAD || ph.p_filesz == 0 || (((ph.p_flags & PF_X) != 0) != exec)) continue;
        if (ph.p_offset > b.size() || ph.p_filesz > b.size() - ph.p_offset)
            throw std::runtime_error("segment past end of file");
        out.push_back({ph.p_vaddr, std::vector<uint8_t>(b.begin() + ph.p_offset,
                                                          b.begin() + ph.p_offset + ph.p_filesz)});
    }
}

// Runs f with stdout sent to stderr: kernelDB reports progress on stdout,
// which may be where our report goes.
template <typename F> void quietStdout(F&& f)
{
    fflush(stdout);
    int saved = dup(1);
    dup2(2, 1);
    try {
        f();
    } catch (...) {
        fflush(stdout);
        dup2(saved, 1);
        close(saved);
        throw;
    }
    fflush(stdout);
    dup2(saved, 1);
    close(saved);
}

std::string stripDisassembly(const std::string& s)
{
    std::string t = s.substr(0, s.find("//"));
    size_t a = t.find_first_not_of(" \t");
    size_t e = t.find_last_not_of(" \t\r\n");
    if (a == std::string::npos) return "";
    t = t.substr(a, e - a + 1);
    // Collapse the column padding llvm-objdump inserts between mnemonic and operands.
    std::string r;
    bool space = false;
    for (char c : t) {
        if (c == ' ' || c == '\t') { space = true; continue; }
        if (space && !r.empty()) r += ' ';
        space = false;
        r += c;
    }
    return r;
}

} // namespace

std::string targetOfElf(const std::vector<uint8_t>& b)
{
    if (!isElf64(b)) return "";
    const auto* eh = reinterpret_cast<const Elf64_Ehdr*>(b.data());
    if (eh->e_machine != EM_AMDGPU) return "";
    // EF_AMDGPU_MACH values from llvm/BinaryFormat/ELF.h.
    static const std::map<unsigned, const char*> mach = {
        {0x02c, "gfx900"}, {0x02f, "gfx906"}, {0x030, "gfx908"}, {0x036, "gfx1030"}, {0x037, "gfx1031"},
        {0x038, "gfx1032"}, {0x03f, "gfx90a"}, {0x040, "gfx940"}, {0x041, "gfx1100"}, {0x046, "gfx1101"},
        {0x047, "gfx1102"}, {0x048, "gfx1200"}, {0x04b, "gfx941"}, {0x04c, "gfx942"}, {0x04e, "gfx1201"},
        {0x04f, "gfx950"}};
    auto it = mach.find(eh->e_flags & 0x0ff);
    return it == mach.end() ? "" : it->second;
}

struct Attributor::Candidate {
    std::string path;          // file on disk (an extracted temp file for bundles)
    std::string label;         // what the user named
    std::vector<Segment> exec, data;
    std::unique_ptr<kernelDB::kernelDB> db;
    std::map<uint64_t, InstrInfo> index;
    bool indexed = false;
    std::string target;        // the processor the index was disassembled for
};

Attributor::Attributor()
{
    const char* t = getenv("TMPDIR");
    std::string tmpl = std::string(t && t[0] ? t : "/tmp") + "/omniprobe-sim-import-XXXXXX";
    std::vector<char> buf(tmpl.begin(), tmpl.end());
    buf.push_back('\0');
    if (!mkdtemp(buf.data())) throw std::runtime_error("cannot create a temporary directory under " + tmpl);
    tmpdir_ = buf.data();
}

Attributor::~Attributor()
{
    quietStdout([&] { candidates_.clear(); });   // kernelDB's destructor prints on stdout
    std::error_code ec;
    std::filesystem::remove_all(tmpdir_, ec);
}

void Attributor::addCandidateFile(const std::string& path, bool fromBinary)
{
    auto bytes = readFile(path);
    if (!fromBinary && isElf64(bytes)) {
        addElf(path, path);
        return;
    }
    // A host binary with .hip_fatbin, or an offload bundle: extracted per target on demand.
    pending_files_.push_back({path, fromBinary});
}

void Attributor::addElf(const std::string& path, const std::string& label)
{
    auto bytes = readFile(path);
    if (!isElf64(bytes)) throw std::runtime_error(label + " is not a 64-bit ELF code object");
    auto c = std::make_unique<Candidate>();
    c->path = path;
    c->label = label;
    loadSegments(bytes, true, c->exec);
    loadSegments(bytes, false, c->data);
    if (c->exec.empty()) {
        notes.push_back(label + ": no executable segment; it can match nothing");
        return;
    }
    for (const auto& o : candidates_)
        if (o->exec.size() == c->exec.size() && readFile(o->path) == bytes) {
            notes.push_back(label + " is byte-identical to " + o->label + "; counted once");
            return;
        }
    candidates_.push_back(std::move(c));
}

void Attributor::extractFor(const std::string& target)
{
    // Keyed and labelled by processor: "gfx90a" and "gfx90a:sramecc+:xnack-" select the same code
    // object, and one label per file keeps the views consistent.
    const std::string proc = kernelDB::mcpuOfIsa(target);
    if (target.empty() || extracted_targets_.count(proc)) return;
    extracted_targets_[proc] = true;
    std::vector<std::string> isas = {kernelDB::isaOfTarget(target)};
    for (const auto& [file, fromBinary] : pending_files_) {
        std::vector<std::string> cos;
        quietStdout([&] { cos = extractCodeObjects(isas, file); });
        if (cos.empty()) {
            notes.push_back(file + ": no " + proc + " code object found");
            continue;
        }
        for (size_t i = 0; i < cos.size(); ++i) {
            // Move kernelDB's temp file into our directory so it is cleaned up with it.
            std::string dst = tmpdir_ + "/co" + std::to_string(candidates_.size()) + "-" + std::to_string(i);
            std::error_code ec;
            std::filesystem::rename(cos[i], dst, ec);
            if (ec) {   // another filesystem: copy, then drop kernelDB's file
                std::filesystem::copy_file(cos[i], dst, ec);
                std::filesystem::remove(cos[i]);
                if (ec) throw std::runtime_error("cannot copy " + cos[i] + " to " + dst + ": " + ec.message());
            }
            addElf(dst, file + "[" + proc + " #" + std::to_string(i) + "]");
        }
    }
}

const Attributor::Match& Attributor::match(const std::string& co_hash, const std::vector<uint8_t>* image,
                                           const std::string& code_target)
{
    auto it = matches_.find(co_hash);
    if (it != matches_.end()) return it->second;
    extractFor(target_override_.empty() ? code_target : target_override_);
    Match m;
    if (!image) {
        m.status = Match::NoImage;
        return matches_[co_hash] = m;
    }
    for (size_t i = 0; i < candidates_.size(); ++i) {
        const Candidate& c = *candidates_[i];
        bool ok = true;
        for (const auto& s : c.exec) {
            if (s.vaddr > image->size() || s.bytes.size() > image->size() - s.vaddr ||
                memcmp(image->data() + s.vaddr, s.bytes.data(), s.bytes.size()) != 0) {
                ok = false;
                break;
            }
        }
        if (!ok) continue;
        if (m.files.empty()) {
            m.candidate = static_cast<int>(i);
            for (const auto& s : c.data)
                for (size_t k = 0; k < s.bytes.size(); ++k)
                    if (s.vaddr >= image->size() || k >= image->size() - s.vaddr || (*image)[s.vaddr + k] != s.bytes[k])
                        ++m.nonexec_bytes_differing;
        }
        m.files.push_back(c.label);
    }
    m.status = m.files.empty() ? Match::NoMatch : m.files.size() == 1 ? Match::Matched : Match::Ambiguous;
    if (m.status != Match::Matched) m.candidate = -1;
    return matches_[co_hash] = m;
}

const InstrInfo* Attributor::lookup(int candidate, uint64_t rel, const std::string& code_target,
                                    std::string& why)
{
    why = "pc_not_an_instruction";
    if (candidate < 0 || candidate >= static_cast<int>(candidates_.size())) return nullptr;
    Candidate& c = *candidates_[candidate];
    if (!c.indexed) {
        std::string target = target_override_.empty() ? code_target : target_override_;
        if (target.empty() || target == "unknown") {
            // Not marked indexed: a later dispatch of this code object may name its target.
            why = "no_target";
            return nullptr;
        }
        c.indexed = true;
        c.target = target;
        // kernelDB treats a file as a code object by its .hsaco suffix.
        std::string link = tmpdir_ + "/idx" + std::to_string(candidate) + ".hsaco";
        std::filesystem::create_symlink(std::filesystem::absolute(c.path), link);
        quietStdout([&] { c.db = std::make_unique<kernelDB::kernelDB>(target, link); });
        std::vector<std::string> names;
        c.db->getKernels(names);
        for (const auto& name : names) {
            auto& k = c.db->getKernel(name);
            for (const auto& [address, ins] : k.getInstructionIndex()) {
                InstrInfo info;
                info.kernel = name;
                info.isa = ins.inst_;
                info.disassembly = stripDisassembly(ins.disassembly_);
                if (ins.path_id_ != MISSING_SOURCE_INFO && ins.path_id_ != 0) {
                    info.source_file = k.getFileName(ins.path_id_);
                    info.line = ins.line_;
                    info.column = ins.column_;
                }
                c.index.emplace(address, std::move(info));
            }
        }
        if (c.index.empty()) notes.push_back(c.label + ": kernelDB found no instructions");
    }
    auto it = c.index.find(rel);
    return it == c.index.end() ? nullptr : &it->second;
}

std::string Attributor::candidatePath(int candidate) const
{
    if (candidate < 0 || candidate >= static_cast<int>(candidates_.size())) return "";
    return candidates_[candidate]->label;
}

} // namespace simimport
