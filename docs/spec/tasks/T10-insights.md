# T10. 인사이트

## 목표

그래프에서 네 종류의 인사이트 후보를 코드로 찾고, 모델이 요약 문장을 쓰고, 인용을 코드로 확인해서 저장한다.

## 만들 파일

- `src/telescope_cli/insight/detect.py`, `write.py`
- `prompts/default/write_insight.md`
- `cli.py`에 `insights`, `memo` 명령
- `tests/test_insight_detect.py`, `tests/test_insight_write.py`

## 요구 사항

1. `detect.py`: 종류마다 함수 하나. 모두 모델을 쓰지 않는다. 결과는 `Finding`(종류, 관련 노드, 관계 경로, 근거 목록, 점수)이다.

   | 종류 | 찾는 방법 |
   |---|---|
   | `hidden_link` | 대상 회사에서 다른 회사·기관까지 두 단계 이상의 경로가 있고 직접 관계는 없는 경우. 경로의 관계들이 서로 다른 문서에서 나온 것만 남긴다 |
   | `unfilled_gap` | T08의 빈자리 중 수집을 한 번 이상 시도했는데도 채워지지 않은 것 |
   | `change` | 같은 `(type, src, dst)`가 이전 기간의 문서에는 있고 최근 기간의 같은 종류 문서에는 없는 경우와 그 반대. `owns`는 `attrs.ratio`의 변화도 본다 |
   | `conflict` | 같은 `(type, src, dst)`와 같은 기간에 대해 `source`가 다른 근거의 `attrs`가 다른 경우. 내부 자료에만 있고 공시에는 없는 관계도 포함한다 |

   - `hidden_link`의 경로 양식을 제한한다. 기본 양식:
     - 대상 `supplies` X, X `affiliate` 또는 `owns` 경쟁사
     - 대상의 공급자와 경쟁사의 공급자가 같은 회사
     - 대상의 고객 X `owns` 또는 `affiliate` 대상의 다른 고객
     양식은 목록으로 두어 추가할 수 있게 한다.
   - `change`는 비교할 두 기간의 문서가 모두 적재된 경우에만 낸다. 한쪽 문서가 없어서 관계가 안 보이는 것을 변화로 내지 않는다.
   - 점수: 대상 회사와의 거리가 가까울수록, 근거 문서가 최근일수록, `method: rule`인 관계가 많을수록 높다. 점수순으로 정렬한다.
   - 메모(`memos.jsonl`)의 `target`과 관련된 `Finding`은 맨 위로 올린다.
2. `write.py`
   - `write(llm, finding) -> Insight`: `Finding`의 경로와 근거 문구를 주고 한 문장 요약을 받는다.
   - 출력 스키마: `summary`(문장), `citations`(근거 번호 목록).
   - 프롬프트에 넣을 규칙: 주어진 근거에 있는 사실만 쓴다. 근거에 없는 수치, 원인, 전망을 쓰지 않는다. 추측 표현을 쓰지 않는다.
   - 확인(코드): `citations`가 주어진 근거 번호 안에 있는가. `summary`에 나온 숫자가 인용한 근거 문구에 있는가. `summary`에 나온 회사 이름이 경로의 노드 이름이나 별칭인가. 실패하면 사유를 알려 한 번 다시 부르고, 또 실패하면 요약 없이 경로와 근거만 저장한다(`summary: null`).
   - 02의 형식으로 `insights/<run_id>.jsonl`에 저장한다.
3. `tele insights [--kind …] [--top N] [--json]`
   - 실행 기록을 새로 시작해 찾기와 쓰기를 한다. `--no-llm`이면 요약 없이 찾기만 한다.
   - 출력: 종류, 요약, 경로(노드 이름과 관계 종류를 화살표로), 근거(문서 제목, 구역 제목, 문구).
4. `tele memo add "<글>" [--node <이름>|--doc <doc_id>]`, `tele memo list`.

## 하지 않을 것

- 모델에게 인사이트를 찾게 하지 않는다. 모델은 찾은 것을 문장으로 쓰기만 한다(03의 A9).
- 근거 경로 없는 인사이트를 내지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_insight_detect.py tests/test_insight_write.py
cd /tmp/demo && tele insights --no-llm --top 10
```
테스트에는 다음 경우가 있어야 한다: 서로 다른 문서에서 나온 두 단계 경로 찾기, 같은 문서 안의 경로 제외, 한쪽 기간 문서가 없을 때 `change`를 내지 않음, 지분율 변화, 내부 자료와 공시의 불일치, 근거에 없는 숫자가 든 요약의 거부, 메모와 관련된 결과의 우선 정렬.
