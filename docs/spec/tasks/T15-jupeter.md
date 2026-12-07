# T15. 예측모델 Jupeter-v1.1 (첫 버전 뒤의 과제)

## 목표

예측모델 Jupeter-v1.1을 연결 장치로 붙여, 애널리스트 예측의견(투자의견, 목표가 방향, 실적 서프라이즈, 다룰 의제, 근거 유형)을 워크스페이스의 문서로 남긴다. 이 의견은 두 곳에서만 쓴다. 아젠다를 세울 때 의제 후보로, 추정을 낼 때 견줄 예측으로 쓴다. 추정이 예측과 어긋나면 코드가 그 차이를 보고에 드러내 근거 없이 지어낸 추정을 견제한다(00의 "첫 버전 뒤의 과제", 03의 D23).

예측은 사실이 아니다. 예측에서 나온 주장은 "예측모델이 낸 전망"으로만 쓰고, 다른 주장의 참·거짓을 판정하지 않는다.

선행: T14, 시험 시간 연산 과제, 사후학습 데이터 생성 과제. 뒤의 두 과제는 작업 파일이 아직 없다(03의 U49). 두 과제가 끝나기 전에는 시작하지 않는다.

시작할 때 먼저 할 일: 아래 "명세에 먼저 넣을 것"을 02와 03에 넣고, 이 파일의 기본안 가운데 바뀐 것을 03의 U50에 적는다.

## 명세에 먼저 넣을 것

Jupeter만을 위한 갈래를 코드에 두지 않는다. 아래는 모두 연결 장치의 이름과 상관없는 일반 장치로 넣고, 예측 문서인지는 문서 속성으로만 가린다.

- 02 `meta.json`의 `attrs`에 `forecast`(예측 문서면 `true`, 아니면 `false`)와 `author_name`(말한 주체의 이름. 없으면 `null`)을 더한다. 연결 장치가 채운다.
- 02 연결 장치 목록에 `jupeter`를 더한다. `format`은 U25와 같은 방식(`raw/`에 출력 JSON, 코드가 바꾼 표 XML을 `xml_generic`으로 적재)이다.
- 02 `meta.json`의 `label` 행과 03의 A23에, 입력으로 문서를 만드는 연결 장치의 표시 규칙을 더한다: 문서의 표시는 입력에 쓴 주장, 대상 개체의 `label`, 쓴 식별자의 `code_labels`, 쓴 지식 묶음의 `label`을 합친 값이다.
- 01 연결 장치 규약에 `external`(밖으로 나가는가)을 더한다. `actions.source`는 이 값이 거짓인 장치의 호출을 외부 전송으로 세지 않는다(`calls.jsonl`의 `external: false`). 모델 파일 받기는 설치 단계의 일이고 행동이 아니다.
- 01의 사실 확인과 02 fact의 "확인"에 규칙 하나를 더한다: 문서의 `attrs.forecast`가 `true`이면 그 문서에서 나온 사실의 `nature`는 `outlook`, `speaker`는 `third_party`여야 한다. 아니면 새 사유 `forecast_nature`로 탈락한다(02 `rejected.jsonl`의 사유 목록에 더한다). `not_fact_eligible`의 뜻은 넓히지 않는다.
- 01 보고 문장 규칙 8의 머리말에서 `{말한 주체}`는 문서의 `attrs.author_name`이 있으면 그 이름, 없으면 `speaker`의 이름이다. `report/check.py`가 이 규칙을 가진다.
- 01 걸음 표의 `plan`과 `estimate` 입력에 "같은 대상의 예측 문서(`attrs.forecast`)에서 나온 참고 항목"을 더하고, `prompts/default/plan.md`, `estimate.md`에 그 항목의 뜻(사실이 아님, 고를 의무 없음)을 적는다.
- 02 지식 묶음에 계정 대응 필드(`accounts`: 계정 이름 → 항목 이름 목록)를 더하고 03의 A27을 고친다. 표시는 묶음의 `label`이다.
- 00, 01 원칙 11, 03 D23에 "Jupeter는 연결 장치와 위의 일반 장치로만 붙는다"를 적는다. 위 장치는 예측 문서가 없으면 아무 일도 하지 않는다.

## 만들 파일

