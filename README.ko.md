# herdr-skills

[English](README.md) | **한국어**

터미널용 에이전트 멀티플렉서 [herdr](https://herdr.dev)에서 쓰는 Agent Skills입니다. 스킬은 하나씩 따로 설치합니다.

## 스킬

<!-- skills:start -->
| 스킬 | 설명 |
|---|---|
| [`herdr-parallel-worktree`](skills/herdr-parallel-worktree/SKILL.md) | herdr 안에서 코딩 작업을 눈에 보이는 작업자에게 맡깁니다. 작업마다 git worktree와 에이전트가 하나씩 붙고, 사이드바에서 진행을 지켜보다가 직접 들어가 볼 수 있습니다. git 밖 폴더의 작업은 worktree 없이 그 폴더에서 작업자가 맡습니다. |
<!-- skills:end -->

## herdr-parallel-worktree

### 하는 일

herdr 안의 Claude 세션에 코딩 작업을 맡기면, 그 세션은 작업을 직접 하지 않고 작업자(worker)에게 넘깁니다. 작업자는 작업마다 하나씩 뜨며, 저마다 git worktree와 브랜치를 받아 herdr 탭에서 에이전트를 실행합니다. 보이지 않는 서브에이전트와 달리 작업자는 herdr 사이드바에 상태(작업 중, 대기 등)와 함께 나타납니다. 일하는 모습을 보다가 언제든 그 탭에 들어가 끼어들 수 있습니다.

- 티켓 한 건도, 서로 독립적인 여러 작업도 같은 방식으로 맡깁니다. 여러 작업은 동시에 돌아갑니다.
- git 밖 폴더의 작업도 작업자가 맡습니다. worktree나 브랜치 없이 그 폴더에서 일하며, 그 폴더의 작업은 이 작업자 하나가 차례로 처리합니다. 읽기 전용 작업자를 옆에 띄울 수도 있습니다.
- 작업자의 에이전트는 기본이 `claude`이고, 요청하면 `codex`나 `agy`(Antigravity CLI)를 씁니다.
- worktree에 쓰는 것은 그 작업자 하나뿐입니다. 리뷰나 테스트를 맡길 읽기 전용 작업자를 요청하면 같은 worktree에서 옆 탭으로 띄웁니다. 읽기 전용 작업자에게 무엇을 맡길지, 작업자마다 어떤 모델을 쓸지는 요청이나 평소 지시로 정합니다.
- 작업자는 할 일을 마치거나 결정이 필요하면 결과인지 질문인지 선언하고, 사이드바에 그 종류가 표시됩니다. 보고는 스킬이 만든 파일을 거치지 않고 herdr로 전달됩니다. 메인 세션은 보고를 정리해 알려 주고, 근거로 정할 수 없는 질문만 사용자에게 묻습니다.
- 머지, push, PR은 사용자가 요청할 때만 합니다.

### 필요한 것

- [herdr](https://herdr.dev/tui/)(터미널 앱): herdr 세션 안(`HERDR_ENV=1`)에서만 동작합니다.
- `git`: worktree, 브랜치, 정리 및 다시 열기에 필요합니다. 2.38 이상은 병렬 브랜치의 충돌을 미리 확인할 때만 필요합니다.
- `uv`: 스킬의 스크립트를 실행하고 필요하면 Python 3.15를 설치합니다.
- `jq`: 메인 세션이 설정을 변경하는 명령에 필요합니다.
- `claude`(Claude Code), `codex`, `agy`(Antigravity CLI): 각각 해당 에이전트로 작업자를 띄울 때만 필요합니다.
- Node(`npx`): [ccusage](https://github.com/ryoppippi/ccusage)를 실행하는 비용 보고에만 필요합니다.

설치 명령은 [도구 안내](skills/herdr-parallel-worktree/references/tools.md)를 참고하세요.

herdr 에이전트 통합(권장): 쓰는 에이전트마다 `herdr integration install claude`, `herdr integration install codex`, `herdr integration install antigravity-cli`로 설치합니다. 통합이 있으면 herdr가 작업자의 에이전트 세션을 알려 주고, 없으면 스킬이 다른 방법으로 세션을 찾습니다. 통합이 없거나 오래된 에이전트로 작업자를 띄우면 시작 직후 보고에 설치 명령이 함께 나옵니다. codex는 통합이 추가한 훅 항목을 `/hooks`에서 한 번 신뢰하라고 요청합니다.

### 설치

```bash
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- herdr-parallel-worktree
```

`install.sh`는 `gh skill`(GitHub CLI 2.90.0 이상)이 있으면 그것으로, 없으면 `npx skills`로 설치합니다. `--all`은 모든 스킬을 설치하고, `--scope project`는 `~/.claude/skills` 대신 현재 저장소의 `.claude/skills`에 설치합니다.

도구를 직접 써도 됩니다.

```bash
gh skill install nyjin/herdr-skills herdr-parallel-worktree --agent claude-code --scope user
npx skills add nyjin/herdr-skills -s herdr-parallel-worktree -a claude-code -g
```

`gh skill install`에는 `--agent claude-code --scope user`를 꼭 붙이세요. 빼면 GitHub Copilot용으로 프로젝트 범위에 설치됩니다. `gh skill install`은 최신 릴리스를, `npx skills add`는 기본 브랜치를 받습니다. 특정 릴리스에 고정하려면 `--pin <tag>`를 붙입니다.

예전 Claude Code 플러그인(`herdr-skills@herdr-skills`)으로 설치했다면, 먼저 `/plugin uninstall herdr-skills@herdr-skills`와 `/plugin marketplace remove herdr-skills`로 지운 뒤 위 방법으로 설치하세요.

### 훅 켜고 끄기

훅은 스킬이 제때 쓰이게 하며, herdr 안에서만 동작합니다.
- 턴이 끝날 때 백그라운드에서 `wait.py`가 실행 중이지 않으면 Claude가 진행 중인 작업자나 읽지 않은 보고를 알려 줍니다. 훅을 켜 둔 경우에만 스킬을 업데이트한 뒤 Claude에게 "herdr 훅 켜줘"라고 다시 말하세요.

- 메인 세션이 저장소의 main checkout에서 처음으로 작업을 서브에이전트에게 넘기면, 그 위임을 한 번 막고 스킬로 안내해 작업자로 띄우게 합니다. linked worktree에서 넘기는 위임은 막지 않습니다. worktree로 격리한 서브에이전트와 브랜치를 만드는 `git worktree add`도 막습니다. 이 세션 자체를 worktree로 옮기는 `EnterWorktree`는 막지 않습니다.
- 메인 세션이 Bash에서 에이전트를 헤드리스로 처음 실행하면(`claude -p`, `codex exec`, `agy -p`) 세션마다 한 번 막고 스킬로 안내해 작업자로 띄우게 합니다. 에이전트 CLI를 다른 이름으로 감싼 도구나 작업자 안에서의 실행은 막지 않습니다.
- 작업자나 서브에이전트가 남의 worktree를 고치려 하면 막습니다. 그 일은 그 worktree의 주인을 적은 `HERDR-HANDOFF` 블록으로 메인 세션에 돌아오고, 메인 세션은 주인에 따라 처리합니다.

훅은 `~/.claude/settings.json`에 등록해야 동작하므로 설치 직후에는 꺼져 있습니다. Claude에게 이렇게 말하면 됩니다.

| 요청 | 하는 일 |
|---|---|
| "herdr 훅 켜줘" | 훅을 등록하고 켭니다. 파일을 고치기 전에 백업을 남깁니다 |
| "herdr 훅 꺼줘" | 등록은 두고 동작만 끕니다 |
| "herdr 훅 지워줘" | 등록을 지웁니다. codex와 agy의 훅 파일에서도 지웁니다 |
| "herdr 훅 상태 알려줘" | 등록과 켜짐 여부를 보여 줍니다 |
| "codex용 herdr 훅 등록해줘"(또는 agy) | codex나 agy 작업자에게 보고 훅을 등록하고 같은 가드도 줍니다. 보고 훅이 없으면 codex나 agy 작업자는 시작하지 않습니다. codex는 `/hooks`에서 한 번 신뢰해 달라고 합니다 |

작업자의 턴 종료 보고는 훅 스위치와 상관없이 동작합니다.

### 쓰는 법

herdr 안의 Claude 세션에 평소처럼 요청합니다.

- "이 버그 수정을 작업자로 맡겨줘. PR 전에 내가 직접 볼게."
- "A, B, C 세 작업을 병렬로 돌려줘."
- "이 작업은 codex로 돌려줘."
- "작업이 끝나면 옆에 리뷰 작업자를 띄워서 리뷰하게 해줘."
- "`<이름>` 작업자에게 이것도 고치라고 해줘."
- "`<이름>` 작업자에게 하던 일을 마무리하게 해줘." / "이어서 하게 해줘."
- "작업자 정리해줘." / "`<이름>` 다시 열어줘."
- "`<이름>` 작업자 비용이 얼마야?"

작업자는 그 저장소의 herdr 스페이스 밑에 작업 이름의 workspace로 붙습니다. 그런 스페이스가 없으면 지금 스페이스에 탭으로 뜹니다.

작업자를 띄운 뒤, 맡긴 작업이나 계획이 끝났을 때, 그리고 요청할 때마다 지금 정리할 수 있는 작업자를 보여 줍니다. worktree 없는 작업자도 나옵니다. 작업자마다 상태와 하던 일, 그 일이 끝났는지를 알 수 있고, worktree가 있으면 브랜치, 마지막 활동, 작업이 어디까지 반영됐는지, 함께 지워질 git 무시 파일도 볼 수 있습니다. 사용자가 고른 것만 정리합니다. worktree 없는 작업자는 탭만 닫고 파일은 그대로 둡니다. 브랜치는 남고, 정리한 작업자를 이름으로 다시 열면 그 브랜치에서 새 세션이 시작됩니다. 이전 대화는 이어지지 않습니다.

비용을 물으면 그 worktree에서 돈 에이전트 세션을 모두 세어, 세션별·모델별 토큰과 비용(USD)으로 알려 줍니다.

### 설정

따로 설정하지 않아도 기본값으로 동작합니다. 바꾸려면 Claude에게 말하거나("codex 작업자는 `<모델>`로 돌려줘", "이 저장소에서는 작업자가 시작할 때 `npm ci`를 돌려줘") 파일을 직접 고칩니다. 설정과 데이터는 스킬 폴더 밖에 있어서 다시 설치하거나 업데이트해도 남습니다.

```text
${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree/
```

| 파일 | 적용 범위 |
|---|---|
| `config.json` | 모든 저장소 |
| `repos/<key>/config.json` | 한 저장소. `<key>`는 그 저장소 메인 체크아웃 경로에서 `[A-Za-z0-9]` 밖의 글자를 모두 `-`로 바꾼 것입니다. 저장소에서 처음 작업자를 띄울 때 이 파일 위치를 한 번 알려 줍니다 |

| 키 | 기본값 | 정하는 것 |
|---|---|---|
| `agents` | claude `--permission-mode auto`, codex `--approve-for-me`, agy 없음 | 에이전트별 인자, 모델, effort. 기본 인자는 안전 확인을 건너뛰지 않습니다 |
| `defaultAgent` | `claude` | 따로 말하지 않을 때 작업자가 쓰는 에이전트 |
| `hooks` | `on` | 훅 동작 여부. 모든 저장소 파일에만 둡니다 |
| `events` | 없음 | 작업자의 시점(`pre-start`, `post-start`, `pre-cleanup`)마다 실행할 명령이나 보낼 프롬프트 |

전체 스키마는 [`references/config.schema.json`](skills/herdr-parallel-worktree/references/config.schema.json)에 있습니다.

같은 폴더의 `briefs/`에는 작업자 지시서가 쌓입니다. 정리 목록과 다시 열기가 이 지시서로 작업자를 찾으므로 지우지 마세요.

### 업데이트와 삭제

업데이트하기 전에 실행 중인 작업자는 일을 마치게 하거나 닫습니다. 새 작업자는 업데이트한 뒤에 시작합니다. 업데이트 전에 시작한 작업자는 교체한 세션이라도 옛 지시를 따릅니다. herdr로 보고하지 못하므로 결과와 질문이 메인 세션에 오지 않습니다.

업데이트는 `gh skill update`로 합니다. `npx skills`로 설치했다면 설치 명령을 다시 실행합니다. 훅을 켜 둔 경우에만 업데이트한 뒤 Claude에게 "herdr 훅 켜줘"라고 다시 말하세요. 새 훅이 등록되고 없어진 훅이 지워집니다.

삭제는 이 순서로 합니다. 등록된 훅이 스킬 폴더의 스크립트를 가리키므로 훅부터 지웁니다.

1. Claude에게 "herdr 훅 지워줘"라고 합니다.
2. 스킬 폴더를 지웁니다. 사용자 범위로 설치했다면 `~/.claude/skills/herdr-parallel-worktree`입니다.
3. 설정과 지시서까지 지우려면 위의 데이터 폴더를 지웁니다.

### 더 보기

- [`SKILL.md`](skills/herdr-parallel-worktree/SKILL.md): 스킬의 동작 전체
- [`references/`](skills/herdr-parallel-worktree/references/): 훅(`hooks.md`), 정리(`cleanup.md`), 다시 열기(`reopen.md`), 실행 중인 작업자에게 일 보내기(`deliver.md`), 다른 스킬의 작업 배분(`dispatch.md`), 지시서 쓰기(`brief-filling.md`)

## herdr 플러그인

herdr 자체의 플러그인으로, `herdr plugin install`로 설치합니다. 지금 이 저장소에는 없습니다. [peek](https://github.com/nyjin/herdr-peek)은 자체 저장소로 옮겼습니다.

<!-- herdr-plugins:start -->
| 플러그인 | 설명 |
|---|---|
<!-- herdr-plugins:end -->

## 라이선스

[MIT](LICENSE)
