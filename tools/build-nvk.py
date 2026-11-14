#!/usr/bin/env python3
"""Build the matched x64 native-NVK pair and record its source/tool identities."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

REPO = Path(__file__).resolve().parents[1]
BASE = "4522cc1a8b1347f1ab1b0f7b14a23ed9444d95d1"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=Path, required=True, help="llvm-mingw root")
    parser.add_argument("--glslang", type=Path, required=True)
    parser.add_argument("--meson", type=Path, required=True)
    parser.add_argument("--ninja", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--resume", action="store_true", help="incrementally rebuild this tool's existing output")
    args = parser.parse_args()
    if git("status", "--porcelain"):
        raise SystemExit("Commit the source changes before building")
    revision = git("rev-parse", "HEAD")
    subprocess.run(["git", "merge-base", "--is-ancestor", BASE, "HEAD"], cwd=REPO, check=True)
    submodules = {}
    for line in git("submodule", "status", "--recursive").splitlines():
        # strip() removed the leading space on the first line only.
        if line[0] in "-+U":
            raise SystemExit("Initialize the pinned recursive submodules")
        commit, name, *_ = line.split()
        if subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO/name, text=True).strip():
            raise SystemExit("Dirty submodule: " + name)
        submodules[name] = commit
    if not submodules:
        raise SystemExit("Missing submodule identities")
    output = args.output.absolute()
    if output.is_symlink() or (output.exists() and not args.resume):
        raise SystemExit("Choose a new output directory or explicitly --resume")
    if args.resume and not (output/"BUILD-INPUTS.json").is_file():
        raise SystemExit("Resume requires an existing recorded build")
    output.mkdir(parents=True, exist_ok=args.resume)
    binary = args.toolchain.resolve(strict=True)/"bin"
    selected = {"c": binary/"x86_64-w64-mingw32-clang",
                "cpp": binary/"x86_64-w64-mingw32-clang++",
                "ar": binary/"llvm-ar", "strip": binary/"llvm-strip",
                "windres": binary/"x86_64-w64-mingw32-windres",
                "widl": binary/"x86_64-w64-mingw32-widl",
                "glslang": args.glslang.resolve(strict=True),
                "meson": args.meson.absolute(), "ninja": args.ninja.absolute()}
    for path in selected.values():
        if not path.is_file():
            raise SystemExit("Missing build tool: " + str(path))
    cross = output/"win64.ini"
    cross.write_text("[binaries]\n" + "".join(
        key + " = '" + str(path) + "'\n" for key, path in selected.items()
        if key not in ["glslang", "meson", "ninja"]) +
        "\n[properties]\nneeds_exe_wrapper = true\n\n[host_machine]\n"
        "system = 'windows'\ncpu_family = 'x86_64'\ncpu = 'x86_64'\nendian = 'little'\n")
    env = dict(os.environ, PATH=os.pathsep.join([
        str(args.meson.absolute().parent), str(args.ninja.absolute().parent),
        str(args.glslang.absolute().parent), str(binary), os.environ["PATH"]]))
    commands = [
        [str(selected["meson"]), "setup", str(output/"build"), str(REPO),
         "--cross-file", str(cross), "--buildtype=release", "-Ddebug=false", "-Dstrip=true",
         "-Denable_tests=false", "-Denable_extras=false", "-Denable_trace=false"],
        [str(selected["ninja"]), "-C", str(output/"build"), "-j", str(args.jobs)],
    ]
    (output/"LOCAL-COMMANDS.json").write_text(json.dumps(commands, indent=2)+"\n")
    for command in commands:
        subprocess.run(command, cwd=REPO, env=env, check=True)
    if git("rev-parse", "HEAD") != revision or git("status", "--porcelain"):
        raise SystemExit("Source changed during the build; commit and rebuild")
    (output/"x64").mkdir(exist_ok=args.resume)
    for name in ["d3d12.dll", "d3d12core.dll"]:
        candidates = list((output/"build").rglob(name))
        if len(candidates) != 1:
            raise SystemExit("Expected one compiled " + name)
        shutil.copyfile(candidates[0], output/"x64"/name)
    patch = subprocess.check_output(["git", "diff", "--binary", BASE, "HEAD", "--", "libs", "include", "khronos", "subprojects", "meson.build", "meson_options.txt"], cwd=REPO)
    record = {"schema_version": 1, "upstream_version": "3.1", "upstream_revision": BASE,
              "source_revision": revision, "runtime_modified": True,
              "runtime_patch_sha256": hashlib.sha256(patch).hexdigest(),
              "submodules": submodules, "target": "x86_64-w64-mingw32",
              "build_options": ["release", "debug=false", "strip=true", "enable_trace=false"],
              "tools": {}, "files": {"x64/"+name:digest(output/"x64"/name)
                                        for name in ["d3d12.dll", "d3d12core.dll"]}}
    for name in ["c", "cpp", "widl", "glslang", "meson", "ninja"]:
        result = subprocess.run([str(selected[name]), "--version"], env=env,
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        record["tools"][name] = {"version": result.stdout.splitlines()[0],
                                  "sha256": digest(selected[name].resolve())}
    (output/"BUILD-INPUTS.json").write_text(json.dumps(record, indent=2)+"\n")
    print(json.dumps({"result": "PASS", "source_revision": record["source_revision"],
                      "files": record["files"]}, indent=2))


if __name__ == "__main__":
    main()
