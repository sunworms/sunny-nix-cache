{
  fastfetch,
  fastfetch-unwrapped,
}: let
  fastfetchUnwrapped = fastfetch-unwrapped.overrideAttrs (old: {
    patches =
      (old.patches or [])
      ++ [
        ./fastfetch.patch
      ];
  });
in
  fastfetch.override {
    fastfetch-unwrapped = fastfetchUnwrapped;
  }
