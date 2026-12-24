# Deploy

## 현재 아키텍처 (Docker Swarm, 2026-04-18~)

### 스택 구성

| 스택 | 서비스 | Replicas | 배치 노드 | 내부 DNS |
|------|--------|:---:|---------|---------|
| `infra` | `infra_caddy` | 1 | fs-01 | `infra_caddy:80/443` (host 모드) |
| `infra` | `infra_redis` | 1 | fs-01 (Manager) | `infra_redis:6379` |
| `infra` | `infra_registry` | 1 | fs-02 | `infra_registry:5000` (영속 bind mount · 외부 포트 비공개 — 도메인 `/v2/*` → Caddy 경유만) |
| `prod_nest` | `prod_nest_app` | 3 | fs-01 | `prod_nest_app:3500` |
| `prod_next` | `prod_next_app` | 4 | fs-01 | `prod_next_app:3000` |

### 노드

| 노드 | 역할 | 스펙 | 라벨 |
|------|------|------|------|
| fs-01 | Manager (Reachable), 앱 배치 | ARM64, 2 OCPU / 12GB (2026-10 4 OCPU / 24GB에서 축소) | `infra_caddy`, `infra_redis`, `prod_nest`, `prod_next` |
| fs-02 | Manager (Reachable), 레지스트리 | AMD64, 1 OCPU / 1GB | `infra_registry` |
| fs-03 | Manager (Leader), 모니터링 예약 | AMD64, 1 OCPU / 1GB | (모니터링 도입 시 추가) |

## CI/CD

### 앱 배포 (bun / next-bun 각 레포)
- `main` push → GitHub Actions 자동 실행
- 이미지 빌드 & push: `prod_nest:{short_sha}` / `prod_next:{short_sha}` (git SHA 7자)
- `infra/docker-stack.app.yml` → 서버 `/home/ubuntu/desktop/deploy/infra/prod_nest.yml` 또는 `prod_next.yml`로 rsync
- `docker stack deploy --detach=false -c prod_nest.yml prod_nest` (converge 대기 포함)
- 스택 반영 단계는 재사용 워크플로(`deploy-prod-nest.yml` / `deploy-prod-next.yml`)로 분리돼 있고, 아래 수동 롤백도 같은 경로를 쓴다

### 수동 롤백 (이미지 태그 지정)
- Actions 탭 → `Rollback prod_nest (image tag)`(bun) / `rollback-prod-next.yml`(next-bun) → **main**에서 Run workflow → `image_tag`에 되돌릴 태그(SHA 7자) 입력
- 빌드·검증 없이 레지스트리의 기존 이미지로 스택만 다시 반영한다. 태그 형식·main 여부·레지스트리 존재를 먼저 확인한다
- `image_tag`는 **main에 배포됐던 커밋의 SHA**를 쓴다 — 검증에 실패한 커밋의 이미지도 레지스트리에 남아 있어 존재 확인을 통과한다
- 배포와 같은 concurrency 그룹이라 동시에 돌지 않고, 진행 중인 것은 끊지 않는다. 단 **대기는 1개뿐**이라 나중 실행이 대기 중이던 것을 취소한다 — 롤백 뒤 실행 결과가 cancelled인지 확인하고, 다시 실행하기 전에 **그 사이 배포된 SHA를 먼저 확인**한다(새 배포를 되돌리지 않게)
- ⚠️ **사이에 DB 마이그레이션이 있었던 배포 이전으로는 쓰지 않는다** — 코드와 스키마가 어긋난다. 그때는 revert 커밋으로 배포한다
- 스택 YAML은 실행 시점 main의 `infra/docker-stack.app.yml`이다. 현재 배포 중인 태그를 넣으면 경로 점검용으로 쓸 수 있다 — "업데이트 없음"으로 끝날 것으로 보지만 미검증이고, 같은 이미지로 롤링 재시작(start-first, 무중단)이 일어날 수도 있다

### 인프라 배포 (bun 레포 `infra/docker-stack.yml`)
- `infra/docker-stack.yml` 변경 시 `.github/workflows/deploy-infra.yml` 자동 실행
- 또는 Actions 탭 → `Deploy Infra Stack` → Run workflow 수동 트리거

### Caddyfile
- 서버 직접 관리 (`/home/ubuntu/desktop/deploy/infra/caddy/config/Caddyfile`)
- 공개 레포 보안 정책으로 **Git 커밋 안 함** (도메인/IP 노출 방지)
- Caddy `--watch` 옵션으로 자동 reload
- 수정 절차: 백업(config 디렉토리 밖) → `Caddyfile.new` 작성 → `docker exec <caddy> caddy validate --config /config/Caddyfile.new --adapter caddyfile` → `mv`로 교체 → reload 로그 확인
- HSTS는 Caddy가 사이트 루트에 `header ?Strict-Transport-Security` 로 붙인다(`?` — 백엔드 helmet 값이 있으면 그대로 둔다)
- Caddy 이미지는 `infra/docker-stack.yml`에서 버전 고정(`caddy:2.11.x`) — 올릴 때 릴리스 노트의 breaking changes를 Caddyfile과 대조하고 새 이미지로 validate부터

