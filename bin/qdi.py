#!/usr/bin/env python3
"""qdinstall -- quick and dirty installer (python edition).

A tiny, type-dispatched installer for small utilities.  Recipes are TOML
files (default extension .qd) that declare what to fetch and where files
should end up.  Two recipe types ship with it:

  DownloadAndUnpack  (default)  fetch an archive, verify it, unpack it,
                                copy selected files into place.
  BuildFromSource               fetch a tarball or git repo, optionally
                                configure/make/install, copy files into
                                place.

State lives in <root>/qdi-data, where root is the --root value ($HOME by
 default), so a single flag controls both placement and state:

  manifest.json   record of installed packages and the files they placed
  cache/          downloaded archives, keyed by URL, reused across installs

Usage:
  qdi.py install <recipe.qd | directory> [--root DIR] [--bin DIR]
  qdi.py list [--root DIR]
  qdi.py check <recipe.qd> [--root DIR]
  qdi.py remove <name> [--root DIR]
  qdi.py bump <recipe.qd> <new-version> [--root DIR]

bump rewrites a recipe's version, verifies the new source resolves
(downloads the archive into the cache, or checks the git tag exists),
and updates the sha256 line.  The recipe file is only touched after
everything succeeds; on any error it is left untouched.

When the install argument is a directory, every *.qd recipe in it is
installed in turn; the run continues past failures and exits non-zero
if any recipe failed.

Templates in recipes: {version}, {os}, {arch}, {home}, {root},
{staging}, {destination}, {workdir}, {bin}.  {os} is darwin/linux;
{arch} is arm64/x86_64.

--root DIR sets the install root (an alternate $HOME for placement):
[install] destination and the default bin directory resolve under it.
The recipe's [install] destination is a suffix under that root (like
the old DESTINATION_SUFFIX), so each package keeps its own directory,
e.g. <root>/apps/rar.  --bin DIR overrides the binary directory
(default <root>/bin).  Relative --root/--bin paths resolve against the
CWD.

[install] placement keys, all lists of 'src -> dst' specs, applied in
the order copy, move, symlink:

  copy     copy src (glob) to dst
  move     like copy but moves instead of copying
  symlink  create a symlink at dst pointing at src (path or glob) to an
           already-installed file, typically under {destination}.
           Targets must exist when the spec runs (hence symlink specs
           run last).  Prefer symlinks for programs that locate
           resources relative to the executable (e.g. nvim), and for
           binaries installed into a {destination} tree by a build.

One rule for relative paths: they resolve against the install root
(--root / $HOME), in src and dst, for all three verbs.  Absolute paths
are honored as-is.  The temp working dir where the source is unpacked
is reachable only through {staging}, e.g.

  copy = ["{staging}/fq -> {bin}/fq"]

{staging} in a dst or in a symlink src is a parse error: anything under
staging is deleted when the install finishes.

A dst ending in '/' means 'place into that directory'; otherwise a file
src is placed at the exact dst path (rename allowed) and a directory src
is placed *at* dst, replacing any leftover.

Requires Python 3.9+.  Uses stdlib tomllib when available, otherwise the
vendored tomli in bin/_vendor/.
"""

from __future__ import annotations

import argparse
import copy
import glob as globmod
import hashlib
import json
import os
import re
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

try:
    import tomllib as toml
except ModuleNotFoundError:  # Python < 3.11
    sys.path.insert(0, str(Path(__file__).resolve().parent / "_vendor"))
    import tomli as toml  # type: ignore

STATE_DIRNAME = "qdi-data"
ROOT_HELP = ("install root: packages are placed under it and qdi's state "
             "(%s/) lives under it (default $HOME)" % STATE_DIRNAME)


def resolve_root(root_arg: str | None) -> Path:
    """Resolve a --root value: absolute as-is, relative to the CWD,
    defaulting to $HOME."""
    if root_arg:
        p = Path(root_arg).expanduser()
        return p if p.is_absolute() else Path.cwd() / p
    return Path.home()


