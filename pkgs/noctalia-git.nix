{
  noctalia,
  pins,
}:
noctalia.overrideAttrs {
  src = pins.noctalia-git.outPath;
}
