# Formal verification of Zephyr data structures with PAL

[PAL](https://github.com/FStarLang/pal) translates annotated C to Pulse, the
separation logic of F*, which then checks the proofs. What is translated here
is the code Zephyr ships, with the compiler flags and generated headers of a
real build for a real board. It is not a model or a copy.

    export PAL_DIR=/path/to/pal        # built with `cargo build --release && make -C pulse`
    ./verification/pal/run.py ring_buffer --mutants --show-specs

Toolchain: PAL 5f83b3e7, F* nightly 2026-12-17, clang 23, Zephyr SDK 1.0.1.

## What a PASS means

- Every listed function is translated without error and all its verification
  conditions are discharged: no invalid or out-of-bounds access, no signed
  overflow or other undefined behaviour PAL models, and the stated contract.
- Every contract claims something. PAL silently ignores a contract placed after
  the function's definition, which would otherwise "verify" an empty claim.
- Nothing is assumed beyond the functions listed under `trusted`.
- With `--mutants`, each seeded bug is rejected by the proof of the function it
  affects. A specification that accepts a bug is too weak.

## What it does not mean

- **Sequential.** A function is verified as if nothing else touched the object
  while it runs. Code under a spinlock is verified assuming the lock works.
  Lock-free code is *not* shown correct under concurrent access.
- **Partial correctness** unless a function is shown as `total`: termination is
  not proven for functions marked `divergent`.
- The trusted base is F*, Z3, PAL's translation and memory model, clang's parser
  and the contracts under `trusted`. The compiler that builds the image is not
  covered.
- One Kconfig configuration per board is checked.

## Layout

| File | Purpose |
|---|---|
| `<target>/target.yaml` | boards, sources, proven functions, trusted functions with reasons, mutants |
| `<target>/*_contracts.h` | contracts; they must precede the definitions |
| `<target>/helpers/*.fst` | hand-written F* lemmas and predicates |
| `include/zephyr/verification/pal_annot.h` | in-source annotations; empty in normal builds |

Contracts for a `.c` file are pre-included (`preinclude:`). For inline functions
in a public header, the header includes the contracts itself under
`#ifdef C2PULSE`, after the type and before the functions.
