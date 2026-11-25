#!/usr/bin/env bash
# Prepare a dedicated Debian 13 x86-64 Mininet guest.
set -euo pipefail
cd "$(dirname "$0")/.."
project=$PWD

apt-get update
apt-get install -y --no-install-recommends python3-venv mininet \
  openvswitch-switch iperf tcpdump curl ca-certificates git \
  build-essential autoconf automake libtool
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p .tools/bin
archive=mongodb-linux-x86_64-debian13-9.0.4.tgz
curl -fLsS --retry 2 "https://fastdl.mongodb.org/linux/$archive" -o "$work/$archive"
(
  cd "$work"
  printf '%s  %s\n' d1ab22e2aae1c01b939c44c74690bc75dc6d2a048cde950f1c84b6c89d744c6c "$archive" | sha256sum -c -
)
tar -xzf "$work/$archive" --strip-components=1 -C .tools \
  "mongodb-linux-x86_64-debian13-9.0.4/bin/mongod"

sflow_commit=2a9ccdbcbd12647a29c908481d8e598da36d48d1
git init -q "$work/sflowtool"
git -C "$work/sflowtool" fetch -q --depth=1 https://github.com/sflow/sflowtool.git "$sflow_commit"
test "$(git -C "$work/sflowtool" rev-parse FETCH_HEAD)" = "$sflow_commit"
git -C "$work/sflowtool" checkout -q --detach FETCH_HEAD
(
  cd "$work/sflowtool"
  autoreconf -fi
  ./configure --prefix="$project/.tools" CFLAGS='-std=gnu11 -O2'
  make -j2
  make install
)
systemctl start openvswitch-switch
