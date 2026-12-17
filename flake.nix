{
  # No inputs on purpose: nixpkgs is pinned by npins, so what you evaluate is
  # exactly what CI built and cached.
  outputs = _: {
    packages.x86_64-linux = import ./. { system = "x86_64-linux"; };
  };
}
