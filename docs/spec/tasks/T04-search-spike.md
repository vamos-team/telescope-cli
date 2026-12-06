# T04. 검색과 급증 점수

## 목표

구역 텍스트를 ripgrep으로 검색하고, 기준선에 비해 두드러진 용어를 점수로 낸다.

## 만들 파일

- `src/telescope_cli/search/rg.py`, `tokenize.py`, `spike.py`
- `cli.py`에 `search`, `spike` 명령(확인용)
- `tests/test_rg.py`, `tests/test_tokenize.py`, `tests/test_spike.py`

## 요구 사항

1. `rg.py`
   - `search(ws, terms, docs=None) -> list[Hit]`: `docs/*/text/` 아래를 `rg --json`으로 검색한다. `Hit`은 `doc_id`, `section_id`, 일치 문구, 앞뒤 문맥을 가진다.
   - 용어는 고정 문자열로 넘긴다(`-F`). 정규식으로 해석되지 않아야 한다.
   - 용어 여러 개를 주면 구역별로 걸린 용어의 가짓수가 많은 순으로 정렬한다.
   - `as_of` 이후 발행 문서는 결과에서 뺀다.
   - ripgrep이 없으면 설치 방법을 알리고 실패한다.
2. `tokenize.py`
   - `terms(text) -> list[str]`: kiwipiepy로 명사를 뽑고, 이어진 명사는 하나의 용어로 합친다(예: 영업, 이익 → 영업이익). 한 글자 용어와 숫자만으로 된 용어는 버린다.
   - 영문과 숫자가 섞인 용어(5G, CapEx)는 그대로 둔다.
   - 불용어 목록을 파일로 두고 뺀다.
3. `spike.py`: 용어마다 세 가지 점수를 계산한다. 모두 클수록 두드러진다.

   | 점수 | 비교 대상 | 계산 |
   |---|---|---|
   | `peer` | 같은 산업의 다른 회사 문서 | 대상 회사 문서에서의 tf-idf. 문서 빈도는 워크스페이스 전체 문서로 센다 |
   | `time` | 같은 회사의 이전 기간 문서 | 기간별 상대 빈도의 로그 비. 0 나눗셈은 가산 평활로 막는다 |
   | `section` | 같은 문서의 다른 구역 | 한 구역에 몰린 정도. 용어의 구역별 빈도 분포에서 최대 비중 |

   - `time`은 양방향이다. 새로 생기거나 늘어난 용어는 양수, 사라지거나 줄어든 용어는 음수다. 후보에는 절댓값이 큰 순으로 넣고 방향을 함께 준다.
   - 비교 대상이 없으면(다른 회사 문서가 없음, 이전 기간이 없음) 그 점수는 `null`이다.
   - `candidates(ws, node_id, limit) -> list[Candidate]`: 세 점수를 합쳐 정렬한 목록. `Candidate`는 용어, 점수 셋, 합친 점수, 방향, 걸린 구역 목록을 가진다. 합치는 방법은 `null`이 아닌 점수의 표준화 값 중 최댓값으로 한다.
   - 이미 그래프의 노드 이름이나 별칭인 용어는 `is_known: true`로 표시한다.
4. 점수 계산은 결정적이어야 한다. 같은 입력이면 같은 순서가 나온다.

## 하지 않을 것

- 임베딩을 쓰지 않는다(03의 A3).
- 후보를 몇 개 쓸지는 여기서 정하지 않는다. T09가 정한다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_rg.py tests/test_tokenize.py tests/test_spike.py
cd /tmp/demo && tele spike --top 20
```
테스트에는 다음 경우가 있어야 한다: 특수문자가 든 검색어, 조사가 붙은 용어의 합치기, 한 회사에만 나오는 용어의 `peer` 점수, 사라진 용어의 음수 `time` 점수, 한 구역에 몰린 용어의 `section` 점수, 비교 대상이 없을 때의 `null`.