- `src/telescope_cli/connectors/jupeter.py`
- 고치는 파일: `connectors/base.py`(등록, `external` 속성), `actions/source.py`(`external` 속성), `ledger/verify.py`(위의 규칙), `ledger/conflict.py`(추정과 예측의 견주기), `steps/plan.py`와 `steps/estimate.py`(묶음 입력), `prompts/default/plan.md`, `estimate.md`, `report/check.py`(머리말), `report/build.py`("예측 의견과 다름"), `packs.py`(`accounts`), `config.py`(`[connectors.jupeter]`), `pyproject.toml`(선택 설치 묶음 `jupeter`)
- `tests/test_connectors_jupeter.py`, `tests/test_ledger_forecast.py`, `tests/fixtures/jupeter/`(가짜 예측기의 출력. 지어낸 회사와 수치만)

## 요구 사항

1. 실행
   - Jupeter는 모델 별칭이 아니다. (메시지, 스키마) → JSON의 자리에 넣지 않고, 연결 장치가 파이썬 함수로 부른다. 모델 파일은 선택 설치 묶음(`pip install telescope-cli[jupeter]`)과 사용자 설정 `[connectors.jupeter]`(모델 저장소와 고정 커밋, 캐시 경로)로 받는다.
   - 설치되지 않았거나 설정이 없으면 `can_find`가 거짓이고, 루프와 보고는 Jupeter 없이 같은 방식으로 돈다.
   - 이 컴퓨터에서 돈다. 연결 장치의 `external`이 거짓이므로 `internal` 입력도 받는다. 출력 문서의 표시는 입력에 쓴 주장, 대상 개체의 `label`, `stock_code`의 `code_labels`, 계정 대응을 가져온 지식 묶음의 `label`을 합친 값이다(제목에 개체 이름이 들어간다).
2. 입력 조립(코드만 한다. 모델을 부르지 않는다)
   - 대상은 `codes`에 `stock_code`가 있는 회사 개체 하나다. 없으면 `can_find`가 거짓이다. T08의 식별자 찾기가 후보를 확정할 때 종목 코드가 있으면 `stock_code`로 함께 넣는다.
   - 재무 격자(분기 × 16계정)는 장부의 현재 판 수치 사실에서만 채운다. `nature`가 `actual`이고, `attrs.forecast`가 아닌 문서에서 나왔고, 속성에 `unknown`이 없고, 기간이 그 분기이며, 발행일이 `as_of` 이전인 사실만 쓴다. 예측이 예측을 입력으로 먹지 않게 한다. 칸마다 쓴 주장 번호를 남긴다. 찾지 못한 칸은 `null`이다. 계정 이름과 항목의 대응은 지식 묶음의 `accounts`로 둔다(기본 묶음에 산업 이름을 넣지 않는다). 대응이 없으면 그 칸은 `null`이다.
   - 문서 조각, 주가, 직전 리포트는 첫 판에서 넣지 않는다(U50). 모델의 경고(`warnings`)를 그대로 문서에 남긴다.
   - 기준 시점은 워크스페이스의 `as_of`다.
3. 출력 저장(`fetch`)
   - 출력 JSON을 `raw/`에 그대로 두고, 코드가 결정적으로 바꾼 표 XML을 적재한다. 표는 투자의견(분류별 확률), 목표가 방향, 서프라이즈, 분석 종류, 의제 가중치(상위 8개), 근거 유형 확률, 입력에 쓴 칸과 주장 번호, 경고다.
   - 문서 정보: `connector`는 `jupeter`, 제목은 "예측모델 Jupeter-v1.1의 예측(<개체 이름>, <as_of>)", `published_date`는 `as_of`, `attrs`는 `author_role: third_party`, `primary: false`, `assurance: none`, `basis: unknown`, `forecast: true`다. `ref`는 모델의 고정 커밋과 입력 해시다.
   - 같은 입력이면 같은 원본이므로 다시 적재하지 않는다.
4. 사실로 적기
   - 예측 문서의 칸도 다른 표처럼 `pick_cells` 걸음과 `ledger.store.append`로만 장부에 들어간다. 확인 규칙(위 "명세에 먼저 넣을 것")에 따라 성격은 항상 `outlook`이다.
   - 보고에서는 01의 규칙 8대로 머리말이 붙고 `fact_stated`로 표시된다. 말한 주체는 문서의 `attrs.author_name`("예측모델 Jupeter-v1.1")이다. 계산에 들어가면 가정 포함이다.
