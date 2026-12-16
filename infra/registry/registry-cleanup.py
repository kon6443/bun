#!/usr/bin/env python3
"""레지스트리의 오래된 태그를 지우고 가비지 컬렉션을 돌린다.

레포마다 최근 KEEP개 태그와 Swarm 서비스가 쓰는 태그(현재·직전 spec)만 남긴다.
기본은 모의 실행이다 — 실제로 지우려면 --apply 를 준다. 레지스트리가 도는 매니저 노드에서 root로 실행한다.

왜 레지스트리를 멈추는가: 설정이 blobdescriptor inmemory 캐시를 쓴다. 켜 둔 채 blob을 지우면 레지스트리가
지워진 레이어를 아직 있다고 답해, 다음 push가 업로드를 건너뛰고 깨진 이미지가 올라간다.
멈춘 동안(수십 초) 서비스는 그대로 돌고 push/pull만 실패한다.

강제 종료(SIGKILL·재부팅)로 레지스트리가 꺼진 채 남으면 `docker rm -f registry-cleanup-gc`로 GC를 먼저 없애고
`docker service scale infra_registry=1`로 켠다(GC가 도는 중에 켜면 이미지가 깨진다).
끝내지 못한 정리는 PENDING 표식이 남아 다음 실행이 이어서 한다.
"""

import argparse
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time

MANIFEST_MAX_BYTES = 4 * 1024 * 1024  # 레지스트리가 받는 manifest 상한
GC_CONTAINER = "registry-cleanup-gc"
LOCK = "/var/lock/registry-cleanup.lock"
PENDING = "/var/lib/registry-cleanup.pending"


def run(*cmd, timeout=120):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=timeout).stdout


def log(message):
    print(f"{time.strftime('%F %T')} {message}", flush=True)


class Store:
    """레지스트리 filesystem 드라이버의 디렉터리 구조를 읽는다."""

    def __init__(self, data_dir):
        self.root = os.path.join(data_dir, "docker/registry/v2")
        self.repo_root = os.path.join(self.root, "repositories")
        if not os.path.isdir(self.repo_root):
            raise RuntimeError(f"레지스트리 데이터가 아니다: {data_dir}")

    def repos(self):
        found = []
        for path, dirs, _ in os.walk(self.repo_root):
            if "_manifests" in dirs:
                found.append(os.path.relpath(path, self.repo_root))
            dirs[:] = [d for d in dirs if not d.startswith("_")]
        return sorted(found)

    def tags_dir(self, repo):
        return os.path.join(self.repo_root, repo, "_manifests/tags")

    def tags(self, repo):
        """{태그: (push 시각, digest)}, [링크가 없는 태그 — 지우다 끊긴 잔해]"""
        result, broken = {}, []
        if not os.path.isdir(self.tags_dir(repo)):
            return result, broken
        for tag in os.listdir(self.tags_dir(repo)):
            link = os.path.join(self.tags_dir(repo), tag, "current/link")
            try:
                with open(link) as f:
                    result[tag] = (os.path.getmtime(link), f.read().strip())
            except FileNotFoundError:
                broken.append(tag)
        return result, broken

    def blob_path(self, digest):
        algorithm, value = digest.split(":", 1)
        return os.path.join(self.root, "blobs", algorithm, value[:2], value, "data")

    def blobs_of(self, digest, seen=None):
        """manifest(멀티아치 index 포함)가 가리키는 blob 전부. 저장소에 실제로 있는 것만."""
        seen = set() if seen is None else seen
        path = self.blob_path(digest)
        if digest in seen or not os.path.exists(path):
            return seen
        seen.add(digest)
        if os.path.getsize(path) > MANIFEST_MAX_BYTES:
            return seen
        with open(path, "rb") as f:
            manifest = json.load(f)
        for child in manifest.get("manifests", []):
            self.blobs_of(child["digest"], seen)
        for item in [manifest.get("config"), *manifest.get("layers", [])]:
            if item and os.path.exists(self.blob_path(item["digest"])):
                seen.add(item["digest"])
        return seen

    def size_mb(self):
        total = 0
        for path, _, files in os.walk(os.path.join(self.root, "blobs")):
            total += sum(os.path.getsize(os.path.join(path, name)) for name in files)
        return total // (1024 * 1024)


