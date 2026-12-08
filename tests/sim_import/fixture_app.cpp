// Source of the sim_import test fixtures (see regen-fixtures.sh): two small
// kernels with a known L2 behaviour, run once under rocjitsu's l2-miss plugin.
#include <hip/hip_runtime.h>
#include <cstdio>

__global__ void strided_copy(const float* in, float* out, int n, int stride)
{
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n)
        out[i] = in[(i * stride) % n];   // scattered reads
}

__global__ void scale(float* data, int n, float f)
{
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n)
        data[i] *= f;                    // coalesced read-modify-write
}

int main()
{
    const int n = 1 << 16;
    float *in = nullptr, *out = nullptr;
    if (hipMalloc(&in, n * sizeof(float)) != hipSuccess || hipMalloc(&out, n * sizeof(float)) != hipSuccess)
        return 1;
    if (hipMemset(in, 0, n * sizeof(float)) != hipSuccess) return 1;
    strided_copy<<<n / 256, 256>>>(in, out, n, 33);
    scale<<<n / 256, 256>>>(out, n, 2.0f);
    if (hipDeviceSynchronize() != hipSuccess) return 1;
    printf("fixture_app done\n");
    return (hipFree(in) == hipSuccess && hipFree(out) == hipSuccess) ? 0 : 1;
}
