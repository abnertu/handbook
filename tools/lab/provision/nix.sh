#!/usr/bin/env bash
# Nix VM base: the official multi-user installer (daemon mode) at a pinned version, flakes on,
# cache.nixos.org through the cache VM, and the pinned Nixpkgs and Home Manager sources in the
# store, so that pages lock to them without a download from GitHub.
# --- common.sh is inlined by lab.sh ---
NIX_VERSION=2.36.1
NIX_INSTALL_SHA256=70747cfedea7aa9306e0aed7344736d95602c7c85578a2d4b5f23e9a3f1bcd36
NIXPKGS_REV=ff8c1669a92f2e940794464130164ea73ed8c9a6      # nixos-26.11
HOME_MANAGER_REV=3be7d9ff828ecc71ea5f1228ccaa235e59c510a0 # release-26.11
# No jq: a page shows that a devShell tool is gone from PATH after the shell exits.
"${APT[@]}" install curl xz-utils git tcpdump
curl -fsSL "https://releases.nixos.org/nix/nix-$NIX_VERSION/install" -o /tmp/nix-install
echo "$NIX_INSTALL_SHA256  /tmp/nix-install" | sha256sum -c -
cat >/tmp/nix-extra.conf <<'CFG'
experimental-features = nix-command flakes
substituters = http://10.0.2.2:22815
trusted-public-keys = cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY=
CFG
sh /tmp/nix-install --daemon --yes --no-channel-add --nix-extra-conf-file /tmp/nix-extra.conf
rm -f /tmp/nix-install /tmp/nix-extra.conf
# The lab account locks a flake with the two inputs once: their sources stay in the store and in
# its fetcher cache, so a page that locks the same revisions downloads nothing from GitHub. A GC
# root keeps them through a page's garbage collection.
pin=$(sudo -u lab mktemp -d)
cat >"$pin/flake.nix" <<NIX
{
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/$NIXPKGS_REV";
  inputs.home-manager.url = "github:nix-community/home-manager/$HOME_MANAGER_REV";
  inputs.home-manager.inputs.nixpkgs.follows = "nixpkgs";
  outputs = _: { };
}
NIX
chown lab: "$pin/flake.nix"
# shellcheck disable=SC2024 # root owns the output file
sudo -u lab -H sh -c 'cd "$1" && exec /nix/var/nix/profiles/default/bin/nix flake archive --json' _ "$pin" >/tmp/archive.json
mkdir -p /nix/var/nix/gcroots/lab
python3 -c 'import json, sys; [print(k, v["path"]) for k, v in json.load(open(sys.argv[1]))["inputs"].items()]' /tmp/archive.json | while read -r name store_path; do
  ln -sfn "$store_path" "/nix/var/nix/gcroots/lab/$name"
  echo "pinned $name $store_path"
done
rm -rf "$pin" /tmp/archive.json
# Pages resolve `nixpkgs` and `home-manager` to the pinned sources. The global registry is a
# download that the cache VM does not serve, so the base turns it off.
/nix/var/nix/profiles/default/bin/nix registry add --registry /etc/nix/registry.json nixpkgs "github:NixOS/nixpkgs/$NIXPKGS_REV"
/nix/var/nix/profiles/default/bin/nix registry add --registry /etc/nix/registry.json home-manager "github:nix-community/home-manager/$HOME_MANAGER_REV"
echo 'flake-registry =' >>/etc/nix/nix.conf
systemctl restart nix-daemon.service
/nix/var/nix/profiles/default/bin/nix --version
/nix/var/nix/profiles/default/bin/nix config show sandbox
common_finish