def qd_data_dir(root: Path) -> Path:
    return root / STATE_DIRNAME


def manifest_path(root: Path) -> Path:
    return qd_data_dir(root) / "manifest.json"


def cache_dir(root: Path) -> Path:
    return qd_data_dir(root) / "cache"

KNOWN_SECTIONS = {"type", "package", "source", "build", "install"}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def eprint(msg: str) -> None:
    print(msg, file=sys.stderr)


def step(msg: str) -> None:
    print("qdinstall: %s" % msg, flush=True)


class RecipeError(Exception):
    """A recipe is malformed or references something that does not exist."""


def detect_os() -> str:
    return platform.system().lower()  # darwin, linux


def detect_arch() -> str:
    return platform.machine()  # arm64, x86_64


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(root: Path) -> dict:
    path = manifest_path(root)
    if path.exists():
        with open(path) as f:
            return json.load(f)
    return {}


def save_manifest(root: Path, manifest: dict) -> None:
    path = manifest_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# recipe parsing / validation
# --------------------------------------------------------------------------

def load_recipe(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            data = toml.load(f)
    except OSError as e:
        raise RecipeError("cannot read recipe %s: %s" % (path, e))
    except toml.TOMLError as e:
        raise RecipeError("malformed TOML in %s: %s" % (path, e))

    unknown = set(data) - KNOWN_SECTIONS
    if unknown:
        raise RecipeError(
            "%s: unknown section(s): %s (known: %s)"
            % (path.name, ", ".join(sorted(unknown)), ", ".join(sorted(KNOWN_SECTIONS)))
        )

    pkg = data.get("package", {})
    for key in ("name", "version"):
        if not isinstance(pkg.get(key), str) or not pkg[key]:
            raise RecipeError("%s: [package] %s is required" % (path.name, key))

    rtype = data.get("type", {}).get("name", "DownloadAndUnpack")
    if rtype not in TYPES:
        raise RecipeError(
            "%s: unknown type %r (known: %s)"
            % (path.name, rtype, ", ".join(sorted(TYPES)))
        )
    data["type"] = {"name": rtype}

    src = data.get("source", {})
    if rtype == "DownloadAndUnpack":
        if not src.get("url"):
            raise RecipeError("%s: [source] url is required for type %s" % (path.name, rtype))
    elif rtype == "BuildFromSource":
        if not src.get("url") and not src.get("git"):
            raise RecipeError(
                "%s: [source] url or git is required for type %s" % (path.name, rtype)
            )

    # [install] placement keys: copy / move / symlink, each a list of
    # "src -> dst" specs
    install = data.get("install", {})
    if "files" in install:
        raise RecipeError(
            "%s: [install] files has been replaced by copy, move and symlink"
            % path.name)
    unknown = set(install) - {"destination", "copy", "move", "symlink"}
    if unknown:
        raise RecipeError("%s: unknown [install] key(s): %s"
                          % (path.name, ", ".join(sorted(unknown))))
    for key in ("copy", "move", "symlink"):
        specs = install.get(key, [])
        if not isinstance(specs, list) or any(not isinstance(s, str) for s in specs):
            raise RecipeError("%s: [install] %s must be a list of strings"
                              % (path.name, key))
        for spec in specs:
            if spec.count("->") != 1:
                raise RecipeError(
                    "%s: bad %s spec %r (expected 'src -> dst')"
                    % (path.name, key, spec))
            src_part, dst_part = [s.strip() for s in spec.split("->")]
            if "{staging}" in dst_part:
                raise RecipeError(
                    "%s: [install] %s: {staging} cannot be used in a dst -- "
                    "the staging dir is deleted when the install finishes"
                    % (path.name, key))
            if key == "symlink" and "{staging}" in src_part:
                raise RecipeError(
                    "%s: [install] symlink: {staging} cannot be a symlink "
                    "target -- the link would dangle as soon as the install "
                    "finishes" % path.name)

    data["_path"] = str(path.resolve())
    return data


def make_context(recipe: dict, root_override: str | None = None,
                 bin_override: str | None = None) -> dict:
    pkg = recipe["package"]
    install = recipe.get("install", {})

    def resolve(p: Path) -> Path:
        p = p.expanduser()
        return p if p.is_absolute() else Path.cwd() / p

    # --root is the install root (an alternate $HOME for placement); the
    # recipe's [install] destination is a suffix under that root, so each
    # package keeps its own directory (e.g. <root>/apps/rar)
    root = resolve_root(root_override)
    destination = Path(install.get("destination", "apps"))
    if not destination.is_absolute():
        destination = root / destination
    bin_dir = resolve(Path(bin_override)) if bin_override else root / "bin"
    build = recipe.get("build", {})
    return {
        "version": pkg["version"],
        "os": detect_os(),
        "arch": detect_arch(),
        "home": str(Path.home()),
        "root": str(root),
        "destination": str(destination),
        "bin": str(bin_dir),
        "workdir": build.get("workdir", ""),
    }


def expand(template: str, ctx: dict, what: str) -> str:
    class _Ctx(dict):
        def __missing__(self, key):
            raise RecipeError("unknown template variable {%s} in %s" % (key, what))

    try:
        return template.format_map(_Ctx(ctx))
    except (KeyError, IndexError, ValueError) as e:
        raise RecipeError("bad template in %s: %s" % (what, e))


# --------------------------------------------------------------------------
# fetch / verify / extract
# --------------------------------------------------------------------------

def fetch(url: str, expected_sha256: str | None, root: Path) -> Path:
    """Download url into the cache (unless already cached and verified)."""
    cache = cache_dir(root)
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(url.encode()).hexdigest()[:16]
    name = url.rsplit("/", 1)[-1] or "download"
    cached = cache / ("%s-%s" % (key, name))

    if cached.exists():
        if not expected_sha256:
            step("using cached %s" % cached.name)
            return cached
        actual = sha256_of(cached)
        if actual == expected_sha256:
            step("using cached %s (sha256 verified)" % cached.name)
            return cached
        eprint("qdinstall: cached file %s failed sha256 check, re-downloading" % cached.name)
        cached.unlink()

    step("fetching %s" % url)
    tmp = cached.with_suffix(cached.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "qdinstall"})
        with urllib.request.urlopen(req) as resp, open(tmp, "wb") as out:
            shutil.copyfileobj(resp, out)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise RecipeError("download failed: %s" % e)

    if expected_sha256:
        actual = sha256_of(tmp)
        if actual != expected_sha256:
            tmp.unlink(missing_ok=True)
            raise RecipeError(
                "sha256 mismatch for %s\n  expected: %s\n  actual:   %s"
                % (url, expected_sha256, actual)
            )
        step("sha256 verified")
    os.replace(tmp, cached)
    return cached


