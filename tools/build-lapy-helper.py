#!/usr/bin/env python3
# ps5-native-app-boilerplate - Build the pinned upstream Lapy one-shot helper.
# Copyright (C) 2026 BlackBearReloaded
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fetch, build, and verify upstream Lapy's exact-title elfldr helper."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".deps/lapy"
LAPY_COMMIT = "57fcc19b7f57e46c823d6f2a6c6233ebf3288079"
# The repository of Lapy's license holder. The fork first used here is gone;
# this one still serves the same commit, which the hash above identifies.
LAPY_URL = "https://github.com/ArkSama/PS5-Lapy-JB-Daemon.git"
LAPY = CACHE / f"PS5-Lapy-JB-Daemon-{LAPY_COMMIT[:7]}"
SDK_URL = "https://github.com/ps5-payload-dev/sdk/releases/download/v0.50/ps5-payload-sdk.zip"
SDK_SHA256 = "2993a69e52fea04a32bf1753318fc60b3f918ab635bdf946870e7d1849557bb2"
# The SDK's startup code exits before main() on a firmware it has no kernel
# offsets for. crt1.o is rebuilt from this newer commit to cover 14.23-14.42;
# see tooling/payload-sdk/README.md.
SDK_GIT_URL = "https://github.com/ps5-payload-dev/sdk.git"
SDK_COMMIT = "dfcd88c5b30c6afd60a8ee771e46fef23e6a6aa0"
SDK_PATCH = ROOT / "tooling/payload-sdk/crt-iommu-on-demand.patch"
NEWEST_FIRMWARE = 0x14420000
SDK = CACHE / f"ps5-payload-sdk-v0.50-{SDK_COMMIT[:7]}"
PS5LOG = CACHE / "ps5log-1ae1f918"
PS5LOG_URL = (
    "https://raw.githubusercontent.com/mpereiraesaa/ps5-agc-gears/"
    "1ae1f9182abd2770c131b97419034fb85173c2dc/native/ps5log/ps5log.h"
)
PS5LOG_SHA256 = "394af67d0f8b60b3335deb53396e52855ea2daa50ca914a456ea7663f48900c6"
PROTOCOL_SHA256 = "bb02c4aa814eaba7a7a423a31b29ff41f786212c2953678cf29434e85fa0f869"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download(url, path, expected):
    if path.is_file() and digest(path) == expected:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".download")
    request = urllib.request.Request(url, headers={"User-Agent": "ps5-native-app-boilerplate"})
    with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as output:
        shutil.copyfileobj(response, output)
    actual = digest(temporary)
    if actual != expected:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"{url}: SHA-256 {actual}, expected {expected}")
    temporary.replace(path)


def fetch_commit(url, commit, destination):
    """Check out one pinned commit; git verifies the contents against its hash."""
    subprocess.run(["git", "init", "-q"], cwd=destination, check=True)
    subprocess.run(["git", "remote", "add", "origin", url], cwd=destination, check=True)
    subprocess.run(["git", "fetch", "-q", "--depth", "1", "origin", commit],
                   cwd=destination, check=True)
    subprocess.run(["git", "-c", "advice.detachedHead=false", "checkout", "-q", "--detach",
                    commit], cwd=destination, check=True)


def fetch_lapy():
    if LAPY.exists():
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=LAPY, text=True).strip()
        if head != LAPY_COMMIT:
            raise RuntimeError(f"{LAPY} is at {head}, expected {LAPY_COMMIT}")
        if subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=LAPY,
            text=True,
        ):
            raise RuntimeError(f"{LAPY} has local changes; refusing to build privileged code")
        return
    CACHE.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="lapy-git-", dir=CACHE))
    try:
        fetch_commit(LAPY_URL, LAPY_COMMIT, staging)
        staging.rename(LAPY)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def build_crt(output):
    """Build crt1.o from the pinned SDK commit, which knows newer firmware."""
    clang = os.environ.get("PS5_CLANG", "clang")
    linker = next((name for name in ("ld.lld-18", "ld.lld") if shutil.which(name)), None)
    if not shutil.which(clang) or not linker:
        raise RuntimeError("clang and ld.lld are required to build the SDK startup code")
    source = Path(tempfile.mkdtemp(prefix="lapy-sdk-git-", dir=CACHE))
    try:
        fetch_commit(SDK_GIT_URL, SDK_COMMIT, source)
        subprocess.run(["git", "apply", str(SDK_PATCH)], cwd=source, check=True)
        subprocess.run(["make", "-C", "crt", "crt1.o", f"CC={clang}", f"LD={linker}"],
                       cwd=source, check=True)
        shutil.copyfile(source / "crt/crt1.o", output)
    finally:
        shutil.rmtree(source)


