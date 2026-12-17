#!/usr/bin/env python3
"""Update pins, build what isn't cached, publish to a GitHub release, and GC.

The release holds a flat Nix binary cache: nix-cache-info, <hash>.narinfo,
<file hash>.nar.zst, plus state.json (our index, used for skipping and GC) and
roots.json (the outputs of the last successful build of each package).
"""

import datetime
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

# Package name (in default.nix) -> how to pin its source with npins.
# Use None for a package with no source of its own, such as a plain override.
PINS = {
    "noctalia-git": ["github", "noctalia-dev", "noctalia", "--branch", "main"],
    "p7zip-rar": None,
    "yazi-unfree": None,
    "fastfetch-finix": None,
}
NIXPKGS = ["channel", "nixos-unstable"]

TAG = os.environ.get("CACHE_TAG", "cache")
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "14"))
MAX_ASSETS = int(os.environ.get("MAX_ASSETS", "1000"))
UPSTREAM = os.environ.get("UPSTREAM", "https://cache.nixos.org")
SOURCES = pathlib.Path("npins/sources.json")


class CacheFull(Exception):
    pass


def run(*cmd, capture=False):
    result = subprocess.run(
        cmd, check=True, text=True, stdout=subprocess.PIPE if capture else None
    )
    return result.stdout.strip() if capture else ""


def store_hash(path):
    return os.path.basename(path)[:32]


# --- release storage ---------------------------------------------------------

def ensure_release():
    found = subprocess.run(["gh", "release", "view", TAG], capture_output=True)
    if found.returncode != 0:
        run("gh", "release", "create", TAG, "--title", "nix binary cache",
            "--notes", "Built by Actions", "--latest=false")


def list_assets():
    repo = os.environ["GITHUB_REPOSITORY"]
    release = run("gh", "api", f"repos/{repo}/releases/tags/{TAG}", "--jq", ".id",
                  capture=True)
    names = run("gh", "api", "--paginate",
                f"repos/{repo}/releases/{release}/assets?per_page=100",
                "--jq", ".[].name", capture=True)
    return set(names.split())


def upload(files):
    if files:
        run("gh", "release", "upload", TAG, "--clobber", *map(str, files))


def load_state(assets, tmp):
    if "state.json" not in assets:
        return {}
    run("gh", "release", "download", TAG, "-p", "state.json", "-D", str(tmp), "--clobber")
    return json.loads((tmp / "state.json").read_text())


def save_state(state, tmp):
    path = tmp / "state.json"
    path.write_text(json.dumps(state, indent=1, sort_keys=True))
    upload([path])


# --- pins --------------------------------------------------------------------

def ensure_pins():
    if not SOURCES.exists():
        run("npins", "init", "--bare")
    have = json.loads(SOURCES.read_text())["pins"]
    for name, spec in {"nixpkgs": NIXPKGS, **PINS}.items():
        if spec and name not in have:
            run("npins", "add", "--name", name, *spec)


# --- build and publish -------------------------------------------------------

def outputs(name):
    with tempfile.TemporaryDirectory() as roots:
        drv = run("nix-instantiate", "default.nix", "-A", name,
                  "--add-root", f"{roots}/drv", capture=True)
        drv = os.path.realpath(drv.split("!")[0])
        return run("nix-store", "--query", "--outputs", drv, capture=True).split()


def upstream_has(digest):
    request = urllib.request.Request(f"{UPSTREAM}/{digest}.narinfo", method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=30):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise


def live_set(roots, state):
    """Every cached path reachable from the roots."""
    live, todo = set(), [d for digests in roots.values() for d in digests]
    while todo:
        digest = todo.pop()
        if digest in live or digest not in state:
            continue
        live.add(digest)
        todo += state[digest]["refs"]
    return live


def delete_unlisted(state, assets):
    """Delete files that the index no longer mentions."""
    keep = {"nix-cache-info", "state.json", "roots.json"}
    for digest, entry in state.items():
        keep |= {f"{digest}.narinfo", entry["nar"]}
    # narinfo before nar, so a narinfo never points at a missing file.
    for name in sorted(assets - keep, key=lambda n: not n.endswith(".narinfo")):
        print(f"gc: deleting {name}")
        run("gh", "release", "delete-asset", TAG, name, "--yes")
        assets.discard(name)


def make_room(new_files, protected, roots, state, assets, tmp):
    """Evict unused paths early, oldest first, if the upload would not fit."""
    delete_unlisted(state, assets)  # leftovers from interrupted uploads
    needed = len(new_files - assets)
    live = live_set(roots, state) | protected
    unused = sorted((d for d in state if d not in live),
                    key=lambda d: state[d].get("seen", ""))
    while len(assets) + needed > MAX_ASSETS and unused:
        del state[unused.pop(0)]
        save_state(state, tmp)
        delete_unlisted(state, assets)
    if len(assets) + needed > MAX_ASSETS:
        raise CacheFull(f"release is full: {len(assets)} files in use, {needed} more needed, "
                 f"limit {MAX_ASSETS}. Remove a package or use a second release.")