def extract(archive: Path, workdir: Path) -> None:
    lower = archive.name.lower()
    step("unpacking %s" % archive.name)
    try:
        if lower.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(workdir)
        elif tarfile.is_tarfile(archive):
            with tarfile.open(archive) as tf:
                # refuse absolute paths and ../ escapes
                for member in tf.getmembers():
                    dest = (workdir / member.name).resolve()
                    if not str(dest).startswith(str(workdir.resolve())):
                        raise RecipeError("archive contains unsafe path: %s" % member.name)
                tf.extractall(workdir)
        else:
            raise RecipeError(
                "cannot determine how to unpack %s (need .zip or tar archive)" % archive.name
            )
    except (zipfile.BadZipFile, tarfile.TarError) as e:
        raise RecipeError("failed to unpack %s: %s" % (archive.name, e))


def git_clone(url: str, tag: str | None, workdir: Path) -> Path:
    target = workdir / Path(url.rstrip("/")).name
    if target.name.endswith(".git"):
        target = target.with_name(target.name[:-4])
    step("cloning %s" % url)
    run(["git", "clone", url, str(target)], cwd=workdir, what="git clone")
    if tag:
        step("checking out %s" % tag)
        run(["git", "checkout", tag], cwd=target, what="git checkout")
    return target


def run(cmd: list[str], cwd: Path, what: str) -> None:
    step("%s: %s" % (what, " ".join(cmd)))
    try:
        proc = subprocess.run(cmd, cwd=str(cwd))
    except OSError as e:
        raise RecipeError("%s failed to start: %s" % (what, e))
    if proc.returncode != 0:
        raise RecipeError("%s failed with exit code %d" % (what, proc.returncode))


