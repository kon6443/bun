# Node·pnpm 보안 패치 전수조사 (2026-12)

## 세션·브랜치
| 역할 | 세션 | 레포 | 브랜치 |
|---|---|---|---|
| 메인·백엔드 | (이 세션) | `bun` | `fix-onam-security-deps-2026-12` (`origin/develop` `2f7444e`) · worktree `.claude/worktrees/security-deps` |
| 프론트 | `next-bun-1c` | `next-bun` | `fix-onam-security-deps-2026-12` (origin/develop) — 패치 진행 |
| 별도 백엔드 | `main 브랜치 배포` (구 `back-69`) | `wanted_ai_2026/nerd-back` (pnpm 모노레포) | `fix/security-deps-2026-12` (origin/main) — 패치 진행 · 구 `fix/security-deps-2026-10`은 참고만 |
- 세션 이름은 사용자가 지정한 값이다(2026-12-11). 바뀌면 이 표를 갱신한다.

## 목표 & 수용 기준
- 최근 Node·pnpm 보안 릴리스에 각 레포가 해당하는지, 그리고 의존성 audit의 prod critical·high를 파악한다. 이번 범위는 조사·분석만이고 수정은 사용자 결정 후에 한다.

## 기준 사실 (1차 출처)
- Node 2026-12-09 보안 릴리스는 **22.24.0 / 24.24.0 / 26.15.0**이고 17건을 고쳤다. HTTP/2 4건, TLS·X.509 8건, crypto 1건이 포함된다. 출처: nodejs.org/en/blog/vulnerability/december-2026-security-releases
  - Docker Hub에는 `node:24.24.0-bookworm-slim`과 `node:22.24.0-bookworm-slim`이 2026-12-09에 게시됐다.
- pnpm 2026 GHSA를 GitHub API `/repos/pnpm/pnpm/security-advisories`로 확인했다.
  - 10.x 최소 안전 버전은 **10.34.5**다.
  - GHSA-w8f5는 `@pnpm/exe`만 해당한다(<10.34.8).
  - GHSA-jg5c는 12.x만 해당한다.

## 결과
### bun (origin/main)
- Node: Dockerfile `node:24.22.3-bookworm-slim` 고정 → **24.24.0 미달**. CI `node-version: '24'`(떠 있음). 로컬은 nvm 22.21.1.
- pnpm 10.34.7(corepack) → 해당 GHSA 없음.
- audit --prod: critical 1·high 5.
  - `engine.io` 6.6.11→≥6.6.13(DoS 2건): WS 노출이라 **실영향**
  - `ws` 8.22.0→≥8.23.0(pong DoS)
  - `cross-spawn`(Windows 한정 → Linux 컨테이너 해당 없음)
- dev: picomatch(@nestjs/cli), cross-spawn(eslint).

### next-bun (next-bun-1c 보고)
- Node `node:24-bookworm-slim`(떠 있음). Docker Hub 태그가 2026-12-09에 갱신돼 재빌드하면 24.24.0이 들어간다.
- pnpm 10.34.7(corepack) → 해당 GHSA 없음.
- audit --prod: critical 0·high 13.
  - 런타임 실영향: **sharp 0.34.5→≥0.35.5**(high 3건), **next 15.5.28→15.5.29**(moderate 3건, 셀프호스트 응답 노출 포함)
  - socket.io-parser·ws: 브라우저 측이라 위험 낮음
  - postcss·nanoid: 빌드 시점이라 위험 낮음
- dev critical: vitest(UI 미사용), cross-spawn(Windows 한정).
- 공급망: `minimumReleaseAge` 없음.

### nerd-back (back-69 보고)
- Node `node:22-bookworm-slim`(떠 있음, gha 캐시) · pnpm **10.26.2 → 다수 GHSA 해당**.
- prod critical:
  - next 16.3.3 RCE 3건(Image Optimization 노출)
  - proxy-addr
- 미머지 보안 브랜치가 대부분 해소하지만 Node를 22.23.4로 고정해 둠 → 22.24.0으로 수정 필요.

## 패치 (2026-12-11 사용자 승인 "모두 시작")
### bun — 완료(미커밋)
- 변경: Dockerfile FROM 2곳 `node:24.24.0-bookworm-slim` · overrides `ws ^8.23.0`(기존 ^8.21.0 대체)·`engine.io ^6.6.13` 추가 · lockfile · `docs/deploy.md` 이미지 표기
- audit --prod: crit 1·high 5 → crit 1·high 2 (남은 것은 `cross-spawn` 하나뿐 — Windows 전용이라 Linux 컨테이너 비해당)
- 검증: `pnpm ci:core` 통과(lint 0 errors·경고 6 = 기준선, 단위 2343/2343, build) · `pnpm test:e2e` 350 통과·70 skip(`*.redis.e2e-spec` 7개 — Redis 필요)
- 실검증(2026-12-11): Redis E2E 7스위트 70/70 통과(로컬 임시 Redis) · 로컬 arm64 `docker build` 성공 — corepack이 pnpm 10.34.7 수신·`--frozen-lockfile` 통과, 컨테이너 `node -v` = v24.24.0, 이미지 안 engine.io 6.6.13·ws 8.23.2. 임시 컨테이너·이미지 정리 완료
- 미검증: 컨테이너 부팅(부팅 시 운영 DB에 접속 → 금지)
- 리뷰 R1(review-flow + Opus 독립): **두 리뷰어 확정 0 → 종료**. engine.io 6.6.13은 polling 전용 기본값 신설(body 30s timeout·chunk 10000), ws 8.23은 `maxPendingAutoPongs: 60` — 정상 클라이언트 영향 없음