def images_in_use(repos):
    """{레포: {태그}}, {레포: {현재 spec의 digest}} — 조회가 실패하면 예외로 중단한다(빈 결과로 지우지 않는다)."""
    tags, digests = {}, {}
    ids = run("docker", "service", "ls", "-q").split()
    if not ids:
        raise RuntimeError("Swarm 서비스가 하나도 조회되지 않는다")
    for service in json.loads(run("docker", "service", "inspect", *ids)):
        for spec, is_current in ((service["Spec"], True), (service.get("PreviousSpec"), False)):
            container = ((spec or {}).get("TaskTemplate") or {}).get("ContainerSpec")
            if not container:
                continue
            name, _, digest = container["Image"].partition("@")
            repo_path, separator, tag = name.rpartition(":")
            if not separator or "/" in tag:
                repo_path, tag = name, "latest"
            # 앞의 레지스트리 주소를 떼고 이 레지스트리에 있는 레포인지 본다
            repo = next((c for c in (repo_path, repo_path.split("/", 1)[-1]) if c in repos), None)
            if repo is None:
                continue
            tags.setdefault(repo, set()).add(tag)
            if is_current and digest:
                digests.setdefault(repo, set()).add(digest)
    return tags, digests


def make_plan(store, keep_count, drop_repos):
    """{레포: (남길 태그 목록, 지울 태그 목록)}, 남길 blob 집합"""
    repos = store.repos()
    used_tags, used_digests = images_in_use(repos)
    plan, keep_blobs = {}, set()
    for repo in drop_repos:
        if repo not in repos:
            log(f"없는 레포라 건너뛴다: {repo}")
        if repo in used_tags:
            raise RuntimeError(f"서비스가 쓰는 레포는 지울 수 없다: {repo}")
    for repo in repos:
        tags, broken = store.tags(repo)
        newest_first = sorted(tags, key=lambda tag: tags[tag][0], reverse=True)
        if repo in drop_repos:
            plan[repo] = ([], newest_first + broken)
            continue
        keep = set(newest_first[:keep_count]) | (used_tags.get(repo, set()) & set(tags))
        kept_digests = {tags[tag][1] for tag in keep}
        # GC는 태그 없는 manifest를 지운다. 실행 중인 digest가 남길 태그에 없으면 그 이미지를 잃는다
        orphaned = used_digests.get(repo, set()) - kept_digests
        if orphaned:
            raise RuntimeError(f"{repo}: 실행 중인 이미지가 어떤 태그에도 없다 — 다시 배포한 뒤 실행한다: {sorted(orphaned)}")
        for digest in kept_digests:
            store.blobs_of(digest, keep_blobs)
        plan[repo] = ([t for t in newest_first if t in keep], [t for t in newest_first if t not in keep] + broken)
    return plan, keep_blobs


def interrupted(signum, _frame):
    raise RuntimeError(f"신호 {signum}로 중단됐다")


def registry_containers(service):
    return run("docker", "ps", "-q", "--filter", f"label=com.docker.swarm.service.name={service}").split()


def wait_for(condition, seconds, what):
    deadline = time.time() + seconds
    while not condition():
        if time.time() > deadline:
            raise RuntimeError(f"{seconds}초 안에 {what}")
        time.sleep(1)


def scale(service, replicas):
    run("docker", "service", "scale", "--detach", f"{service}={replicas}")


def gc_command(service_spec, data_dir):
    """서비스와 같은 이미지·설정으로 GC를 돌리는 1회용 컨테이너 명령."""
    container = service_spec["TaskTemplate"]["ContainerSpec"]
    config_target = container["Args"][-1] if container.get("Args") else "/etc/distribution/config.yml"
    sources = {m["Target"]: m["Source"] for m in container["Mounts"]}
    data_target = next((t for t, source in sources.items() if os.path.realpath(source) == data_dir), None)
    if config_target not in sources or data_target is None:
        raise RuntimeError("서비스의 설정·데이터 마운트가 --data-dir과 맞지 않는다")
    return [
        "docker", "run", "--rm", "--name", GC_CONTAINER, "--network", "none", "--pull", "never",
        "-v", f"{sources[config_target]}:{config_target}:ro", "-v", f"{data_dir}:{data_target}",
        container["Image"], "garbage-collect", "--delete-untagged", config_target,
    ]


def stop_gc():
    """docker CLI가 죽어도 컨테이너는 계속 돈다 — 레지스트리를 켜기 전에 반드시 없앤다."""
    subprocess.run(["docker", "rm", "-f", GC_CONTAINER], capture_output=True, timeout=60)
    if run("docker", "ps", "-aq", "--filter", f"name=^{GC_CONTAINER}$").strip():
        raise RuntimeError("GC 컨테이너를 멈추지 못했다 — 멈춘 뒤 레지스트리를 켜야 한다")


def retry(action, attempts=6, delay=10):
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            if attempt == attempts:
                raise
            log(f"재시도 {attempt}/{attempts}: {error!r}")
            time.sleep(delay)