# --------------------------------------------------------------------------
# install (file placement)
# --------------------------------------------------------------------------

# magic bytes for ELF and Mach-O (32/64-bit, both endiannesses) and fat binaries
EXEC_MAGICS = (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
               b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")


def looks_executable(path: Path) -> bool:
    """True if the file has a shebang or a known executable magic header.

    Used to restore the exec bit, which zip archives often drop."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return head.startswith(b"#!") or head in EXEC_MAGICS


def fix_exec_bits(path: Path) -> None:
    if path.is_dir():
        for root, _dirs, files in os.walk(path):
            for name in files:
                f = Path(root) / name
                if looks_executable(f):
                    os.chmod(f, 0o755)
    elif looks_executable(path):
        os.chmod(path, 0o755)


def place_specs(specs: list[str], ctx: dict, action: str) -> list[str]:
    """Apply 'src -> dst' specs for one action: copy, move, or symlink.

    Relative src and dst resolve against the install root for all three
    verbs; the temp unpack dir is reachable only via {staging}.  Returns
    the installed/linked paths."""
    installed = []
    for spec in specs:
        src, dst_raw = [s.strip() for s in spec.split("->")]
        what = "%s spec %r" % (action, spec)
        if "{staging}" in dst_raw:
            raise RecipeError(
                "%s: {staging} cannot be used in a dst -- the staging dir is "
                "deleted when the install finishes" % what)
        dst_raw = expand(dst_raw, ctx, what)
        dst = Path(dst_raw).expanduser()
        if not dst.is_absolute():
            dst = Path(ctx["root"]) / dst

        if action == "symlink":
            if "{staging}" in src:
                raise RecipeError(
                    "%s: {staging} cannot be used as a symlink target -- the "
                    "link would dangle as soon as the install finishes"
                    % what)
            pattern = expand(src, ctx, what)
            if not pattern.startswith("/"):
                pattern = str(Path(ctx["root"]) / pattern)
            # glob support so '{destination}/bin/* -> {bin}/' can link a whole
            # directory of installed tools at once
            matches = sorted(globmod.glob(pattern, recursive=True))
            if not matches:
                raise RecipeError(
                    "%s: symlink target %s does not exist (is a copy/move "
                    "spec for it missing, or ordered after this one?)"
                    % (what, pattern))
            if len(matches) > 1 and not (dst_raw.endswith("/") or dst.is_dir()):
                raise RecipeError("%s: %d targets but dst %s is not a directory"
                                  % (what, len(matches), dst))
            for match in matches:
                target = Path(match)
                if dst_raw.endswith("/") or dst.is_dir():
                    dst.mkdir(parents=True, exist_ok=True)
                    link = dst / target.name
                else:
                    link = dst
                if link.is_symlink():
                    link.unlink()
                elif link.exists():
                    raise RecipeError("%s: refusing to overwrite existing %s "
                                      "with a symlink" % (what, link))
                link.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(str(target), str(link))
                step("linked %s -> %s" % (link, target))
                installed.append(str(link))
            continue

        src_glob = expand(src, ctx, what)
        if not src_glob.startswith("/"):
            src_glob = str(Path(ctx["root"]) / src_glob)
        matches = sorted(globmod.glob(src_glob, recursive=True))
        if not matches:
            raise RecipeError(
                "%s: no match for %r (relative paths resolve against the "
                "install root; use {staging}/... for files from the unpacked "
                "archive)" % (what, src))

        for match in matches:
            src_path = Path(match)
            # cp/rsync-style semantics:
            #   - dst ending in "/": place *into* that directory
            #   - a file src and dst already a directory: place into it
            #   - otherwise: dst is the destination itself; a directory src
            #     is placed *at* dst, replacing any leftover from a previous
            #     (possibly failed) run
            if dst_raw.endswith("/") or (not src_path.is_dir() and dst.is_dir()):
                dst.mkdir(parents=True, exist_ok=True)
                target = dst / src_path.name
            else:
                target = dst
            # remove leftovers so reinstalls are idempotent
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
            try:
                if action == "move":
                    shutil.move(str(src_path), str(target))
                elif src_path.is_dir():
                    # symlinks=True keeps symlinks as symlinks; some build
                    # trees (e.g. vlang) contain dangling ones that would
                    # otherwise abort the copy
                    shutil.copytree(src_path, target, symlinks=True)
                    fix_exec_bits(target)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, target)
                    fix_exec_bits(target)
            except (OSError, shutil.Error) as e:
                raise RecipeError("failed to %s %s to %s: %s" % (action, src_path, target, e))
            step("installed %s" % target)
            installed.append(str(target))
    return installed


def install_placements(recipe: dict, ctx: dict) -> list[str]:
    """Apply the recipe's [install] copy/move/symlink specs.

    Fixed order: copy, then move, then symlink -- symlink targets must
    already exist, i.e. be placed by an earlier copy/move spec."""
    install = recipe.get("install", {})
    installed = []
    for action in ("copy", "move", "symlink"):
        specs = install.get(action, [])
        if specs:
            installed.extend(place_specs(specs, ctx, action))
    if not installed:
        raise RecipeError("%s: [install] needs at least one of copy/move/symlink"
                          % recipe["package"]["name"])
    return installed


# --------------------------------------------------------------------------
# recipe types
# --------------------------------------------------------------------------

def type_download_and_unpack(recipe: dict, workdir: Path, ctx: dict) -> list[str]:
    src = recipe["source"]
    url = expand(src["url"], ctx, "source.url")
    sha = src.get("sha256")
    if not sha:
        eprint(
            "qdinstall: warning: %s has no sha256; download is not verified"
            % recipe["package"]["name"]
        )
    archive = fetch(url, sha, Path(ctx["root"]))
    extract(archive, workdir)
    return install_placements(recipe, ctx)


def type_build_from_source(recipe: dict, workdir: Path, ctx: dict) -> list[str]:
    src = recipe["source"]
    if src.get("git"):
        tag = expand(src["tag"], ctx, "source.tag") if src.get("tag") else None
        repo = git_clone(expand(src["git"], ctx, "source.git"), tag, workdir)
    else:
        url = expand(src["url"], ctx, "source.url")
        sha = src.get("sha256")
        if not sha:
            eprint(
                "qdinstall: warning: %s has no sha256; download is not verified"
                % recipe["package"]["name"]
            )
        archive = fetch(url, sha, Path(ctx["root"]))
        extract(archive, workdir)

    # [build] workdir is always relative to the working root, whatever the
    # source type; without it, git builds run in the repo and tarball builds
    # in the unpack root.
    build = recipe.get("build", {})
    build_ctx = dict(ctx)
    workdir_rel = expand(build["workdir"], build_ctx, "build.workdir") if build.get("workdir") else ""
    build_ctx["workdir"] = workdir_rel
    if workdir_rel:
        build_root = workdir / workdir_rel
        if not build_root.is_dir():
            raise RecipeError("%s: [build] workdir %r not found after unpacking"
                              % (recipe["package"]["name"], workdir_rel))
    elif src.get("git"):
        build_root = repo
    else:
        build_root = workdir

    if build.get("script"):
        script = expand(build["script"], build_ctx, "build.script")
        run(["/bin/sh", "-c", script], cwd=build_root, what="build script")
    else:
        if build.get("configure") is not None:
            args = shlex.split(expand(build["configure"], build_ctx, "build.configure"))
            run(["./configure"] + args, cwd=build_root, what="configure")
        if "make" in build:
            args = shlex.split(build["make"]) if build["make"] else []
            run(["make"] + args, cwd=build_root, what="make")
        if build.get("install"):
            cmd = shlex.split(expand(build["install"], build_ctx, "build.install"))
            run(cmd, cwd=build_root, what="install")

    return install_placements(recipe, ctx)


TYPES = {
    "DownloadAndUnpack": type_download_and_unpack,
    "BuildFromSource": type_build_from_source,
}


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def install_one(path: Path, root: str | None, bin_dir: str | None) -> None:
    recipe = load_recipe(path)
    name = recipe["package"]["name"]
    version = recipe["package"]["version"]
    rtype = recipe["type"]["name"]
    ctx = make_context(recipe, root, bin_dir)
    root_path = Path(ctx["root"])

    step("installing %s %s (%s)" % (name, version, rtype))
    workdir = Path(tempfile.mkdtemp(prefix="qdinstall-"))
    ctx["staging"] = str(workdir)
    try:
        installed = TYPES[rtype](recipe, workdir, ctx)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    manifest = load_manifest(root_path)
    manifest[name] = {
        "version": version,
        "type": rtype,
        "recipe": recipe["_path"],
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "files": installed,
    }
    save_manifest(root_path, manifest)
    step("done: %s %s" % (name, version))


def cmd_install(args: argparse.Namespace) -> int:
    path = Path(args.recipe).expanduser()
    if path.is_dir():
        recipes = sorted(path.glob("*.qd"))
        if not recipes:
            eprint("qdinstall: no .qd recipes found in %s" % path)
            return 1
    else:
        recipes = [path]

    failed = []
    for recipe_path in recipes:
        if len(recipes) > 1:
            step("=== %s ===" % recipe_path.name)
        try:
            install_one(recipe_path, args.root, args.bin)
        except RecipeError as e:
            eprint("qdinstall: error: %s" % e)
            failed.append(recipe_path.name)
    if failed:
        eprint("qdinstall: %d of %d recipes failed: %s"
               % (len(failed), len(recipes), ", ".join(failed)))
        return 1
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    root = resolve_root(args.root)
    manifest = load_manifest(root)
    if not manifest:
        print("nothing installed (manifest: %s)" % manifest_path(root))
        return 0
    width = max(len(n) for n in manifest)
    for name in sorted(manifest):
        entry = manifest[name]
        print("%-*s  %-10s  %-18s  %s"
              % (width, name, entry.get("version", "?"),
                 entry.get("installed_at", "?"), entry.get("recipe", "?")))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    recipe = load_recipe(Path(args.recipe))
    name = recipe["package"]["name"]
    version = recipe["package"]["version"]
    entry = load_manifest(resolve_root(args.root)).get(name)
    if entry is None:
        print("%s: not installed" % name)
        return 1
    if entry.get("version") != version:
        print("%s: installed %s, recipe wants %s" % (name, entry.get("version"), version))
        return 1
    missing = [f for f in entry.get("files", []) if not Path(f).exists()]
    if missing:
        print("%s: %s installed but files missing:" % (name, entry.get("version")))
        for f in missing:
            print("  %s" % f)
        return 1
    print("%s: %s installed and up to date" % (name, version))
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    root = resolve_root(args.root)
    manifest = load_manifest(root)
    entry = manifest.get(args.name)
    if entry is None:
        eprint("qdinstall: %s is not installed" % args.name)
        return 1
    for f in entry.get("files", []):
        p = Path(f)
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
            step("removed %s/" % p)
        elif p.exists() or p.is_symlink():
            p.unlink()
            step("removed %s" % p)
        else:
            step("already gone: %s" % p)
    del manifest[args.name]
    save_manifest(root, manifest)
    return 0


def cmd_bump(args: argparse.Namespace) -> int:
    path = Path(args.recipe).expanduser()
    if not path.is_file():
        eprint("qdinstall: recipe not found: %s" % path)
        return 1
    recipe = load_recipe(path)
    old_version = recipe["package"]["version"]
    new_version = args.version
    root = resolve_root(args.root)

    # verify the new version's source BEFORE touching the recipe file
    new_recipe = copy.deepcopy(recipe)
    new_recipe["package"]["version"] = new_version
    ctx = make_context(new_recipe)
    src = new_recipe["source"]

    sha_note = ""
    if src.get("git"):
        url = expand(src["git"], ctx, "source.git")
        if src.get("tag"):
            tag = expand(src["tag"], ctx, "source.tag")
            ref = "refs/tags/%s" % tag
        else:
            tag, ref = None, "HEAD"
        step("verifying git ref %s of %s" % (ref, url))
        proc = subprocess.run(
            ["git", "ls-remote", "--exit-code", "--tags", url, ref],
            capture_output=True, text=True)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RecipeError("git ref %s does not exist in %s"
                              % (ref, url))
        sha_note = "(git source; no hash to update)"
    else:
        url = expand(src["url"], ctx, "source.url")
        step("verifying %s" % url)
        cached = fetch(url, None, root)
        if "sha256" in src:
            sha_note = "(sha256 updated)"
        else:
            sha_note = "(no sha256 field; URL verified, nothing to record)"
        new_sha = sha256_of(cached)

    # build the new file contents and swap them in atomically
    text = path.read_text()
    new_text, n = re.subn(
        r'(?m)^version = "%s"$' % re.escape(old_version),
        'version = "%s"' % new_version, text, count=1)
    if n != 1:
        raise RecipeError("could not find 'version = \"%s\"' in %s"
                          % (old_version, path.name))
    if not src.get("git") and "sha256" in src:
        new_text, n = re.subn(
            r'(?m)^sha256 = "[0-9a-f]{64}"$',
            'sha256 = "%s"' % new_sha, new_text, count=1)
        if n != 1:
            raise RecipeError("could not find a sha256 line in %s" % path.name)

    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(new_text)
    os.replace(tmp, path)
    step("bumped %s %s -> %s %s" % (recipe["package"]["name"], old_version,
                                    new_version, sha_note))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="qdinstall", description="quick and dirty installer")
    sub = parser.add_subparsers(dest="command", required=True)

    p_install = sub.add_parser(
        "install", help="install from a recipe file or a directory of .qd recipes")
    p_install.add_argument("recipe", help="recipe file (.qd) or directory of .qd recipes")
    p_install.add_argument("--root", metavar="DIR", help=ROOT_HELP)
    p_install.add_argument("--bin", metavar="DIR",
                           help="override the binary directory (default <root>/bin)")
    p_install.set_defaults(func=cmd_install)

    p_list = sub.add_parser("list", help="list installed packages")
    p_list.add_argument("--root", metavar="DIR", help=ROOT_HELP)
    p_list.set_defaults(func=cmd_list)

    p_check = sub.add_parser("check", help="check a recipe against what is installed")
    p_check.add_argument("recipe")
    p_check.add_argument("--root", metavar="DIR", help=ROOT_HELP)
    p_check.set_defaults(func=cmd_check)

    p_remove = sub.add_parser("remove", help="remove an installed package")
    p_remove.add_argument("name")
    p_remove.add_argument("--root", metavar="DIR", help=ROOT_HELP)
    p_remove.set_defaults(func=cmd_remove)

    p_bump = sub.add_parser(
        "bump", help="bump a recipe to a new version, verifying the source "
                     "and updating its sha256")
    p_bump.add_argument("recipe", help="recipe file (.qd)")
    p_bump.add_argument("version", help="new version")
    p_bump.add_argument("--root", metavar="DIR", help=ROOT_HELP)
    p_bump.set_defaults(func=cmd_bump)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RecipeError as e:
        eprint("qdinstall: error: %s" % e)
        return 1
    except KeyboardInterrupt:
        eprint("qdinstall: interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())