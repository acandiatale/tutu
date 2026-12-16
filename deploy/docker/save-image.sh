#!/usr/bin/env bash
# sbmig 의 두 이미지(웹 이미지, 빌드 이미지)를 같은 체크아웃에서 같은 인자로 만들어 각각 tar 로 저장한다.
# 이미지 레지스트리가 없는 클러스터용이다(deploy/README.md §1.1). 인프라팀이 두 tar 를 파드가 뜰 수 있는 레지스트리에 올린다.
# 회사(2026-11-09)는 `docker load -i` 다음 `docker tag` 와 `docker push` 를 하고, 매니페스트의 image: 에 그 전체 이름을 쓴다.
# 웹 이미지는 40 의 agent 와 db 컨테이너가 쓰고, 빌드 이미지는 80 과 81 의 Job 이 쓴다.
# 레지스트리가 없으면 노드마다 두 tar 를 적재하고 매니페스트를 `sbmig-web:<tag>`, `sbmig-build:<tag>` 와 imagePullPolicy Never 로 바꾼다(README §1.1).
#   사용:  deploy/docker/save-image.sh <tag> [docker build 추가 인자…]     (sbmig 체크아웃 루트에서; 회사 레포는 src/migration-agent/ 에서)
#          예) deploy/docker/save-image.sh 2026-11-06 --build-arg PIP_INDEX_URL=https://nexus.company/repository/pypi/simple
#          회사 이미지는 --build-arg REQUIRE_CONFIG=artifacts.yml 을 붙인다. config/artifacts.yml 이 없으면 회사 설정 없는 이미지가 나오는 대신 빌드가 멈춘다.
#          추가 인자는 두 이미지에 똑같이 준다.
#   결과:  out/images/sbmig-web-<tag>.tar, sbmig-build-<tag>.tar 와 각각의 .sha256 (SBMIG_IMAGE_OUT 으로 폴더 변경), 그리고 적재 명령.
#   두 이미지의 sbmig 버전(sbmig_version)이 다르면 저장하지 않고 멈춘다. 다르면 빌드 파드가 실행을 거부한다.
#   항상 linux/amd64 로 만든다. 노드가 amd64 다(Apple silicon / arm64 PC 에서 만든 arm64 이미지는 노드에서 exec format error).
#   buildx 가 있으면 --provenance=false --sbom=false 를 준다. attestation 이 붙은 인덱스는 `ctr images import` 가 거부할 수 있다.
#   노드에 직접 적재할 때 태그는 tar 마다 새로 쓴다(latest 금지). imagePullPolicy Never / IfNotPresent 는 노드에 있는 그 태그를 그대로 쓰므로 같은 태그를 다시 올려도 도는 파드는 옛 이미지다.
#   레지스트리에 올리는 경우 매니페스트는 Always 라 같은 태그로 다시 올려도 반영된다.
set -euo pipefail
TAG="${1:?사용: $0 <tag> [docker build 인자…]  — 태그는 tar 마다 새로(latest 금지)}"
shift
case "$TAG" in latest|LATEST) echo "ERROR: 'latest' 태그는 쓰지 않는다(README §1 — 노드에 남은 옛 이미지가 그대로 돈다)" >&2; exit 2;; esac
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${SBMIG_IMAGE_OUT:-$ROOT/out/images}"
mkdir -p "$OUT"
PROV=()
docker buildx version >/dev/null 2>&1 && PROV=(--provenance=false --sbom=false)
VERSION_CMD=(python -c "from sbmig.web.contract import sbmig_version; print(sbmig_version())")
VERSION_web=""
VERSION_build=""
for KIND in web build; do
    IMG="sbmig-$KIND:$TAG"
    echo "build: $IMG (linux/amd64) from $ROOT with deploy/docker/Dockerfile.$KIND"
    docker build --platform linux/amd64 ${PROV[@]+"${PROV[@]}"} -f "$ROOT/deploy/docker/Dockerfile.$KIND" -t "$IMG" "$@" "$ROOT"
    docker run --rm --platform linux/amd64 "$IMG" python -m sbmig.cli --help >/dev/null && echo "check: $IMG python -m sbmig.cli --help ok"
    v="$(docker run --rm --platform linux/amd64 "$IMG" "${VERSION_CMD[@]}")"
    if [ "$KIND" = web ]; then VERSION_web="$v"; else VERSION_build="$v"; fi
    echo "check: $IMG sbmig_version $v"
done
if [ -z "$VERSION_web" ] || [ "$VERSION_web" != "$VERSION_build" ]; then
    echo "ERROR: the web image and the build image hold different builds of sbmig ($VERSION_web / $VERSION_build); nothing was saved. Build both from the same checkout with the same arguments." >&2
    exit 1
fi
for KIND in web build; do
    IMG="sbmig-$KIND:$TAG"
    TAR="sbmig-$KIND-$TAG.tar"
    echo "save: $OUT/$TAR"
    docker save -o "$OUT/$TAR" "$IMG"
    ( cd "$OUT" && { command -v sha256sum >/dev/null 2>&1 && sha256sum "$TAR" || shasum -a 256 "$TAR"; } > "$TAR.sha256" )
    ls -lh "$OUT/$TAR" | awk '{print "size:", $5}'
    cat "$OUT/$TAR.sha256"
done
cat <<EOF

레지스트리가 있으면(회사, 2026-11-09): 아래 줄 뒤 매니페스트의 image: 를 그 전체 이름으로 바꾼다.
웹 이미지는 deploy/k8s/40-deployment.yaml 의 agent 와 db 두 곳, 빌드 이미지는 80-build-job.template.yaml 과 81-web-job.template.yaml 이다.
  docker load -i sbmig-web-$TAG.tar
  docker tag sbmig-web:$TAG <registry>/<project>/sbmig-web:$TAG
  docker push <registry>/<project>/sbmig-web:$TAG
  docker load -i sbmig-build-$TAG.tar
  docker tag sbmig-build:$TAG <registry>/<project>/sbmig-build:$TAG
  docker push <registry>/<project>/sbmig-build:$TAG
레지스트리가 없으면(README §1.1): 인프라팀이 노드마다(웹 파드와 Job 파드가 뜰 수 있는 모든 노드) 두 tar 를 런타임에 맞는 줄로 적재하고,
매니페스트의 image: 를 sbmig-web:$TAG 와 sbmig-build:$TAG 로, imagePullPolicy 를 Never 로 바꿔 kubectl apply.
  containerd : sudo ctr -n k8s.io images import sbmig-web-$TAG.tar && sudo ctr -n k8s.io images import sbmig-build-$TAG.tar     확인: sudo crictl images | grep sbmig
  k3s / RKE2 : sudo k3s ctr images import sbmig-web-$TAG.tar && sudo k3s ctr images import sbmig-build-$TAG.tar
  docker     : docker load -i sbmig-web-$TAG.tar && docker load -i sbmig-build-$TAG.tar
EOF
