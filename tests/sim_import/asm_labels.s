// Assembly kernel with local labels, as Tensile writes them (see regen-fixtures.sh).
.amdgcn_target "amdgcn-amd-amdhsa--gfx90a"
.text
.globl asm_kernel
.p2align 8
.type asm_kernel,@function
asm_kernel:
asm_kernel_local_alias:
  s_mov_b32 s0, 4
label_loop:
  s_sub_u32 s0, s0, 1
  s_cmp_eq_u32 s0, 0
  s_cbranch_scc0 label_loop
label_done:
  s_nop 0
  s_endpgm
.Lfunc_end0:
.size asm_kernel, .Lfunc_end0-asm_kernel

.rodata
.p2align 6
.amdhsa_kernel asm_kernel
  .amdhsa_next_free_vgpr 1
  .amdhsa_next_free_sgpr 8
  .amdhsa_accum_offset 4
.end_amdhsa_kernel

.amdgpu_metadata
---
amdhsa.version: [ 1, 2 ]
amdhsa.kernels:
  - .name: asm_kernel
    .symbol: asm_kernel.kd
    .kernarg_segment_size: 0
    .group_segment_fixed_size: 0
    .private_segment_fixed_size: 0
    .kernarg_segment_align: 8
    .wavefront_size: 64
    .sgpr_count: 8
    .vgpr_count: 1
    .max_flat_workgroup_size: 64
...
.end_amdgpu_metadata