### 레지스트리 (`infra_registry`)
- 이미지 `registry:3.x`(distribution v3) 태그 고정 — 설정은 **`/etc/distribution/config.yml`** 에 마운트한다. v3 이미지는 CMD 인자로 이 경로를 넘기고 인자가 `REGISTRY_CONFIGURATION_PATH`보다 우선한다 — 옛 경로(`/etc/docker/registry/config.yml`)에 두면 인증 없는 기본 설정으로 뜬다(실측)
- 외부 포트를 공개하지 않는다 — push/pull은 모두 도메인 `/v2/*` → Caddy(TLS) → overlay `infra_registry:5000`
- 계정은 htpasswd(bcrypt) 1개. 자격증명이 있는 곳 — **교체할 때 셋 다 바꾼다**(하나라도 빠지면 배포가 실패한다):
  1. fs-02 `/home/ubuntu/desktop/deploy/sys/registry/auth/htpasswd` → `docker service update --force infra_registry`로 재시작
  2. 노드의 `ubuntu` docker 로그인(`~/.docker/config.json`) — 배포는 `DEPLOY_SERVER`(레포별 시크릿) 노드에서 `--with-registry-auth`로 그 노드에 저장된 로그인을 쓴다. 어느 노드인지가 레포마다 시크릿이라 **세 노드 모두** `docker login <도메인> -u <계정> --password-stdin`
  3. 레지스트리를 쓰는 모든 레포(이 레포·`next-bun`·그 밖의 레포)의 GitHub **environment** secret `REGISTRY_PASSWORD`(`prod`/`PROD`) — 값 끝에 개행을 넣지 않는다(워크플로가 `echo … | docker login --password-stdin`)
  - 확인: 도메인 `/v2/_catalog`가 새 자격증명 200·없음 401, 이후 각 레포 배포 재실행
- 롤백: registry 블록 **전체**(이미지 + 설정 마운트 경로)를 함께 되돌린다 — `git revert` 또는 `docker service rollback infra_registry`(직전 spec 통째 복원). 이미지 태그만 `registry:2`로 바꾸면 v2 CMD 경로(`/etc/docker/registry/config.yml`)와 마운트가 어긋나 **인증 없는 레지스트리가 도메인 `/v2/*`로 열린다**. registry엔 healthcheck가 없어 deploy-infra의 completed 판정으로 이 상태를 못 잡는다
- 배포·롤백 직후 반드시 확인: 도메인 `/v2/_catalog` **무인증 401**
- 정리: `infra/registry/registry-cleanup.py` — 레포마다 최근 10개 태그와 서비스가 쓰는 태그(현재·직전 spec)만 남기고 지운 뒤 GC를 돌린다
  - 실행: fs-02 root crontab, 매주 일요일 04:00(KST). 서버 사본은 자동 배포되지 않는다 — 스크립트를 고치면 서버의 `/usr/local/sbin/registry-cleanup.py`도 바꾼다. 로그는 `/var/log/registry-cleanup.log`
  - 도는 동안(수십 초) 레지스트리가 멈춰 배포가 실패할 수 있다 → 배포를 다시 실행한다. 서비스는 영향이 없다
  - 지운 태그로는 롤백(수동 배포 `image_tag`)할 수 없다 — 그 커밋을 다시 빌드한다
  - 레지스트리를 켠 채 GC를 돌리지 않는다 — inmemory 캐시 때문에 다음 push가 깨진 이미지를 올린다
  - 레지스트리가 꺼진 채 남았으면: `docker rm -f registry-cleanup-gc` → `docker service scale infra_registry=1`
  - 지울 목록만 보려면 `--apply` 없이 실행한다

## 레플리카 확장

각 레포의 `infra/docker-stack.app.yml` 의 `deploy.replicas` 수정 → PR merge → CI/CD 자동 반영.
수동 스케일은 `docker service scale prod_nest_app=N` (임시).

## Docker

### 이미지
- NestJS: `node:24.24.0-bookworm-slim`(Node 24 Active LTS, 패치까지 고정 — 갱신은 dependabot docker PR) 기반 멀티 스테이지. arm64 native (ARM runner 빌드 — `prod_nest`는 ARM64 fs-01에만 배치)
- Next.js: `node:24` 계열 기반 standalone(`node server.js`, 2026-10-16 Bun → Node 전환, 태그는 next-bun `Dockerfile`이 SSOT). arm64 native (ARM runner 빌드)
- `ENV TZ=UTC` 명시 — 모든 날짜는 UTC로 저장/처리, 표시 단계에서만 KST 변환
- Next.js 컨테이너는 `HOSTNAME=0.0.0.0` 환경변수로 모든 인터페이스 bind