### next-bun — 완료(미커밋, next-bun-1c 보고)
- 브랜치 `fix-onam-security-deps-2026-12` (origin/develop `a7b9126`). develop에 이미 `f72d231 fix(deps)`가 있어 sharp 0.35.5·vitest 4.1.12·socket.io-parser 4.2.7·postcss override는 기반영
- 변경: next·eslint-config-next 15.5.29 · override `ws ^8.23.0` · eslint `^9.39.5`·`@eslint/eslintrc ^3.3.7`(cross-spawn 7.1.2) · Dockerfile FROM 2곳 `node:24.24.0-bookworm-slim` · CI `node-version: 24.24.0`
- audit --prod: crit 0·high 1·mod 3 → **전부 0**. dev는 high 17·mod 8 남음(eslint 하위 ReDoS, 후속)
- 검증: lint·typecheck·test(2588 통과)·build 통과 · `next start`에서 `/_next/image` 200 webp(sharp 0.35.5, darwin)
- 리뷰 6라운드(review-front + Opus 독립), R6에서 **두 리뷰어 확정 0 → 종료**. 확정 지적은 갱신 절차 주석 문구뿐이었다(Dockerfile 머리 주석이 정본, `.github/dependabot.yml`·워크플로는 참조). 최종 audit --prod 전부 0, lint·typecheck·test·build 통과
- 머지 순서: 열린 dependabot `node-24.23.0` PR은 이 변경 머지 후 닫는다(먼저 머지하면 안 됨)
- 미검증: linux-arm64 이미지 빌드·sharp 바이너리 · 로그인 화면 · 후속: dependabot이 CI node-version을 같이 올리지 않음 · 열린 dependabot node-24.23.0 PR은 머지 후 닫기

### nerd-back — 완료(미커밋, back-69 보고)
- 정정: `fix/security-deps-2026-10`은 PR #94로 origin/main `ca10e43`에 이미 머지됨(이전 "미머지"는 fetch 전 정보)
- 브랜치 `fix/security-deps-2026-12` (origin/main `ca10e43`) · worktree `wanted_ai_2026/nerd-back-security-12`
- 변경: Node 22.24.0 고정(Dockerfile 4·workflow 4) · pnpm@10.34.7 · next 16.4.6 · vitest ^4.1.12(메이저) · @nestjs ^11.2.12 · overrides 9줄 · lockfile 4개
- audit --prod: back crit 1·high 2 → 0·0, front·contracts 0·0 유지. dev에는 vite 7.3.6 high 1건 남음(Windows 전용, 직접 의존 추가가 필요해 보류)
- 검증: `pnpm ci:all` exit 0 (back 단위 368·E2E 75, front vitest 255·next build, contracts build)
- 미검증: ARM64 이미지 빌드(PR CI) · 런타임 이미지 최적화 경로 · 22.24.0 이미지 안 corepack→pnpm 10.34.7
- 리뷰 R1(/review + Opus 독립): **두 리뷰어 확정 0 → 종료**. Docker 설치 단위 `--frozen-lockfile` 3종 재현 통과, `ci:all` 재실행 exit 0

## 남은 항목
- [x] next-bun 보고 수신·대조 (pnpm·Docker 태그는 메인이 1차 출처로 확인)
- [x] 사용자 결정: 세 레포 모두 착수
- [x] next-bun·nerd-back 패치 보고 대조
- [x] 로컬 커밋(2026-12-11): bun `e397d53`·`f972ccd`·`8beebef` · next-bun `a519321`·`3a90295` · nerd-back `f67ba7f` — 세 레포 모두 로컬 arm64 docker build·컨테이너 `node -v` 실검증 후
  - next-bun: 컨테이너에서 `/_next/image` 200 webp(linux-arm64 sharp 0.35.5) · nerd-back: back·front 이미지 node v22.24.0·corepack pnpm 10.34.7
- [x] 푸시·PR: bun #346 · next-bun #419 · nerd-back #95 — CI 전부 통과
- [x] bun 운영 배포(사용자 지시 "모두 main 까지 배포 진행"): #346→develop `e1e6032`, release #347→main `da0b3b4`, deploy run 48741252684 success, `prod_nest_app` 3/3 converged `prod_nest:da0b3b4`. 롤백 기준 SHA `857f79c`
- [x] next-bun 운영 배포: #419→develop `0fb6b0e`, release #420→main `7d675f5`, run 48742460705 success, `prod_next_app` 4/4 converged. 롤백 기준 `41fd452` · dependabot #418은 자동 종료(대체 코멘트 남김)
- [x] nerd-back 운영 배포: #95 머지 `3083bdb`(사용자가 해당 세션과 메인 양쪽에 직접 지시), deploy-back·deploy-front success, liveness 200
- [x] 운영 컨테이너 `node -v`(사용자 허가: fs-01 확인 명령만): prod_nest_app 3개 `da0b3b4` v24.24.0 · prod_nerd_back/front_app 각 3개 `3083bdb` v22.24.0
- [x] next-bun 운영 컨테이너 `node -v`: prod_next_app 4개 `7d675f5` v24.24.0
- **세 레포 운영 배포·버전 확인 완료 (2026-12-11)**. 남은 것은 후속 항목뿐
- 배포 직후 조치: 운영 컨테이너 `node -v` = 24.24.0 확인(bun·next-bun), 22.24.0(nerd-back)
- 후속: `minimumReleaseAge` 도입 검토(세 레포) · next-bun: CI에서 FROM과 `node -v` 비교 단계, dev audit 25건, eslint 9 지원 종료 → 메이저 검토 · nerd-back: dev vite 7.3.6(직접 의존 추가 필요)
