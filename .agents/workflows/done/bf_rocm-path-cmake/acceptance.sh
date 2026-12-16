#!/bin/bash
# Acceptance check for bf_rocm-path-cmake (AC-1..AC-6, AC-8; AC-7 is the ordinary test suite).
#
# usage: acceptance.sh [SRC]       SRC: Omniprobe source tree (default: this repository)
# env:   ROCM   the ROCm to build against           (default /opt/rocm-7.2.0)
#        OTHER  a different ROCm to put at /opt/rocm (default /opt/rocm-7.1.0)
#        WORK   scratch directory on a local disk   (default /tmp/opcm/acc)
#        PYBIN  directory with a python3 that has pyfiglet, for AC-6 (default: skip AC-6)
#        JOBS   build parallelism                   (default 32)
#
# Layouts are simulated in an unprivileged user+mount namespace (unshare -rm), which replaces
# /opt/rocm for the commands inside it only. Exit status: number of failed criteria.
set -u
SRC=$(cd "${1:-$(dirname "$0")/../../../..}" && pwd)
ROCM=${ROCM:-/opt/rocm-7.2.0}; OTHER=${OTHER:-/opt/rocm-7.1.0}
WORK=${WORK:-/tmp/opcm/acc}; JOBS=${JOBS:-32}; PYBIN=${PYBIN:-}
TOOLS=/opt/ohpc/pub/utils/cmake/3.25.2/bin:/opt/ohpc/pub/compiler/gcc/12.2.0/bin
TOOLS_LIB=/opt/ohpc/pub/compiler/gcc/12.2.0/lib64
FOREIGN="/opt/rocm/|$OTHER"
fails=0
mkdir -p "$WORK"

# ns <layout: split|classic> <ROCM_PATH or -> <PATH prefix or -> cmd...
ns() {
    local layout=$1 rp=$2 pp=$3; shift 3
    unshare -rm bash -s "$layout" "$rp" "$pp" "$ROCM" "$OTHER" "$TOOLS" "$TOOLS_LIB" "$@" <<'IN'
set -e
layout=$1 rp=$2 pp=$3 rocm=$4 other=$5 tools=$6 tools_lib=$7; shift 7
case $layout in
    split) mount --bind "$other" /opt/rocm ;;
    classic) mount --bind "$rocm" /opt/rocm ;;
    empty) mount -t tmpfs none /opt/rocm ;;
esac
p=$tools:/usr/bin:/bin; [ "$pp" != - ] && p=$pp:$p
envs=(HOME="$HOME" USER="$USER" TERM=dumb ROCR_VISIBLE_DEVICES=0 PATH="$p" LD_LIBRARY_PATH="$tools_lib")
[ "$rp" != - ] && envs+=(ROCM_PATH="$rp")
exec env -i "${envs[@]}" "$@"
IN
}

# build <name> <layout> <ROCM_PATH or -> <PATH prefix or -> [cmake args...]
build() {
    local n=$1 layout=$2 rp=$3 pp=$4; shift 4
    local d=$WORK/$n
    rm -rf "$d"; mkdir -p "$d"
    nice -n 10 bash -c "$(declare -f ns); $(declare -p ROCM OTHER TOOLS TOOLS_LIB); ns \"\$@\"" _ \
        "$layout" "$rp" "$pp" bash -c '
        cmake -S "$1" -B "$2/build" -DCMAKE_HIP_ARCHITECTURES=gfx90a -DCMAKE_INSTALL_PREFIX="$2/install" "${@:4}" &&
        cmake --build "$2/build" -j"$3" && cmake --install "$2/build"' _ "$SRC" "$d" "$JOBS" "$@" \
        > "$d/log.txt" 2>&1
}

# refs <name> <regex>: every match of <regex> in the build's generated files and installed RUNPATHs
refs() {
    local d=$WORK/$1 re=$2 f
    {
        command grep -ohE "($re)[^ \"';:]*" "$d/build/CMakeCache.txt" "$d/build/compile_commands.json" \
            $(find "$d/build" \( -name link.txt -o -name flags.make \) ) \
            $(find "$d/build/CMakeFiles" -maxdepth 2 -name 'CMake*Compiler.cmake') 2>/dev/null
        for f in $(find "$d/install" -type f \( -name '*.so*' -o -perm -u+x \) 2>/dev/null); do
            readelf -d "$f" 2>/dev/null | command grep -oE 'R(UN)?PATH.*\[.*\]' | command grep -oE "($re)[^:\]]*"
        done
    } | sed -E 's#^(/[^/]+/[^/]+/[^/]+).*#\1#' | sort | uniq -c | tr -s ' ' | tr '\n' ';'
}

verdict() {  # verdict <AC> <0|1> <detail>
    if [ "$2" = 0 ]; then echo "PASS $1: $3"; else echo "FAIL $1: $3"; fails=$((fails + 1)); fi
}

# AC-1..AC-3: split layout, three ways of naming ROCM_PATH
built_ok() {  # built_ok <AC> <name>
    local n=$2 r
    if ! [ -x "$WORK/$n/install/omniprobe/bin/omniprobe" ]; then
        verdict "$1" 1 "build failed: $(command grep -m1 -E 'error:|CMake Error' "$WORK/$n/log.txt")"
        return
    fi
    r=$(refs "$n" "$FOREIGN")
    [ -z "$r" ] && verdict "$1" 0 "built, no foreign reference" || verdict "$1" 1 "foreign references: $r"
}
build ac1 split "$ROCM" "$ROCM/bin"; built_ok AC-1 ac1
build ac2 split - - -DROCM_PATH="$ROCM"; built_ok AC-2 ac2