def fetch_sdk():
    stamp = SDK / ".source-version"
    version = f"{SDK_SHA256} {SDK_COMMIT} {digest(SDK_PATCH)}"
    if (SDK / "bin/prospero-clang").is_file() and stamp.is_file() and \
            stamp.read_text().strip() == version:
        return
    if SDK.exists():
        raise RuntimeError(f"{SDK} is incomplete or does not match the pinned sources")
    archive = CACHE / "ps5-payload-sdk-v0.50.zip"
    download(SDK_URL, archive, SDK_SHA256)
    staging = Path(tempfile.mkdtemp(prefix="lapy-sdk-", dir=CACHE))
    try:
        with zipfile.ZipFile(archive) as source:
            for member in source.infolist():
                parts = Path(member.filename).parts
                if not parts or parts[0] != "ps5-payload-sdk" or ".." in parts:
                    raise RuntimeError(f"unexpected SDK archive path: {member.filename}")
                relative = parts[1:]
                if not relative:
                    continue
                target = staging.joinpath(*relative)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(member) as input_file, target.open("wb") as output:
                    shutil.copyfileobj(input_file, output)
                mode = member.external_attr >> 16
                if mode:
                    target.chmod(mode)
        build_crt(staging / "target/lib/crt1.o")
        (staging / ".source-version").write_text(version + "\n")
        staging.rename(SDK)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def fetch_ps5log():
    header = PS5LOG / "ps5log.h"
    download(PS5LOG_URL, header, PS5LOG_SHA256)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("title")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"PPSA[0-9]{5}", args.title):
        parser.error("title must use PPSA followed by five digits")

    fetch_lapy()
    fetch_sdk()
    fetch_ps5log()
    environment = os.environ.copy()
    environment.update(PS5_PAYLOAD_SDK=str(SDK), LOGGING_CLIENT=str(PS5LOG))
    subprocess.run(["make", "owned-helper", f"TARGET_TITLE={args.title}"], cwd=LAPY,
                   env=environment, check=True)

    source = LAPY / f"build/owned_root_helper-{args.title}"
    elf = source / "lapy.elf"
    manifest_path = source / "lapy-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    expected = {
        "schema": "lapy-owned-build/1",
        "target_title": args.title,
        "mode": "elf-helper",
        "max_requests": 1,
        "service": False,
        "require_client_result": False,
        "console_validated": False,
    }
    for key, value in expected.items():
        if manifest.get(key) != value:
            raise RuntimeError(f"Lapy manifest {key}: {manifest.get(key)!r}, expected {value!r}")
    if manifest.get("features") != ["root_layout_probe_retry"]:
        raise RuntimeError("Lapy helper lacks the required root-layout retry feature")
    if manifest.get("elf_sha256") != digest(elf):
        raise RuntimeError("Lapy helper differs from its generated manifest")
    if manifest.get("protocol_sha256") != PROTOCOL_SHA256:
        raise RuntimeError("Lapy helper protocol differs from the pinned upstream protocol")
    if elf.read_bytes()[:6] != b"\x7fELF\x02\x01":
        raise RuntimeError("Lapy helper is not a little-endian ELF64")
    # The startup code compares the console's firmware with 32-bit constants.
    if struct.pack("<I", NEWEST_FIRMWARE) not in elf.read_bytes():
        raise RuntimeError(f"Lapy helper does not know firmware {NEWEST_FIRMWARE:#x}")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(elf, output / "lapy.elf")
    shutil.copy2(manifest_path, output / "lapy-manifest.json")
    shutil.copy2(LAPY / "LICENSE", output / "Lapy-MIT.txt")
    print(f"Lapy helper verified: {manifest['build_id']} {manifest['elf_sha256']}")


if __name__ == "__main__":
    main()
