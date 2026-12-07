#!/usr/bin/env python3
"""Build the framework-dependent MIT Bayonetta 3 SPIR-V shader translator harness.

Sparse-clones the pinned upstream Ryujinx.Graphics.Shader tree, builds the MIT
harness against `Ryujinx.Common.dll` and `Spv.Generator.dll`, and stages a
compact framework-dependent (.NET 10+ via rollForward=LatestMajor) bundle into
`tools/bayo3_shader_harness/` with its third-party MIT license notices.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_HARNESS_DIR = (
    REPO_ROOT / "third_party" / "upstream" / "tools" / "bayonetta3_shaders"
)
DEFAULT_OUT_DIR = REPO_ROOT / "tools" / "bayo3_shader_harness"

RYUJINX_REPO = "https://github.com/enginefuture/bayonetta3-mobile.git"
RYUJINX_COMMIT = "e5ce11694d380d70b53c4ec7c4f789b458058d3e"
RYUJINX_SUBPATH = "third_party/blade2-mobile/dm/third_party/ryujinx"

LICENSE_FILES = (
    "LICENSE.Ryujinx",
    "LICENSE.bayonetta3-mobile",
    "LICENSE.SMW",
    "LICENSE.d2r-mobile",
)


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def _clone_ryujinx(dest_repo: Path) -> Path:
    dest_repo.mkdir(parents=True, exist_ok=True)
    _run(["git", "init", "-q"], cwd=dest_repo)
    _run(["git", "remote", "add", "origin", RYUJINX_REPO], cwd=dest_repo)
    _run(["git", "config", "core.sparseCheckout", "true"], cwd=dest_repo)
    sparse_file = dest_repo / ".git" / "info" / "sparse-checkout"
    sparse_file.parent.mkdir(parents=True, exist_ok=True)
    sparse_file.write_text(f"{RYUJINX_SUBPATH}/\n", encoding="utf-8")
    try:
        _run(
            ["git", "fetch", "--depth=1", "--filter=blob:none", "origin", RYUJINX_COMMIT],
            cwd=dest_repo,
        )
    except subprocess.CalledProcessError:
        _run(["git", "fetch", "--depth=1", "origin", RYUJINX_COMMIT], cwd=dest_repo)
    _run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=dest_repo)
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=dest_repo, text=True
    ).strip()
    if head != RYUJINX_COMMIT:
        raise RuntimeError(f"Expected commit {RYUJINX_COMMIT}, got {head}")
    ryu_root = dest_repo / RYUJINX_SUBPATH
    if not (ryu_root / "src" / "Ryujinx.Graphics.Shader").is_dir():
        raise FileNotFoundError(f"Missing Ryujinx.Graphics.Shader in {ryu_root}")
    return ryu_root


def _find_ryu_lib_dir(shader_dir: Path) -> Path:
    release_root = shader_dir / "bin" / "Release"
    preferred = release_root / "net10.0"
    candidates = [preferred] if preferred.is_dir() else []
    if release_root.is_dir():
        candidates.extend(sorted(p for p in release_root.iterdir() if p.is_dir() and p != preferred))
    for cand in candidates:
        if (cand / "Ryujinx.Common.dll").is_file() and (cand / "Spv.Generator.dll").is_file():
            return cand
    raise FileNotFoundError(
        f"Could not find Ryujinx.Common.dll and Spv.Generator.dll under {release_root}"
    )


def _patch_runtimeconfig(cfg_path: Path) -> None:
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    opts = data.setdefault("runtimeOptions", {})
    opts["rollForward"] = "LatestMajor"
    cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _write_wrapper(out_dir: Path) -> None:
    wrapper = out_dir / "ShaderHarness"
    wrapper.write_text(
        "#!/usr/bin/env sh\n"
        "set -eu\n"
        'HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
        'exec "${DOTNET:-dotnet}" "$HERE/Ryujinx.Graphics.Shader.dll" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(
        wrapper.stat().st_mode
        | stat.S_IXUSR
        | stat.S_IXGRP
        | stat.S_IXOTH
    )


def build_harness(
    *,
    out_dir: Path,
    dotnet_bin: str,
    ryu_root: Path | None = None,
) -> Path:
    csproj = UPSTREAM_HARNESS_DIR / "ShaderHarness.csproj"
    if not csproj.is_file():
        raise FileNotFoundError(f"Missing ShaderHarness.csproj at {csproj}")

    out_dir = out_dir.resolve()
    out_dir.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="bayo3_shader_harness_") as td:
        work = Path(td)
        env = dict(
            os.environ,
            DOTNET_CLI_HOME=str(work / "dotnet_home"),
            DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1",
            DOTNET_NOLOGO="1",
        )
        if ryu_root is None:
            ryu_root = _clone_ryujinx(work / "ryu_repo")
        else:
            ryu_root = ryu_root.resolve()

        shader_dir = ryu_root / "src" / "Ryujinx.Graphics.Shader"
        shader_csproj = shader_dir / "Ryujinx.Graphics.Shader.csproj"
        _run(
            [
                dotnet_bin,
                "build",
                str(shader_csproj),
                "-c",
                "Release",
                "-p:RunAnalyzers=false",
                "-p:UseSharedCompilation=false",
            ],
            env=env,
        )
        lib_dir = _find_ryu_lib_dir(shader_dir)

        staged = work / "staged_harness"
        staged.mkdir(parents=True, exist_ok=True)
        _run(
            [
                dotnet_bin,
                "publish",
                str(csproj),
                "-c",
                "Release",
                "--no-self-contained",
                "-p:UseAppHost=false",
                "-o",
                str(staged),
                "-p:InvariantGlobalization=true",
                "-p:UseSharedCompilation=false",
                f"-p:BaseIntermediateOutputPath={work / 'obj'}/",
                f"-p:BaseOutputPath={work / 'bin'}/",
                f"-p:RyuShader={shader_dir}",
                f"-p:RyuLib={lib_dir}",
            ],
            env=env,
        )

        # Ensure HintPath reference assemblies and clean debug-free output exist.
        for req_dll in ("Ryujinx.Common.dll", "Spv.Generator.dll"):
            dst = staged / req_dll
            if not dst.is_file():
                shutil.copy2(lib_dir / req_dll, dst)

        for pdb in staged.glob("*.pdb"):
            pdb.unlink()

        runtimecfg = staged / "Ryujinx.Graphics.Shader.runtimeconfig.json"
        if not runtimecfg.is_file():
            raise FileNotFoundError(f"Missing runtimeconfig.json in {staged}")
        _patch_runtimeconfig(runtimecfg)

        for lic_name in LICENSE_FILES:
            src_lic = UPSTREAM_HARNESS_DIR / lic_name
            if src_lic.is_file():
                shutil.copy2(src_lic, staged / lic_name)

        _write_wrapper(staged)

        tmp_target = out_dir.parent / f".{out_dir.name}.staging"
        if tmp_target.exists():
            shutil.rmtree(tmp_target)
        shutil.copytree(staged, tmp_target)
        if out_dir.exists():
            shutil.rmtree(out_dir)
        tmp_target.rename(out_dir)

    total_bytes = sum(p.stat().st_size for p in out_dir.rglob("*") if p.is_file())
    print(f"[shader-harness] Built {out_dir} ({total_bytes / (1024 * 1024):.2f} MiB)")
    return out_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Destination directory for framework-dependent shader harness",
    )
    parser.add_argument(
        "--ryu-root",
        type=Path,
        default=None,
        help="Optional local Ryujinx checkout root (skips git clone)",
    )
    parser.add_argument(
        "--dotnet",
        default=shutil.which("dotnet") or "dotnet",
        help="dotnet CLI executable",
    )
    args = parser.parse_args()
    dotnet_bin = shutil.which(args.dotnet) or args.dotnet
    if not shutil.which(dotnet_bin) and not Path(dotnet_bin).is_file():
        raise SystemExit("dotnet CLI not found on PATH; install .NET 10 SDK first")
    build_harness(out_dir=args.out_dir, dotnet_bin=dotnet_bin, ryu_root=args.ryu_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