def publish(paths, roots, state, assets, tmp):
    staging = pathlib.Path(tempfile.mkdtemp(dir=tmp))
    key = os.environ["NIX_KEY_FILE"]
    run("nix", "--extra-experimental-features", "nix-command", "copy", "--to",
        f"file://{staging}?compression=zstd&secret-key={key}", *paths)

    nars, narinfos, entries, closure = [], [], {}, set()
    for narinfo in staging.glob("*.narinfo"):
        digest = narinfo.stem
        closure.add(digest)
        if digest in state and narinfo.name in assets:
            continue
        if upstream_has(digest):
            continue
        fields = dict(line.split(": ", 1) for line in narinfo.read_text().splitlines()
                      if ": " in line)
        nar = staging / fields["URL"]
        # Release assets can't live in folders, so drop the "nar/" prefix. The
        # signature does not cover the URL, so it stays valid.
        narinfo.write_text(narinfo.read_text().replace(f"URL: {fields['URL']}",
                                                       f"URL: {nar.name}"))
        nars.append(nar)
        narinfos.append(narinfo)
        entries[digest] = {
            "path": fields["StorePath"],
            "nar": nar.name,
            "refs": [r[:32] for r in fields.get("References", "").split()],
        }

    new_files = {p.name for p in nars + narinfos} | {"nix-cache-info", "state.json", "roots.json"}
    make_room(new_files, closure, roots, state, assets, tmp)

    info = staging / "nix-cache-info"
    if info.name not in assets:
        info.write_text("StoreDir: /nix/store\nWantMassQuery: 1\nPriority: 50\n")
        upload([info])
    # NARs first: a narinfo must never point at a file that isn't there yet.
    upload(nars)
    upload(narinfos)
    state.update(entries)
    assets.update(p.name for p in nars + narinfos + [info])
    save_state(state, tmp)
    print(f"uploaded {len(entries)} store path(s)")


def process(name, roots, state, assets, tmp):
    """Return the output hashes of a package, building and uploading if needed."""
    paths = outputs(name)
    digests = [store_hash(p) for p in paths]
    if all(d in state and f"{d}.narinfo" in assets for d in digests):
        print(f"{name}: already cached, skipping")
        return digests
    print(f"{name}: building")
    built = run("nix-build", "default.nix", "-A", f"{name}.all", "--no-out-link",
                capture=True).split()
    publish(built, roots, state, assets, tmp)
    return digests


# --- garbage collection ------------------------------------------------------

def collect_garbage(roots, state, assets, tmp):
    today = datetime.date.today()
    live = live_set(roots, state)
    for digest in list(state):
        entry = state[digest]
        if digest in live or "seen" not in entry:
            entry["seen"] = today.isoformat()
        elif (today - datetime.date.fromisoformat(entry["seen"])).days > KEEP_DAYS:
            del state[digest]

    # Save the index before deleting, so it never lists a missing file.
    save_state(state, tmp)
    delete_unlisted(state, assets)
    if len(assets) > 0.9 * MAX_ASSETS:
        print(f"::warning::{len(assets)}/{MAX_ASSETS} release assets used")


# --- main --------------------------------------------------------------------

def main():
    ensure_pins()
    ensure_release()
    failed = []
    with tempfile.TemporaryDirectory() as directory:
        tmp = pathlib.Path(directory)
        assets = list_assets()
        state = load_state(assets, tmp)

        if os.environ.get("UPDATE_NIXPKGS") == "true":
            run("npins", "update", "nixpkgs")

        # Last good outputs per package. A failed build keeps its old entry, so
        # GC can always run without deleting the version that still works.
        roots = {}
        if "roots.json" in assets:
            run("gh", "release", "download", TAG, "-p", "roots.json", "-D", str(tmp),
                "--clobber")
            roots = json.loads((tmp / "roots.json").read_text())
        roots = {name: digests for name, digests in roots.items() if name in PINS}

        for name in PINS:
            before = SOURCES.read_text()
            try:
                if PINS[name]:
                    run("npins", "update", name)
                roots[name] = process(name, roots, state, assets, tmp)
                (tmp / "roots.json").write_text(json.dumps(roots))
                upload([tmp / "roots.json"])
                assets.add("roots.json")
            except (subprocess.CalledProcessError, CacheFull) as error:
                print(f"::error::{name} failed: {error}")
                failed.append(name)
                SOURCES.write_text(before)  # keep the last pin that worked

        collect_garbage(roots, state, assets, tmp)

    sys.exit(f"failed: {', '.join(failed)}" if failed else 0)


if __name__ == "__main__":
    main()
