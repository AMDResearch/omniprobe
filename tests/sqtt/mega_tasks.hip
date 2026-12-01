// Mega-kernel test for counter_fit.py: many sites, many waves per SPM window.
//
// A persistent-style kernel: every block runs `steps` steps, and each step
// runs one of kTasks code paths, chosen on the host (the schedule is uploaded
// so the host knows exactly how often each task runs). Each task is its own
// source line with kLoads (8) loads in one basic block:
//   LDS tasks:     lane i reads dword i * stride -> conflict degree set by stride.
//   Memory tasks:  each wave instruction touches K fresh 128-byte lines
//                  (lanes share lines in groups of wave/K) -> about K L2 misses.
//   Hit task:      coalesced reads of a 64 KiB buffer that stays in L2.
// At any moment thousands of waves run different tasks, so every SPM window
// holds a mix of all of them. Each task's share drifts over the run with its
// own slow profile, which is what lets the fit tell the tasks apart.
//
// Ground truth: run with a mask that enables one task (the others are skipped)
// and divide the counter total (minus the mask=0 baseline) by the task's
// executions, which the program prints.
//
// Usage: mega_tasks [blocks steps mask seed dispatches]   (mask: hex, default all)
#include <hip/hip_runtime.h>

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

#define CHECK(x)                                                              \
  do {                                                                        \
    hipError_t e = (x);                                                       \
    if (e != hipSuccess) {                                                    \
      std::printf("%s failed: %s\n", #x, hipGetErrorString(e));               \
      return 1;                                                               \
    }                                                                         \
  } while (0)

constexpr int kThreads = 256;
constexpr int kTasks = 12;
// Loads per task body. The body is one basic block (fully unrolled), so with
// per-block markers one marker covers all of them, which keeps the marker rate
// within what the thread trace can stream.
constexpr int kLoads = 8;
constexpr int kLdsWords = 4096;                      // 16 KiB
constexpr int kLdsRow = 256;                         // dwords between a body's loads
constexpr int kSmallWords = 16384;                   // 64 KiB
constexpr size_t kBigWords = size_t(1) << 28;        // 1 GiB
constexpr size_t kRegionLines = (kBigWords / 32) / 4;  // 4 regions of 256 MiB

// The asm comment differs per task, so the compiler cannot merge the cases
// into one loop with a table of strides.
#define LDS_TASK(T, STRIDE)                                                   \
  case T: {                                                                   \
    asm volatile("; lds task " #T);                                           \
    _Pragma("unroll") for (int r = 0; r < kLoads; ++r)                        \
      acc += lds[(lane * STRIDE + r * kLdsRow) & (kLdsWords - 1)];            \
    break;                                                                    \
  }

#define MEM_TASK(T, K, REGION)                                                \
  case T: {                                                                   \
    asm volatile("; mem task " #T);                                           \
    const unsigned per = warpSize / K;                                        \
    _Pragma("unroll") for (int r = 0; r < kLoads; ++r) {                      \
      const size_t u = ((size_t(step) * gridDim.x + blockIdx.x) * kLoads + r) *\
                           waves + wave;                                      \
      const size_t line = (u * K + lane / per) % kRegionLines +               \
                          size_t(REGION) * kRegionLines;                      \
      acc += big[line * 32 + lane % per];                                     \
    }                                                                         \
    break;                                                                    \
  }

extern "C" __global__ void mega_tasks(float *out, const float *small, const float *big,
                                      const int *__restrict__ schedule, int steps, unsigned mask) {
  __shared__ float lds[kLdsWords];
  const int t = threadIdx.x;
  for (int i = t; i < kLdsWords; i += kThreads) lds[i] = static_cast<float>(i & 255);
  __syncthreads();

  const unsigned lane = t % warpSize;
  const unsigned wave = t / warpSize;
  const unsigned waves = kThreads / warpSize;
  float acc = 0.f;
  for (int step = 0; step < steps; ++step) {
    const unsigned task = schedule[size_t(blockIdx.x) * steps + step];
    if (!((mask >> task) & 1)) continue;
    switch (task) {
      LDS_TASK(0, 1)
      LDS_TASK(1, 2)
      LDS_TASK(2, 4)
      LDS_TASK(3, 8)
      LDS_TASK(4, 16)
      LDS_TASK(5, 32)
      LDS_TASK(6, 3)
      MEM_TASK(7, 2, 0)
      MEM_TASK(8, 8, 1)
      MEM_TASK(9, 32, 2)
      MEM_TASK(10, 64, 3)
      case 11: {
        asm volatile("; hit task 11");
        _Pragma("unroll") for (int r = 0; r < kLoads; ++r)
          acc += small[(t + (step * kLoads + r) * kThreads) % kSmallWords];
        break;
      }
    }
  }
  out[blockIdx.x * kThreads + t] = acc;
}

int main(int argc, char **argv) {
  const int blocks = argc > 1 ? std::atoi(argv[1]) : 16384;
  const int steps = argc > 2 ? std::atoi(argv[2]) : 32;
  const unsigned mask = argc > 3 ? std::strtoul(argv[3], nullptr, 16) : (1u << kTasks) - 1;
  const unsigned seed = argc > 4 ? std::strtoul(argv[4], nullptr, 10) : 1;
  // Dispatches, each with its own schedule (more SPM windows for the fit).
  const int dispatches = argc > 5 ? std::atoi(argv[5]) : 1;

  std::vector<float> h_small(kSmallWords);
  for (int i = 0; i < kSmallWords; ++i) h_small[i] = static_cast<float>(i % 7);
  float *out = nullptr, *small = nullptr, *big = nullptr;
  int *d_schedule = nullptr;
  std::vector<int> schedule(size_t(blocks) * steps);
  CHECK(hipMalloc(&out, sizeof(float) * blocks * kThreads));
  CHECK(hipMalloc(&small, sizeof(float) * kSmallWords));
  CHECK(hipMalloc(&big, sizeof(float) * kBigWords));
  CHECK(hipMalloc(&d_schedule, sizeof(int) * schedule.size()));
  CHECK(hipMemcpy(small, h_small.data(), sizeof(float) * kSmallWords, hipMemcpyHostToDevice));
  CHECK(hipMemsetD32(reinterpret_cast<hipDeviceptr_t>(big), 0x3f800000, kBigWords));

  std::vector<double> executions(kTasks, 0.0);
  const int waves = kThreads / 64;  // wave64 (gfx9); executions are per wave
  double sum = 0;
  for (int d = 0; d < dispatches; ++d) {
    // Schedule: block b picks task t with weight 1 + 0.9 sin(2 pi (f_t x + p_t)),
    // x = b / blocks, so each task's share drifts on its own profile.
    uint64_t state = 0x9E3779B97F4A7C15ull * (seed + d + 1);
    auto next = [&state]() {
      state ^= state << 13;
      state ^= state >> 7;
      state ^= state << 17;
      return state;
    };
    for (int b = 0; b < blocks; ++b) {
      const double x = double(b) / blocks;
      double w[kTasks], total = 0;
      for (int k = 0; k < kTasks; ++k) {
        w[k] = 1.0 + 0.9 * std::sin(2 * M_PI * ((0.5 + 0.37 * k) * x + 0.618 * k + 0.29 * d));
        total += w[k];
      }
      for (int s = 0; s < steps; ++s) {
        double u = (next() >> 11) * (1.0 / 9007199254740992.0) * total;
        int k = 0;
        while (k < kTasks - 1 && u >= w[k]) u -= w[k++];
        schedule[size_t(b) * steps + s] = k;
        if ((mask >> k) & 1) executions[k] += waves;  // one body per wave
      }
    }
    CHECK(hipMemcpy(d_schedule, schedule.data(), sizeof(int) * schedule.size(),
                    hipMemcpyHostToDevice));
    hipLaunchKernelGGL(mega_tasks, dim3(blocks), dim3(kThreads), 0, 0, out, small, big,
                       d_schedule, steps, mask);
    CHECK(hipGetLastError());
    CHECK(hipDeviceSynchronize());
    std::vector<float> h(size_t(blocks) * kThreads);
    CHECK(hipMemcpy(h.data(), out, sizeof(float) * h.size(), hipMemcpyDeviceToHost));
    for (float v : h) sum += v;
  }
  std::printf("executions per task (wave task bodies, kLoads loads each):");
  for (int k = 0; k < kTasks; ++k) std::printf(" %d:%.0f", k, executions[k]);
  std::printf("\nblocks=%d steps=%d mask=%x seed=%u dispatches=%d sum=%.1f\n", blocks, steps,
              mask, seed, dispatches, sum);
  CHECK(hipFree(d_schedule));
  CHECK(hipFree(big));
  CHECK(hipFree(small));
  CHECK(hipFree(out));
  return 0;
}
