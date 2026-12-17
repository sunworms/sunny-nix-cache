# Works without flakes: nix-build -A foot-git
{
  system ? builtins.currentSystem,
}: let
  pins = import ./npins;
  pkgs = import pins.nixpkgs {
    inherit system;
    config = {allowUnfree = true;};
    overlays = [];
  };
  call = file: pkgs.callPackage file {inherit pins;};
in {
  noctalia-git = call ./pkgs/noctalia-git.nix;
  p7zip-rar = pkgs.callPackage ./pkgs/p7zip-rar.nix {};
  yazi-unfree = pkgs.callPackage ./pkgs/yazi-unfree.nix {};
  fastfetch-finix = pkgs.callPackage ./pkgs/fastfetch-finix.nix {};
}
