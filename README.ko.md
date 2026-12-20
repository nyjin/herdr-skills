# herdr-skills

[English](README.md) | **한국어**

터미널 안에서 돌아가는 에이전트 멀티플렉서 [herdr](https://herdr.dev)를 위한 Agent Skills와 herdr 플러그인 모음입니다. 여러 코딩 에이전트를 git worktree로 나눠 병렬로 돌리고, 보이지 않는 서브에이전트 대신 각 Claude Code 작업자가 일하는 모습을 herdr 사이드바에서 직접 봅니다. 하나씩 따로 설치합니다. 스킬은 `gh skill`이나 `npx skills`로, herdr 플러그인은 `herdr plugin install`로 설치합니다.

## 스킬

하나만 설치하려면 아래 표의 이름을 `<skill>` 자리에 넣으세요.

<!-- skills:start -->
| 스킬 | 설명 |
|---|---|
| [`herdr-parallel-worktree`](skills/herdr-parallel-worktree/SKILL.md) | herdr 안에서 코딩 작업을 눈에 보이는 작업자에게 맡깁니다. 독립적인 작업마다 git worktree와 소유자 작업자를 하나씩 띄워, 사이드바에서 각각의 진행을 보고 직접 들어가 볼 수 있습니다. 요청하면 읽기 전용 작업자를 소유자 옆에 띄울 수 있습니다. 작업자는 기본으로 `claude`를 띄우고, 요청하면 `codex`나 `agy`(Antigravity CLI)를 띄웁니다. 에이전트마다 인자, 모델, effort 기본값을 정할 수 있고, 내장 권한 기본값은 안전 확인을 건너뛰지 않습니다(claude `--permission-mode auto`, codex `--approve-for-me`, agy 없음). 실행 중인 작업자에게 일을 더 보내거나(별개의 작업이면 앞선 대화가 끼어들지 않도록 새 세션으로 시작합니다), 하던 일을 마무리하게(`pause`) 또는 이어 가게(`resume`) 할 수 있고, 작업자가 시작할 때와 정리되기 전에 실행할 단계(예: `npm ci`, `docker compose down`, 스킬)를 모든 저장소나 한 저장소에 정할 수 있습니다. 작업자는 그 저장소의 스페이스 밑에 작업 이름의 workspace로 붙습니다. herdr에 그 저장소의 스페이스가 없거나 다른 저장소에 묶인 스페이스만 있으면 지금 스페이스의 탭으로 뜨고, 새 최상위 스페이스는 만들지 않습니다. PR 전에 직접 리뷰할 티켓 한 건에도, 여러 작업을 병렬로 돌릴 때에도 쓰며, herdr 플러그인이 만든 탭은 그대로 둡니다. 작업자 지시서는 스킬의 템플릿으로 만들고, 설정은 기본값으로 바로 동작하고, 저장소에서 처음 작업자를 띄울 때 그 저장소의 설정 파일 위치를 한 번 알려 줍니다. 작업자를 띄운 뒤와 요청할 때마다 **정리 가능한 워커** 목록을 보여 줍니다. 지금 저장소에서 바로 정리할 수 있는 작업자를 상태(done, idle, 그 밖) 순으로 놓고, 작업자마다 상태, 무엇을 하려고 띄웠는지, 브랜치, 마지막 활동, 작업이 어디까지 반영됐는지를 보여 주고, 빠진 작업자는 이유와 함께 알려 주며, 함께 지워질 git 무시 파일을 알려 주고, 고른 것만 정리합니다. 브랜치는 남고, 정리한 작업자는 나중에 이름으로 다시 열 수 있으며, 대화 내용도 그대로 이어집니다. 작업자 비용을 물으면 그 worktree에서 돈 에이전트 세션을 모두 세어, 세션별·모델별 토큰과 USD를 실행 시점에서 최소 7일 전에 게시된 최신 [ccusage](https://github.com/ryoppippi/ccusage)로 알려 줍니다. |
<!-- skills:end -->

### 설치

`install.sh`는 GitHub CLI에 `gh skill`이 있으면(2.90.0 이상) 그것을 쓰고, 없으면 `npx skills`로 설치합니다.

```bash
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- herdr-parallel-worktree

# 전부 설치
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- --all

# ~/.claude/skills 대신 현재 저장소의 .claude/skills 에 설치
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- --scope project herdr-parallel-worktree
```

도구를 직접 써도 됩니다.

```bash
# GitHub CLI 2.90.0 이상 (`gh --version` 으로 확인, 낮으면 `brew upgrade gh`)
gh skill preview nyjin/herdr-skills herdr-parallel-worktree
gh skill install nyjin/herdr-skills herdr-parallel-worktree --agent claude-code --scope user

# npx skills
npx skills add nyjin/herdr-skills -s herdr-parallel-worktree -a claude-code -g
```

`gh skill install`에는 항상 `--agent claude-code --scope user`를 붙이세요. 빼면 GitHub Copilot용으로 프로젝트 범위에 설치됩니다. 나중에 `gh skill update`로 갱신할 수 있습니다.

| 방법 | 받는 내용 |
|---|---|
| `gh skill install` | 가장 최근 태그 릴리스. 릴리스가 없으면 기본 브랜치 |
| `gh skill install ... --pin <tag>` | 특정 릴리스에 고정 (`gh skill update` 대상에서 빠짐) |
| `npx skills add` | 기본 브랜치 |

예전 버전은 Claude Code 플러그인(`herdr-skills@herdr-skills`)으로도 설치할 수 있었지만, 이제 그 플러그인은 없습니다. 플러그인으로 설치했다면 먼저 `/plugin uninstall herdr-skills@herdr-skills`와 `/plugin marketplace remove herdr-skills`로 지우고, 위 방법으로 스킬을 설치한 뒤 Claude에게 "herdr 훅 켜줘"라고 하세요.

### 필요한 것

- [herdr](https://herdr.dev): 스킬은 herdr 세션 안(`HERDR_ENV=1`)에서만 동작합니다
- `claude`(Claude Code), `git`, `jq`, `python3`. `codex`나 `agy`는 그 에이전트로 작업자를 띄울 때만 필요
- Node(`npx`)는 작업자 비용을 물을 때만 필요합니다. `npx`가 실행 시점에서 최소 7일 전에 게시된 최신 ccusage를 필요할 때 내려받습니다

### 훅

`herdr-parallel-worktree`는 스킬 설명(description)을 일부러 짧게 둡니다. 설명은 herdr 밖의 세션까지 포함해 모든 Claude Code 세션에 들어가기 때문입니다. 대신 훅이 스킬이 제때 쓰이게 하고, 이 훅들은 herdr 안(`HERDR_ENV=1`)에서만 동작합니다.

codex와 agy 작업자도 각자의 훅 파일(`~/.codex/hooks.json`, `~/.gemini/config/hooks.json`)로 같은 가드를 받습니다. Claude에게 "codex용 herdr 훅 등록해줘"(또는 agy)라고 하면 한 번 등록되고, codex는 `/hooks`에서 한 번 신뢰해 달라고 합니다. 역할 안내는 codex 작업자는 훅으로, agy 작업자는 지시서로 받습니다(agy 훅은 맥락을 더하지 못함).

- **SessionStart**: 세션이 시작할 때 자기 역할을 한 문단으로 알려 줍니다. 메인 세션은 오케스트레이터로서 작업을 넘길 때는 티켓 한 건이라도 지켜볼 수 있는 작업자로 띄우고, 다른 스킬이 "티켓마다 서브에이전트를 띄우라"고 해도 작업자로 띄웁니다. 작업자는 자기 이름과, worktree 밖의 일은 handoff로 돌려준다는 것을 듣습니다.
- **세션 자신의 worktree**: `EnterWorktree`는 이 세션 자체를 worktree로 옮기고 싶을 때를 위해 막지 않습니다. Claude Code가 평소대로 `.claude/worktrees/<name>`에 `worktree-<name>` 브랜치로 만들고, 훅은 손대지 않습니다. 브랜치 없이 읽기용으로 만드는 `git worktree add`(detached checkout)도 통과합니다. 메인 세션의 그 밖의 `git worktree add`는 같은 안내로 막습니다. 작업은 작업자에게 가고, 작업자의 worktree는 저장소 관례를 따릅니다.
- **PreToolUse**: 다른 에이전트에게 자기 worktree에서 일을 맡기는 것은 스킬을 거칩니다. 메인 세션에서 Agent로 작업을 위임하는 첫 호출은 한 번 막고, 초안을 저장한 뒤 dispatch 안내를 가리킵니다. worktree 격리 서브에이전트는 막고 스킬로 안내합니다. 서브에이전트나 워커가 worktree를 만들거나 보호되는 파일을 고치려 하면, 그곳의 주인이 누구인지 밝힌 짧은 메시지로 막습니다. 서브에이전트는 작업을 `HERDR-HANDOFF` 블록으로 돌려주고, 워커는 자기 몫을 마친 뒤 그 블록을 `## Result`에 넣습니다. `EnterWorktree`로 이미 있는 worktree에 들어가는 것과 읽기용 detached checkout은 누구에게도 막지 않습니다. 다른 저장소에 쓰는 것은 검사하지 않으며, 워커가 어디에 써도 되는지는 브리프가 알려 줍니다.
- **쓰기 권한**: worktree의 소유자만 그곳에 쓸 수 있습니다. 요청받은 읽기 전용 작업자는 소유자 옆에서 실행되며, 훅은 그 worktree에서의 파일 편집을 막습니다. 오케스트레이터의 서브에이전트는 main checkout과 브리프에 명시되지 않은 linked worktree에 쓸 수 있습니다. 브리프에 명시된 worktree는 detached HEAD 상태에서도 보호됩니다. 서브에이전트의 `HERDR-HANDOFF` 블록 자체에 전달 안내가 들어 있습니다.
- **턴 종료 보고**: 작업자는 턴이 끝날 때마다 보고합니다. 끝냈으면 정확히 `## Result`인 줄, 결정이 필요하면 `## Question`인 줄, 둘 다 없이 멈췄으면 멈춤으로 보고합니다. 메인 세션은 작업자 화면을 읽는 대신 이 보고를 백그라운드에서 기다리고, 이미 정해진 질문은 직접 답하고 나머지는 사용자에게 묻습니다. claude 작업자는 자기 `--settings`로, codex와 agy 작업자는 위에서 등록한 항목으로 이 훅을 받으며, 훅 스위치와 상관없이 동작합니다.

모든 handoff에는 **주인(owner)**이 적혀 있고, 메인 세션이 주인에 따라 처리합니다. 그 worktree의 워커가 주인이면 그 워커에게 후속 작업으로 넘깁니다(필요하면 그 워커를 다시 엽니다). 사용자의 main checkout이면 무엇이 바뀌었는지 알리고 묻습니다. 주인이 없으면 바로 새 워커를 띄우고 나서 알려 줍니다. 훅은 프롬프트 문구가 아니라 도구 호출과 그 결과를 보고 판단합니다. herdr 밖에서는 python을 띄우기 전에 끝나고, 일반 메인 세션에서는 편집마다 도는 훅이 아무 일도 하기 전에 끝납니다.

훅은 `~/.claude/settings.json`을 고쳐야 등록되므로, Claude에게 "herdr 훅 켜줘"라고 하기 전에는 꺼져 있습니다(고치기 전에 백업을 남깁니다). 등록된 항목은 복사본이라, 스킬을 업데이트한 뒤에는 한 번 더 켜 달라고 해야 새로 생긴 훅 이벤트가 등록되고, 업데이트로 없어진 훅의 항목은 지워집니다. 나중에 "herdr 훅 꺼줘"(또는 켜줘, 지워줘)라고 하면 바꿀 수 있습니다.

### 설정과 데이터

사용자별 설정은 스킬 폴더 밖에 두므로, 다시 설치하거나 업데이트해도 남습니다.

```
${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/<skill>/
```

`herdr-parallel-worktree`는 이곳에 `config.json`(스킬 내장 설정 위에 얹는 내 설정. 에이전트별 작업자 기본값인 claude, codex, agy 각각의 인자, 모델, effort와 훅 스위치, 작업자 이벤트마다 실행할 단계. 무언가 정하기 전에는 없으며, 직접 고치거나 Claude에게 바꿔 달라고 하면 됩니다), `repos/<key>/config.json`(한 저장소에만 쓰는 같은 설정, 훅 스위치 제외. `<key>`는 그 저장소 메인 체크아웃 경로에서 `[A-Za-z0-9]` 밖의 글자를 모두 `-`로 바꾼 것), `briefs/`(만들어진 작업자 지시서. 지시서의 `Worktree:`와 `Worker:` 줄로 정리 목록과 다시 열기가 스킬이 만든 worktree를 알아봄. 작업자의 세션은 필요할 때 에이전트의 세션 저장소에서 찾음), `agents.json`(스킬이 띄운 모든 탭의 에이전트, 모델, effort, pane, 보고가 살아 있는지), `results/`와 `events/`(작업자의 턴 종료 답과 보고), `settings/`(claude 작업자마다의 보고 훅)를 둡니다.

## herdr 플러그인

herdr 자체의 플러그인입니다. Claude Code가 아니라 `herdr plugin install`로 설치합니다.

지금은 이 저장소에 있는 플러그인이 없습니다. pane이 가리키는 파일이나 링크를 렌더링해 바로 옆 pane에서 보여 주는 [peek](https://github.com/nyjin/herdr-peek)은 자체 저장소로 옮겨 갔습니다. 설치 방법은 그 저장소의 README에 있습니다.

<!-- herdr-plugins:start -->
| 플러그인 | 설명 |
|---|---|
<!-- herdr-plugins:end -->

## 저장소 구성

| 경로 | 내용 |
|---|---|
| `skills/<name>/` | 스킬 하나: `SKILL.md`, `references/`, `assets/`, `scripts/` |
| `tests/<skill>/` | 스킬의 테스트. 설치에 딸려 가지 않도록 스킬 폴더 밖에 둡니다 |
| `herdr-plugins/<name>/` | herdr 플러그인 하나: `herdr-plugin.toml`, 스크립트, `README.md` / `README.ko.md`, 그리고 자기 `tests/` |
| `scripts/check.sh` | 저장소 검사 전부. 로컬과 CI에서 똑같이 돌립니다 |
| `scripts/release.sh` | `skills/`가 바뀌었을 때 CI에서 스킬 릴리스를 만듭니다 |
| `install.sh` | 스킬 개별 설치 |

## 기여하기

저장소의 글은 모두 영어로 씁니다. 한국어는 `README.ko.md` 파일과, 필요한 경우의 테스트(한국어 모델 응답을 잡는 패턴 등)에만 씁니다. `scripts/check.sh language`가 이를 확인합니다.

### 스킬 추가하기

1. `skills/<name>/SKILL.md`를 만듭니다. frontmatter의 `name`은 디렉터리 이름과 같아야 하고, 소문자·숫자·하이픈만 씁니다.
2. `README.md`와 `README.ko.md`의 스킬 표(`skills:start`와 `skills:end` 마커 사이)에 알파벳 순서로 한 줄씩 추가합니다.
3. `feat:` 커밋으로 올립니다. 머지하면 CI가 릴리스를 만들어 `gh skill` 사용자에게 전달합니다([검사와 릴리스](#검사와-릴리스) 참고).

### herdr 플러그인 추가하기

1. `herdr-plugins/<name>/`에 `herdr-plugin.toml`(버전은 여기에 둡니다), `README.md`, `README.ko.md`를 만듭니다.
2. 두 README의 herdr 플러그인 표(`herdr-plugins:start`와 `herdr-plugins:end` 마커 사이)에 알파벳 순서로 한 줄씩 추가합니다.

### 검사와 릴리스

CI(`.github/workflows/skills-check.yaml`)는 pull request와 `main` push마다 `scripts/check.sh`를 돌립니다. `gh skill publish --dry-run`으로 스킬 스펙을 검증하고, `name`과 디렉터리 이름이 같은지, 두 README의 표가 `skills/`·`herdr-plugins/`와 맞는지, 언어 규칙을 지키는지 확인하고, 릴리스 버전 결정을 테스트하고, 스모크 테스트와 단위 테스트를 돌립니다.

`main` push가 검사를 통과하면 CI가 릴리스를 만들어 `gh skill` 사용자에게 변경을 전달합니다. `scripts/release.sh`가 `gh skill publish --tag v<next>`를 실행합니다. 릴리스 태그가 곧 스킬의 버전입니다. 마지막 `v<major>.<minor>.<patch>` 태그 이후 커밋 가운데 `skills/`를 바꾼 커밋만 세고, 그 커밋들의 [Conventional Commits](https://www.conventionalcommits.org/) 타입으로 올릴 자리를 정합니다. 여러 개면 가장 큰 쪽을 따릅니다.

| `skills/`를 바꾼 커밋 | 릴리스 |
|---|---|
| 호환을 깨는 변경: `type!:` 또는 `BREAKING CHANGE:` 꼬리말 | major |
| `feat` | minor |
| `fix` 또는 `perf` | patch |
| 그 밖의 타입뿐(`docs`, `test`, `refactor`, `chore` 등) | 없음 |

`skills/` 밖의 커밋으로는 릴리스가 나가지 않습니다. herdr 플러그인의 버전은 자기 `herdr-plugin.toml`에 있습니다. `gh skill publish`는 브랜치 끝 커밋에 태그를 달기 때문에, 릴리스 job이 돌기 전에 `main`이 더 나아갔다면 그 실행은 아무것도 릴리스하지 않고 더 새로운 push의 실행이 릴리스합니다. `scripts/release.sh --dry-run`은 지금 체크아웃이라면 무엇을 릴리스할지 출력만 하고, 릴리스는 만들지 않습니다.

## 라이선스

[MIT](LICENSE)