farm=$WORK/rocm-no-hsakmt
rm -rf "$farm"; mkdir -p "$farm/lib"
for e in "$ROCM"/*; do [ "${e##*/}" = lib ] || ln -s "$e" "$farm/"; done
for e in "$ROCM"/lib/*; do [ "${e##*/}" = libhsakmt.a ] || ln -s "$e" "$farm/lib/"; done
build ac3 split "$farm" "$farm/bin"; built_ok AC-3 ac3

# AC-4: classic layout, no ROCM_PATH: everything from /opt/rocm
build ac4 classic - /opt/rocm/bin
if ! [ -x "$WORK/ac4/install/omniprobe/bin/omniprobe" ]; then
    verdict AC-4 1 "build failed: $(command grep -m1 -E 'error:|CMake Error' "$WORK/ac4/log.txt")"
else
    r=$(refs ac4 "$ROCM|$OTHER|/opt/rocm/core")
    [ -z "$r" ] && verdict AC-4 0 "built, all ROCm references under /opt/rocm" || verdict AC-4 1 "references: $r"
fi

# AC-8: no ROCM_PATH, no -DROCM_PATH, only $ROCM/bin on PATH (a module-loaded or pip ROCm),
# with /opt/rocm another ROCm (split) or empty: the ROCm of the hipcc on PATH is used.
for layout in split empty; do
    build ac8-$layout $layout - "$ROCM/bin"
    if ! [ -x "$WORK/ac8-$layout/install/omniprobe/bin/omniprobe" ]; then
        verdict "AC-8 ($layout)" 1 "build failed: $(command grep -m1 -E 'error:|CMake Error' "$WORK/ac8-$layout/log.txt")"
        continue
    fi
    r=$(refs ac8-$layout "$FOREIGN")
    chosen=$(command grep -m1 -E "ROCM_PATH=.*, from " "$WORK/ac8-$layout/log.txt")
    if [ -z "$r" ] && echo "$chosen" | command grep -q "ROCM_PATH=$ROCM, from the ROCm of $ROCM/bin/hipcc on PATH"; then
        verdict "AC-8 ($layout)" 0 "built, no foreign reference; log: ${chosen#-- }"
    else
        verdict "AC-8 ($layout)" 1 "refs: ${r:-none}; log: ${chosen:-no ROCM_PATH line}"
    fi
done

# AC-5: reconfiguring AC-1's build directory for another ROCm is refused
if [ -d "$WORK/ac1/build" ]; then
    ns split "$ROCM" "$ROCM/bin" cmake -S "$SRC" -B "$WORK/ac1/build" -DROCM_PATH="$OTHER" > "$WORK/ac5.log" 2>&1
    rc=$?
    if [ $rc -ne 0 ] && command grep -q "configured for ROCM_PATH=$ROCM" "$WORK/ac5.log"; then
        verdict AC-5 0 "configure refused (exit $rc)"
    else
        verdict AC-5 1 "configure exit $rc: $(command grep -m1 -E '^ROCM_PATH|CMake Error' "$WORK/ac5.log")"
    fi
    # Put AC-1's cache back as it was for AC-6 (the refused configure changed no cache entry
    # but ROCM_PATH itself).
    ns split "$ROCM" "$ROCM/bin" cmake -S "$SRC" -B "$WORK/ac1/build" -DROCM_PATH="$ROCM" > /dev/null 2>&1
else
    verdict AC-5 1 "no AC-1 build directory"
fi

# AC-6: GPU run of AC-1's install in the split layout; all ROCm libraries from $ROCM
if [ -z "$PYBIN" ]; then
    echo "SKIP AC-6: set PYBIN to a directory with a python3 that has pyfiglet"
elif ! [ -x "$WORK/ac1/install/omniprobe/bin/omniprobe" ]; then
    verdict AC-6 1 "no AC-1 install"
else
    ns split "$ROCM" "$PYBIN:$WORK/ac1/install/omniprobe/bin:$ROCM/bin" bash -c '
        cd "$1" && hipcc -fgpu-rdc -g --offload-arch=gfx90a \
            -fpass-plugin="$2/lib/plugins/libAMDGCNSubmitAddressMessages-rocm.so" \
            "$3/tests/test_kernels/simple_memory_analysis_test.cpp" -o ac6_kernel &&
        LD_DEBUG=libs omniprobe -i -a MemoryAnalysis -- ./ac6_kernel > ac6.out 2> ac6.lddebug' \
        _ "$WORK" "$WORK/ac1/install/omniprobe" "$SRC" > "$WORK/ac6.log" 2>&1
    rc=$?
    loaded=$(command grep -oE 'calling init: [^ ]*(amdhip64|hsa-runtime64|amd_comgr|rocprofiler-sdk)[^ ]*' \
        "$WORK/ac6.lddebug" 2>/dev/null | sed 's/calling init: //' | sort -u)
    nlib=$(echo "$loaded" | command grep -cE 'amdhip64|hsa-runtime64|amd_comgr|rocprofiler-sdk')
    nown=$(echo "$loaded" | command grep -c "^$ROCM/")
    report=$(command grep -ciE 'memory analysis|cache line' "$WORK/ac6.out" 2>/dev/null)
    if [ $rc -eq 0 ] && [ "$nlib" -ge 4 ] && [ "$nlib" = "$nown" ] && [ "${report:-0}" -gt 0 ]; then
        verdict AC-6 0 "exit 0, report present, $nown/$nlib ROCm libraries from $ROCM"
    else
        verdict AC-6 1 "exit $rc, report lines ${report:-0}, loaded: $(echo $loaded)"
    fi
fi

echo "failed: $fails"
exit $fails