5. 아젠다의 의제 후보
   - 대상 개체에 예측 문서가 있으면 `plan` 걸음의 묶음에 의제 가중치 상위 항목을 "애널리스트가 다룰 것으로 예측된 의제"라는 참고 항목으로 넣는다. 항목의 표시는 그 문서의 표시다. 모델은 이를 보고 하위 질문을 낼 수 있지만, 질문을 내야 할 의무는 없다. 새 마디 종류나 걸음을 만들지 않는다.
6. 추정과 견주기(할루시네이션 견제)
   - `estimate` 걸음의 묶음에 같은 대상의 예측 사실을 참고 항목으로 넣는다. 모델은 이를 `based_on`이나 `counter`의 근거로 고를 수 있다.
   - 추정이 장부에 들어가면 `ledger.conflict`가 같은 대상, 같은 기간의 예측 사실과 견준다. 예측 사실을 `based_on`이나 `deps`에 가진 추정은 자기 근거와 견주게 되므로 견주지 않는다. 무엇과 무엇의 방향을 견줄지(비교할 양, 기준값, 항목 대응)는 03의 U50에서 이 작업을 시작할 때 정한다. 정한 기준으로 반대이면 `marks.jsonl`에 `link`(`contradicts`), 같으면 `supports`를 적는다. 견줄 수 없거나(값이 `low`·`high`나 `label`뿐인 추정 포함) 기준이 정해지지 않았으면 아무것도 적지 않는다.
   - 보고에서 `contradicts`가 붙은 추정 옆에 코드가 "예측 의견과 다름"과 그 예측 사실의 번호를 붙인다. 추정을 지우거나 고치지 않는다. 판단은 사용자가 한다.
7. 표시와 전송
   - 예측 문서와 그 사실은 일반 문서와 같은 표시 규칙을 따른다. `internal` 입력으로 만든 예측은 가림 보기에서 가림 카드로만 보인다.

## 하지 않을 것

- Jupeter를 학습하거나 고치지 않는다. 입력 스키마를 바꾸지 않는다.
- 예측으로 마디를 닫거나, 사실을 기각하거나, 추정을 바꾸지 않는다. 예측은 판정자가 아니다.
- 주장의 종류, 마디의 종류, 걸음 종류, 행동을 더하지 않는다.
- 특정 회사, 산업의 계정 대응을 코드와 프롬프트에 넣지 않는다.
- 테스트에서 실제 모델을 받거나 돌리지 않는다. 가짜 예측기를 쓴다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_connectors_jupeter.py tests/test_ledger_forecast.py
```

테스트에는 다음 경우가 있어야 한다.

- 선택 설치가 없으면 `can_find`가 거짓이고, 같은 대본의 실행 결과가 Jupeter를 붙이기 전과 같음.
- 입력 격자의 모든 값이 장부의 현재 판 수치 사실에서 왔고, `as_of` 뒤의 사실과 속성이 `unknown`인 사실은 들어가지 않음. 칸마다 쓴 주장 번호가 문서에 남음.
- `internal` 사실을 입력에 쓰면 예측 문서가 `internal`이고, 가림 보기에서 내용이 보이지 않음.
- 예측 문서에서 `nature`를 `actual`로 적으려 하면 `forecast_nature`로 탈락함. 입력 격자에 `outlook` 사실과 예측 문서의 사실이 들어가지 않음.
- 보고에서 예측 사실에 머리말과 `fact_stated`가 붙고, 그 사실을 입력으로 한 계산이 가정 포함임.
- 방향이 반대인 추정에 `contradicts`와 "예측 의견과 다름"이 붙고, 같은 방향이면 `supports`, 견줄 수 없으면 아무것도 붙지 않음. 예측 사실을 `based_on`에 둔 추정에는 아무것도 붙지 않음. 추정 줄은 바뀌지 않음.
- `internal` 개체 이름이나 `internal` 지식 묶음으로 만든 예측 문서가 `internal`임.
- 같은 입력으로 두 번 부르면 문서가 늘지 않음.
