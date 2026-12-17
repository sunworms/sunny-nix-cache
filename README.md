# sunny-nix-cache

Nix binary cache for `-git` and source-built packages, served from the `cache`
GitHub release of this repo. Built by Actions every night.

## Setup (once)

1. Create a **public** repo `sunworms/sunny-nix-cache` (don't add a README there).
2. Make a signing key, outside the repo:

       nix --extra-experimental-features nix-command key generate-secret \
         --key-name sunny-nix-cache-1 > ~/sunny-cache.secret
       nix --extra-experimental-features nix-command key convert-secret-to-public \
         < ~/sunny-cache.secret

   Save the printed public key. Back up the secret file somewhere safe.
3. From the unzipped folder:

       git init -b main && git add -A && git commit -m "nix binary cache"
       git remote add origin git@github.com:sunworms/sunny-nix-cache.git
       gh secret set NIX_SIGNING_KEY < ~/sunny-cache.secret
       git push -u origin main

4. The push starts the first run (see the Actions tab). If it started before the
   secret existed, run it again: `gh workflow run cache.yml`.
   The first run creates `npins/` and commits it, so `git pull` afterwards.
5. If the run fails on permissions: Settings > Actions > General > Workflow
   permissions > Read and write.

## Use the cache

nix.conf:

    extra-substituters = https://github.com/sunworms/sunny-nix-cache/releases/download/cache
    extra-trusted-public-keys = sunny-nix-cache-1:PASTE_PUBLIC_KEY

NixOS-style modules:

    nix.settings.extra-substituters = [ "https://github.com/sunworms/sunny-nix-cache/releases/download/cache" ];
    nix.settings.extra-trusted-public-keys = [ "sunny-nix-cache-1:PASTE_PUBLIC_KEY" ];

Then take the packages from this repo.

Flakes (do **not** set `inputs.sunny.inputs.nixpkgs.follows`; there is none):

    inputs.sunny.url = "github:sunworms/sunny-nix-cache";
    # inputs.sunny.packages.x86_64-linux.foot-git

Without flakes:

    (import (fetchTarball "https://github.com/sunworms/sunny-nix-cache/archive/main.tar.gz") { }).foot-git

A package taken from your own nixpkgs has a different store path and will not
come from this cache.

## Add a package

1. Write `pkgs/<name>.nix`.
2. Add it to `default.nix`.
3. Add it to `PINS` in `scripts/cache.py` under the same name: its npins source,
   or `None` for a plain override.
4. Push.

## Behaviour

- **Skip:** a package whose output paths are already in the cache isn't built.
- **Updates:** sources nightly; nixpkgs on Mondays (or tick `update_nixpkgs`
  when running the workflow by hand). If a source update fails to build, the
  old pin is kept. A nixpkgs bump is not rolled back automatically.
- **GC:** paths no current package needs are deleted after 14 days
  (`KEEP_DAYS`). A failed package keeps its last good version.
- **Full release:** unused paths are evicted early, oldest first. If everything
  left is in use, the run fails before uploading; cached packages keep working.
- **Not uploaded:** anything cache.nixos.org already has.
- **Limits:** 2 GiB per file and 1000 files per release (about 500 store paths).
  GitHub states no limit on total size or bandwidth.
- **Old commits:** GC never changes what a commit of this repo evaluates to. It
  only means an old version may have to be rebuilt, which needs its upstream
  source to still be available. Raise `KEEP_DAYS` (workflow `env`) to keep
  binaries longer.
