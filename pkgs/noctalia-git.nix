{
  noctalia,
  pins,
}:
noctalia.overrideAttrs {
  version = "0-git-${builtins.substring 0 7 pins.noctalia-git.revision}";
  src = pins.noctalia-git.outPath;
}
