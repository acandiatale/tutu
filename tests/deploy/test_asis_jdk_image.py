"""The build image carries Amazon Corretto 8 beside Corretto 21 for the builds of the project as uploaded (v2.1z-dc).

The image is not built here; Dockerfile.build is read as text the way test_v21zcg_image_jdk.py reads it. The version and
the checksums were read from the corretto/corretto-8 release page and computed from the two downloaded packages."""
from __future__ import annotations

import re

from tests.deploy.test_v21zcg_image_jdk import CORRETTO_HOME, _after_from, _instructions, _steps

CORRETTO8_ARGS = {
    "CORRETTO8_VERSION": "8.514.01.1",
    "CORRETTO8_SHA256_AMD64": "c56ec16fffb9d32a2d6fd9976ca340e77fd64151fec84a6c5c75e20453f12aaa",
    "CORRETTO8_SHA256_ARM64": "bf9144e11f27128c69a45501f40a581ea6848f3fd8ed0c083d4fd10f9bf2973e",
}
CORRETTO8_HOME = "/usr/lib/jvm/java-1.8.0-amazon-corretto"


def _jdk8_run() -> str:
    runs = [ln for ln in _after_from() if ln.startswith("RUN ") and "java-1.8.0-amazon-corretto-jdk" in ln]
    assert len(runs) == 1, runs
    return runs[0]


def test_the_corretto8_arguments_are_pinned_once():
    args = {}
    for ln in _after_from():
        m = re.match(r"ARG (CORRETTO8_\w+)=(.*)$", ln)
        if m:
            assert m.group(1) not in args, f"{m.group(1)} declared twice"
            args[m.group(1)] = m.group(2).strip()
    assert args == CORRETTO8_ARGS
    text = "\n".join(_instructions())
    assert text.count(CORRETTO8_ARGS["CORRETTO8_VERSION"]) == 1


def test_the_same_base_url_and_tls_switch_as_corretto21():
    run = _jdk8_run()
    curl = next(s for s in _steps(run) if s.startswith("curl "))
    assert '"${CORRETTO_BASE_URL%/}/${CORRETTO8_VERSION}/$deb"' in curl and "$tls_opt" in curl
    assert 'if [ "$CORRETTO_TLS_VERIFY" = "0" ]; then tls_opt="--insecure"; fi' in run
    # Corretto 8 names its deb after the version without its last part (8.514.01.1 -> 8.514.01-1)
    assert 'deb="java-1.8.0-amazon-corretto-jdk_${CORRETTO8_VERSION%.*}-1_${arch}.deb"' in run


def test_checksum_before_install_and_java_stays_corretto21():
    steps = _steps(_jdk8_run())

    def first(pred) -> int:
        return next(i for i, s in enumerate(steps) if pred(s))

    download = first(lambda s: s.startswith("curl "))
    compare = first(lambda s: '"$sha_got" != "$sha_want"' in s)
    install = first(lambda s: s.startswith("apt-get install") and '"/tmp/$deb"' in s)
    pin = first(lambda s: s.startswith("for tool in") and "update-alternatives --set" in s)
    java21 = first(lambda s: "grep -qF \"$CORRETTO_VERSION\"" in s)
    link = first(lambda s: s == f"ln -s {CORRETTO8_HOME} /opt/java8")
    javac8 = first(lambda s: "grep -q '^javac 1\\.8\\.'" in s)
    assert download < compare < install < pin < java21 < link < javac8
    assert f"{CORRETTO_HOME}/bin/$tool" in steps[pin]
    run = _jdk8_run()
    assert "amd64) sha_arg=CORRETTO8_SHA256_AMD64; sha_want=\"$CORRETTO8_SHA256_AMD64\"" in run
    assert "arm64) sha_arg=CORRETTO8_SHA256_ARM64; sha_want=\"$CORRETTO8_SHA256_ARM64\"" in run
    for msg in re.findall(r'echo "ERROR: .*?>&2', run):
        assert not re.search(r"[ㄱ-힝]", msg), msg


def test_java_home_stays_java21_and_java8_home_points_at_opt_java8():
    env = " ".join(ln for ln in _after_from() if ln.startswith("ENV "))
    assert "JAVA_HOME=/opt/java21" in env and "JAVA21_HOME=/opt/java21" in env and "JAVA8_HOME=/opt/java8" in env
    ins = _after_from()
    i8 = next(i for i, ln in enumerate(ins) if "java-1.8.0-amazon-corretto-jdk" in ln)
    i21 = next(i for i, ln in enumerate(ins) if "java-21-amazon-corretto-jdk" in ln)
    assert i21 < i8                       # the Corretto 21 layer and its checks come first, unchanged