### 환경변수
- `.env` 파일은 **fs-01**의 `/home/ubuntu/desktop/deploy/sys/config/env/.env`에 위치
- 백엔드/프론트 **공유** (YAML `env_file:` 지시어로 컨테이너 주입)
- 프론트의 `NEXT_PUBLIC_*` 변수는 빌드 시 인라이닝 (`.env.build` 참조, 런타임 env 주입 불가)

### 텔레그램 webhook 시크릿 (`BOT_WEBHOOK_SECRET_TELEGRAM`)
- 서버 `.env`의 값과 텔레그램에 등록한 값(`setWebhook`의 `secret_token`)이 같아야 한다. 다르면 백엔드가 webhook을 401로 거절해 봇 연동(`/start`)과 그룹 제거 감지가 멈춘다. 알림 발송은 영향이 없다.
- **순서: 텔레그램 등록 → 백엔드 배포.** 등록만 된 상태에서는 헤더가 더 올 뿐이라 안전하다. 반대로 하면 등록할 때까지 거절된다.
- `.env` 값은 따옴표 없이 영문·숫자·`_`·`-`만 쓴다 — `env_file`은 따옴표를 벗기지 않아 등록한 값과 달라진다.
- fs-01에서 실행한다(값은 화면에 나오지 않는다):

```bash
ENV_FILE=/home/ubuntu/desktop/deploy/sys/config/env/.env
val() { grep "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | tr -d '\r'; }

# 1) 없을 때만 새 값을 만들어 추가
grep -q '^BOT_WEBHOOK_SECRET_TELEGRAM=' "$ENV_FILE" || printf '\nBOT_WEBHOOK_SECRET_TELEGRAM=%s\n' "$(openssl rand -hex 32)" >> "$ENV_FILE"

# 2) 지금 등록된 주소 그대로 시크릿만 붙여 다시 등록
API="https://api.telegram.org/bot$(val BOT_TOKEN_TELEGRAM)"
HOOK=$(curl -s -m 10 "$API/getWebhookInfo" | python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["url"])')
if [ -n "$HOOK" ]; then
  curl -sS -m 10 "$API/setWebhook" --data-urlencode "url=$HOOK" --data-urlencode "secret_token=$(val BOT_WEBHOOK_SECRET_TELEGRAM)"   # "ok":true 여야 한다
else
  echo "webhook 주소를 읽지 못했다(미등록 또는 조회 실패) — 중단"
fi
```

- 배포 뒤 확인: 헤더 없는 `POST /api/v1/telegram/webhook`이 401이고, 봇이 있는 그룹에서 `/start`를 보내면 답이 온다. 답이 없으면 위 블록의 `ENV_FILE`·`val`·`API` 정의를 실행한 뒤 `curl -sS -m 10 "$API/getWebhookInfo"`의 `last_error_message`를 본다.
- 끄기: `.env`에서 줄을 지우고 스택을 다시 배포하면 검증 없이 받는다(`docker service update --force`로는 `env_file`이 반영되지 않는다).

## 영속 저장소

| 서비스 | 호스트 경로 | 컨테이너 경로 | 용도 |
|-------|-----------|-------------|------|
| `infra_redis` | Docker volume `redis-data` | `/data` | Redis AOF |
| `infra_registry` | `/home/ubuntu/desktop/deploy/sys/registry/data` | `/var/lib/registry` | 이미지 저장소 (재시작해도 유지) |
| `infra_registry` | `/home/ubuntu/desktop/deploy/sys/registry/auth` | `/auth` | htpasswd 인증 |
| `infra_registry` | `/home/ubuntu/desktop/deploy/sys/registry/config.yml` | `/etc/distribution/config.yml` | registry 설정 (v3 경로) |
| `prod_nest_app` | `/home/ubuntu/desktop/deploy/sys/config/oracle` | `/opt/oracle` | Oracle wallet + instantclient |
| `prod_nest_app` | `/home/ubuntu/desktop/deploy/sys/shared` | `/app/shared` | 사용자 공유 파일 폴더 |

## 관련 문서
- Swarm 마이그레이션 이력 & 결정: `tasks/archive/tasks-swarm-stack-migration.md`
- 모니터링 계획: [`tasks/tasks-monitoring.md`](tasks/tasks-monitoring.md)
- 로그 중앙 수집 계획: [`tasks/tasks-logging.md`](tasks/tasks-logging.md)
