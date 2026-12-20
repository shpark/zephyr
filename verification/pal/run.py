#!/usr/bin/env python3
# Copyright (c) 2026 Zephyr PAL verification contributors
# SPDX-License-Identifier: Apache-2.0
"""Verify Zephyr C sources with PAL (https://github.com/FStarLang/pal) and F*/Pulse.

The shipped sources are translated with the flags of a real Zephyr build. A
target passes only if:
  * PAL translates every listed function without an error;
  * F* discharges every verification condition of every generated module;
  * every proven function has a non-trivial contract (PAL silently ignores a
    contract that is declared after the function's definition);
  * nothing is admitted or assumed outside the functions target.yaml trusts;
  * with --mutants, every seeded bug is rejected, in the module it names.

Environment: PAL_DIR (PAL checkout, built), fstar.exe on PATH, ZEPHYR_BASE is
derived from this file; `west` must be runnable (workspace + venv).
"""

import argparse
import concurrent.futures as cf
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ZB = HERE.parent.parent
PAL = Path(os.environ.get("PAL_DIR", ZB.parent / "pal")).resolve()
WORK = Path(os.environ.get("PAL_WORK", ZB / "build-pal"))
HOLE = re.compile(
    r"\badmit\b|\bassume\b|assume_|admit_|\bmagic\b|--admit|--lax|_pal_admit|"
    r"drop_|tadmit|unsafe_coerce"
)
PROVEN_HOLE = re.compile(r"external: the contract is assumed|assume \(pure False\)|\badmit\b")
GENERATED = [
    "zephyr/include/generated/zephyr/offsets.h",
    "offsets_h",
    "syscall_list_h_target",
    "driver_validation_h_target",
    "kobj_types_h_target",
    "version_h",
    "heap_constants_h",
]
TRIPLES = {
    "arm-zephyr-eabi": "thumbv7m-none-eabi",
    "x86_64-zephyr": "x86_64-none-elf",
    "riscv64-zephyr": "riscv64-none-elf",
}


