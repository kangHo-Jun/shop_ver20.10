# Windows 영림 견적 수집기 배포 요청

임업·산업 견적서의 상단 비고사항을 수집하도록 Windows 운영본에 커밋 `97037c8db3d286bf5b5258aa427d141f95f09a3e`만 선별 적용해 주세요. 기존 품목별 비고, 품목코드 축약, 감시 설정과 수집 이력을 유지합니다.

## 1. 운영 폴더와 변경 범위 확인

PowerShell에서 실행합니다. 실제 운영 경로와 가상환경이 다른 경우 운영 설정을 먼저 확인합니다. 작업 중인 변경이 있거나 예상 브랜치와 다르면 강제 초기화하지 말고 변경을 보존합니다.

```powershell
Set-Location -LiteralPath 'C:\Users\DSAI\Desktop\shop_ver20.10_new'
$ErrorActionPreference = 'Stop'
$target = '97037c8db3d286bf5b5258aa427d141f95f09a3e'
$before = git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw '저장소 경로 확인 필요' }
git status --short --branch
if ((git branch --show-current) -ne 'master') { throw '운영 브랜치 확인 필요' }
if (git status --porcelain) { throw '기존 변경을 보존한 뒤 진행하세요' }
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
git fetch origin refs/heads/codex/windows-youngrim-header
if ($LASTEXITCODE -ne 0) { throw '원격 브랜치 가져오기 실패' }
if ((git rev-parse FETCH_HEAD) -ne $target) { throw '대상 커밋 확인 필요' }
git show --stat --oneline $target
git cherry HEAD $target "$target^"
```

마지막 출력이 `+`인 경우에만 다음 단계로 진행합니다. `-`이거나 이미 포함된 커밋이면 중복 적용 없이 검증합니다. 변경 파일은 estimate_source.py, orders/intake.py, tests/test_estimate_source.py 세 개입니다.

## 2. 적용 및 검사

현재 업로드가 끝난 뒤 기존 운영 절차로 수집기와 자동 재기동 감시를 잠시 멈추고 같은 PowerShell 창에서 진행합니다.

```powershell
git cherry-pick $target
if ($LASTEXITCODE -ne 0) { throw '충돌 또는 중복 적용 확인 필요' }
$applied = git rev-parse HEAD
git diff --stat $before $applied
& $python -m pytest tests/test_estimate_source.py tests/test_intake_preview.py -q
if ($LASTEXITCODE -ne 0) { throw '상단 비고 검증 실패' }
& $python -m pytest tests -q
if ($LASTEXITCODE -ne 0) { throw '전체 테스트 실패' }
git log -1 --oneline
```

충돌로 선별 적용이 진행 중이면 `git cherry-pick --abort`로 복구합니다. 적용 후 검증 실패 시 이번에 생성된 커밋만 `git revert --no-edit $applied`로 되돌립니다. 복구 후에도 감시와 수집기의 정상 가동을 확인합니다. 강제 초기화, 과거 파일 재업로드, 완료 이력 삭제는 하지 않습니다.

## 3. 보관 원본과 신규 접수 확인

- 별도 테스트 폴더에서 보관 HTML 또는 MHTML 본문을 읽고 모의 시트로 검증합니다. 261217-376은 상단 도란디자인과 12행을 확인합니다. 261218-215, 261218-216은 각 10행의 실제 상단 비고 원문과 원본 해시를 보고합니다. 보관 원본이 없으면 누락으로 표시합니다.
- 상단 비고가 있으면 신규 원본 JSON 최상위에 header_note, 견적접수 완료행 D열 JSON에 header_note 및 header_sha256이 있어야 합니다. 상단이 비어 있으면 두 필드는 생략합니다. 품목별 note와 행 수, 기존 코드 축약 결과는 유지합니다.
- 검증 통과 후 기존 운영 방식으로 수집기와 감시를 재시작합니다. 다음 신규 견적에서 완료행 1건과 중복 없는 업로드를 확인합니다. 실시간 신규 자료가 아직 없으면 검증 대기로 표시합니다.
- 운영 적용 전후 커밋, 테스트 결과, 과거 3건 상단 비고, 감시 상태 및 신규 견적 검증 결과를 회신합니다. 과거 접수분 보정과 ERP 등록은 중앙 Mac에서 별도로 처리합니다.