def answers_unauthorized(service):
    """레지스트리가 떠서 인증을 요구하는지(/v2/ 무인증 401) 컨테이너 안에서 확인한다."""
    try:
        containers = registry_containers(service)
        if len(containers) != 1:
            return False
        probe = ["docker", "exec", containers[0], "wget", "-S", "-O", "/dev/null", "http://127.0.0.1:5000/v2/"]
        return " 401 " in subprocess.run(probe, capture_output=True, text=True, timeout=30).stderr
    except (OSError, subprocess.SubprocessError):
        return False  # 일시적인 docker 오류 — wait_for가 다시 묻는다


def start_registry(service):
    retry(stop_gc)
    was_started = bool(retry(lambda: registry_containers(service)))
    retry(lambda: scale(service, 1))
    if was_started:
        # 정리 도중 배포 등으로 켜졌다 — 지운 blob을 캐시에 들고 있으므로 새로 띄운다
        retry(lambda: run("docker", "service", "update", "--force", "--detach", service))
        time.sleep(10)
    wait_for(lambda: answers_unauthorized(service), 120, "레지스트리가 정상으로 다시 뜨지 않았다")
    if was_started:
        raise RuntimeError("정리 도중 레지스트리가 켜졌다 — 그 사이 push한 이미지가 있으면 다시 배포한다")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service", default="infra_registry")
    parser.add_argument("--data-dir", required=True, help="호스트의 레지스트리 데이터 디렉터리(서비스 마운트와 같은 경로)")
    parser.add_argument("--keep", type=int, default=10, help="레포마다 남길 최근 태그 수")
    parser.add_argument("--drop-repo", action="append", default=[], help="통째로 지울 레포(1회성)")
    parser.add_argument("--apply", action="store_true", help="실제로 지운다")
    args = parser.parse_args()
    if args.keep < 1:
        parser.error("--keep 은 1 이상이어야 한다")

    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("이미 실행 중이다")

    data_dir = os.path.realpath(args.data_dir)
    store = Store(data_dir)
    plan, _ = make_plan(store, args.keep, args.drop_repo)
    for repo, (keep, drop) in plan.items():
        log(f"{repo}: 남김 {len(keep)} 지움 {len(drop)}")
        if not args.apply:
            log(f"  남김: {' '.join(keep)}")
            log(f"  지움: {' '.join(drop)}")
    if not args.apply:
        log("모의 실행이다. 지우려면 --apply")
        return
    unfinished = os.path.exists(PENDING)
    nothing_to_drop = not any(drop for _, drop in plan.values()) and not any(repo in plan for repo in args.drop_repo)
    if nothing_to_drop and not unfinished:
        log("지울 태그가 없다")
        return

    service = json.loads(run("docker", "service", "inspect", args.service))[0]
    command = gc_command(service["Spec"], data_dir)
    running = len(registry_containers(args.service))
    if running != 1 and not unfinished:
        raise RuntimeError("레지스트리가 이 노드에서 1개로 돌고 있지 않다 — 상태를 먼저 확인한다")

    before = store.size_mb()
    # 중간에 종료 신호를 받아도 finally로 레지스트리를 다시 띄운다
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, interrupted)
    open(PENDING, "w").close()
    try:
        stop_gc()
        scale(args.service, 0)
        wait_for(lambda: not registry_containers(args.service), 60, "레지스트리가 멈추지 않았다")
        # 계획과 정지 사이에 push·배포가 있었을 수 있어 멈춘 뒤 다시 계산한다
        plan, keep_blobs = make_plan(store, args.keep, args.drop_repo)
        for repo, (_, drop) in plan.items():
            for tag in drop:
                shutil.rmtree(os.path.join(store.tags_dir(repo), tag))
            if repo in args.drop_repo:
                shutil.rmtree(os.path.join(store.repo_root, repo))
        run(*command, timeout=1800)
        lost = [d for d in keep_blobs if not os.path.exists(store.blob_path(d))]
        if lost:
            raise RuntimeError(f"남겨야 할 blob {len(lost)}개가 사라졌다 — 해당 이미지를 다시 빌드·push 해야 한다: {lost[:5]}")
    finally:
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(signum, signal.SIG_IGN)
        start_registry(args.service)
    os.remove(PENDING)
    log(f"완료: {before}MB → {store.size_mb()}MB, 지운 태그 {sum(len(d) for _, d in plan.values())}개")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        # finally에서 다시 실패하면 앞선 원인이 가려지므로 이어서 모두 남긴다
        while error is not None:
            log(f"실패: {error!r} {getattr(error, 'stderr', '') or ''}")
            error = error.__context__
        sys.exit(1)