def sh(cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def build(t):
    """Configure the Zephyr app and generate its headers; return the build directory."""
    bdir = (
        WORK
        / "cfg"
        / re.sub(r"\W", "_", f"{t['board']}_{t['app']}_" + "_".join(t.get("config", [])))
    )
    if not (bdir / ".pal-ready").exists():
        env = dict(os.environ, ZEPHYR_BASE=str(ZB))
        args = [f"-D{c}" for c in t.get("config", [])]
        r = sh(
            [
                "west",
                "build",
                "--cmake-only",
                "-p",
                "always",
                "-b",
                t["board"],
                "-d",
                str(bdir),
                str(ZB / t["app"]),
                "--",
                *args,
            ],
            env=env,
            cwd=ZB,
        )
        if r.returncode == 0:
            known = sh(["ninja", "-C", str(bdir), "-t", "targets", "all"], env=env).stdout
            gen = [g for g in GENERATED if re.search(rf"^{re.escape(g)}:", known, re.M)]
            r = sh(["ninja", "-C", str(bdir), *gen], env=env)
        if r.returncode:
            sys.exit(f"zephyr build failed:\n{r.stdout[-3000:]}")
        (bdir / ".pal-ready").touch()
    return bdir


def flags(bdir, ref):
    """Preprocessor-relevant flags of the translation unit `ref`."""
    db = json.loads((bdir / "compile_commands.json").read_text())
    ent = next((e for e in db if Path(e["file"]).resolve() == (ZB / ref).resolve()), None)
    if ent is None:
        sys.exit(f"{ref} is not part of the build")
    cc, *argv = shlex.split(ent["command"])
    triple = next((t for k, t in TRIPLES.items() if Path(cc).name.startswith(k)), None)
    if triple is None:
        sys.exit(f"no clang target known for {cc}")
    if any(a.startswith("-march=rv32") for a in argv):
        triple = "riscv32-none-elf"
    out, i = [f"--target={triple}", "-nostdlibinc"], 0
    while i < len(argv):
        a = argv[i]
        if a in ("-I", "-isystem", "-include", "-imacros", "-D"):
            out += [a, argv[i + 1]]
            i += 1
        elif re.match(
            r"-(I|D|isystem|std=|m32|m64|mcpu=|mthumb|mabi=|march=|U|fno-builtin|"
            r"ffreestanding)",
            a,
        ):
            out.append(a)
        i += 1
    # The C library headers the build uses; clang supplies its own stdint.h & co.
    spec = [a for a in argv if a.startswith(("-specs=", "--specs=", "--sysroot", "-mcpu=", "-m"))]
    v = sh([cc, *spec, "-E", "-v", "-x", "c", "/dev/null"]).stdout
    dirs = [
        os.path.realpath(d)
        for d in v.split("search starts here:")[-1].split("End of search")[0].split()
    ]
    res = sh(["clang-23", "-print-resource-dir"]).stdout.strip()
    out += ["-isystem", f"{res}/include"]
    out += [x for d in dirs if "/lib/gcc/" not in d for x in ("-isystem", d)]
    return out


def verify(name, t, bdir, tag="main", mutant=None, jobs=4):
    """Translate and verify once. Return (ok, problems, report)."""
    work = WORK / name / tag
    shutil.rmtree(work, ignore_errors=True)
    out, ov = work / "out", work / "overlay"
    out.mkdir(parents=True)
    tdir = HERE / name
    if mutant:
        src = ZB / mutant["file"]
        text = src.read_text()
        if text.count(mutant["old"]) != 1:
            return None, [f"mutant `old` matches {text.count(mutant['old'])} times"], {}
        dst = ov / mutant["file"]
        dst.parent.mkdir(parents=True)
        dst.write_text(text.replace(mutant["old"], mutant["new"]))

    def pick(p):
        return ov / p if (ov / p).exists() else ZB / p

    rel = f"verification/pal/{name}"
    # Overlay directories come first so that a mutated header wins.
    incs = [ov / "include", ov / rel, tdir, HERE, PAL / "examples", ZB / "include"]
    cfl = [f"-I{i}" for i in incs if i.exists()] + flags(bdir, t["flags_from"])
    cfl += [f"-D{d}" for d in t.get("defines", [])]
    (work / "compile_flags.txt").write_text("\n".join(cfl) + "\n")
    cmd = [str(PAL / "target/release/pal"), "-p", str(work / "compile_flags.txt"), "-o", str(out)]
    for h in t.get("preinclude", []):
        cmd += ["--include", str(pick(f"{rel}/{h}"))]
    for f in t["functions"]:
        cmd += ["--only-function", f]
    cmd += [str(pick(s)) for s in t["sources"]]
    r = sh(cmd)
    (work / "pal.log").write_text(r.stdout)
    bad = []
    errs = re.findall(r"^error.*", r.stdout, re.M)
    if errs or r.returncode:
        bad.append("translation errors:\n  " + "\n  ".join(errs[:15] or [f"rc={r.returncode}"]))

    helpers = pick(f"{rel}/helpers") if (ov / rel / "helpers").exists() else tdir / "helpers"
    if (ov / rel / "helpers").exists():  # complete a partial overlay
        for f in (tdir / "helpers").iterdir():
            if not (helpers / f.name).exists():
                shutil.copy(f, helpers / f.name)
    env = dict(os.environ, PATH=f"{Path.home()}/.local/bin:{os.environ['PATH']}")
    r = sh(
        [
            "make",
            "-k",
            f"-j{jobs}",
            "-f",
            str(PAL / "test/verify.mk"),
            "OUT_DIR=out",
            "CACHE_DIR=_cache",
            f"HELPERS={helpers}",
            f"Z3_TIMEOUT_MS={t.get('z3_timeout_ms', 120000)}",
            f"FSTAR_EXE={PAL}/opt/run-fstar.sh --include {PAL}/pulse/_cache "
            + t.get("fstar_opts", ""),
        ],
        cwd=work,
        env=env,
    )
    (work / "fstar.log").write_text(r.stdout)
    if r.returncode:
        at = re.findall(r"^\* Error \d+ at [^\n]*", r.stdout, re.M)
        bad.append("F* errors:\n  " + "\n  ".join(dict.fromkeys(at)) if at else "F* run failed")

    rep = {"functions": {}, "trusted_used": []}
    for f in t["functions"]:
        mods = [m for m in (out / f"Func_{f}.fst", out / f"FuncImpl_{f}.fst") if m.exists()]
        if not mods:
            bad.append(f"{f}: no module generated")
            continue
        body = mods[0].read_text()
        if PROVEN_HOLE.search(body):
            bad.append(f"{f}: body is assumed, not proven")
        if not (work / "_cache" / f"{mods[0].name}.checked").exists():
            bad.append(f"{f}: {mods[0].name} not verified")
        iface = out / f"Func_{f}.fsti"
        decl = iface.read_text() if iface.exists() else body
        m = re.search(r"^fn (?:rec )?func_\w+.*?(?=^\{|\Z)", decl, re.M | re.S)
        spec = m.group(0) if m else ""
        # Beyond the ownership PAL always generates, something must be claimed.
        trivial = not re.search(r"\bpure\b|rewrites_to", spec) and f not in t.get("safety_only", {})
        if trivial:
            bad.append(f"{f}: contract is empty (dropped? declared after the definition?)")
        rep["functions"][f] = {
            "divergent": bool(re.search(r"^divergent", decl, re.M)),
            "spec": spec,
        }
    trusted = t.get("trusted", {})
    proven_text = "".join(
        p.read_text() for p in out.glob("*.fst") if not PROVEN_HOLE.search(p.read_text())
    )
    for p in out.glob("FuncImpl_*.fst"):
        f = p.stem[len("FuncImpl_") :]
        if PROVEN_HOLE.search(p.read_text()) and re.search(
            rf"\bfunc_{re.escape(f)}\b", proven_text
        ):
            rep["trusted_used"].append(f)
            if f not in trusted:
                bad.append(f"{f}: used with an assumed contract but not listed under `trusted`")
    scan = [
        *tdir.rglob("*.fst"),
        *tdir.rglob("*.fsti"),
        *tdir.rglob("*.h"),
        *[ZB / s for s in t["sources"]],
    ]
    for p in scan:
        code = re.sub(r"\(\*.*?\*\)|/\*.*?\*/|//[^\n]*", "", p.read_text(), flags=re.S)
        for m in HOLE.finditer(code):
            bad.append(f"{p.relative_to(ZB)}: forbidden `{m.group(0)}`")
    return not bad, bad, rep


def run_target(name, a):
    rc = 0
    t = yaml.safe_load((HERE / name / "target.yaml").read_text())
    boards = a.board or ([t["board"]] if isinstance(t["board"], str) else t["board"])
    with cf.ThreadPoolExecutor(len(boards)) as ex:
        res = list(
            ex.map(lambda b: verify(name, t, build(dict(t, board=b)), b, jobs=a.jobs), boards)
        )
    ok = all(r[0] for r in res)
    rc |= not ok
    for b, (bok, bad, r) in zip(boards, res, strict=True):
        print(
            f"[{'PASS' if bok else 'FAIL'}] {name} on {b}: {len(t['functions'])} functions; "
            f"trusted contracts used: {', '.join(sorted(r['trusted_used'])) or 'none'}"
        )
        for x in bad:
            print("   -", x)
    rep, bdir = res[0][2], build(dict(t, board=boards[0]))
    if a.show_specs:
        for f, i in rep["functions"].items():
            print(f"\n--- {f} ({'partial' if i['divergent'] else 'total'})\n{i['spec']}")
    if a.mutants and ok:
        ms = t.get("mutants", [])
        if not ms:
            print("   - no mutants: the specification is untested")
            rc = 1
        with cf.ThreadPoolExecutor(max(1, a.jobs // 2)) as ex:
            res = list(
                ex.map(lambda im: verify(name, t, bdir, f"mut{im[0]}", im[1], 2), enumerate(ms))
            )
        for m, (mok, mbad, _) in zip(ms, res, strict=True):
            text = "\n".join(mbad)
            # Killed only by a proof failure in the named function's module.
            killed = (
                mok is False
                and re.search(rf"Error \d+ at \S*Func(?:Impl)?_{re.escape(m['kills'])}\.fst", text)
                and "translation errors" not in text
            )
            print(f"   mutant {m['name']}: {'killed' if killed else 'SURVIVED/INVALID'}")
            if not killed:
                rc = 1
                print("      " + (text[:800] or "everything still verifies"))
    return rc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("targets", nargs="+")
    ap.add_argument(
        "--mutants", action="store_true", help="also check that seeded bugs are rejected"
    )
    ap.add_argument("--show-specs", action="store_true", help="print the generated contracts")
    ap.add_argument("--board", action="append", help="override the boards of target.yaml")
    ap.add_argument("-j", "--jobs", type=int, default=4)
    a = ap.parse_args()
    sys.exit(max(run_target(name, a) for name in a.targets))


if __name__ == "__main__":
    main()
