# T07. 관계 추출과 근거 확인

## 목표

문서 한 건에서 개체와 관계를 뽑아, 근거 문구가 원문에 있는 것만 그래프에 추가한다.

## 만들 파일

- `src/telescope_cli/extract/rules_dart.py`, `llm_extract.py`, `verify.py`
- `prompts/default/extract_relations.md`
- `cli.py`에 `extract` 명령
- `tests/test_extract_rules.py`, `tests/test_extract_llm.py`, `tests/test_verify.py`

## 요구 사항

1. 공통 출력: 추출 결과는 `Proposed` 목록이다. `Proposed`는 관계 종류, src와 dst의 이름·종류·고유번호(있으면), `attrs`, 근거(`doc_id`, `section_id`, `quote`), `method`를 가진다.
2. `rules_dart.py` (형식이 정해진 공시 항목)
   - 대상 항목과 뽑는 관계:

     | 항목 | 관계 |
     |---|---|
     | 계열회사 현황 | `affiliate` |
     | 타법인 출자 현황 | `owns` (`attrs.ratio`) |
     | 최대주주 현황 | `owns` |
     | 주요 매출처, 주요 고객 | `supplies` |
     | 주요 원재료 매입처 | `supplies` |
     | 특수관계자 거래 주석 | `affiliate` 또는 `supplies` |

   - 구역은 `sections.jsonl`의 `title`로 찾는다. 틀의 `section_hints`와 같은 문자열 목록을 쓴다.
   - 표 구역은 행 단위로 읽는다. 회사 이름이 든 칸과 비율이 든 칸을 머리 행의 이름으로 정한다.
   - `quote`는 그 행의 텍스트 그대로다.
   - 실제 공시 표본으로 항목의 구조를 확인하고 규칙을 쓴다(03의 U4). 확인한 표본의 접수번호와 관찰한 구조를 이 파일 아래 "관찰 기록"에 적는다. 표본을 받을 수 없으면 직접 지은 표본으로 규칙을 만들고 그 사실을 적는다.
3. `llm_extract.py` (서술 문장)
   - 규칙이 처리한 구역은 건너뛴다.
   - 대상 구역 선택: 구역 텍스트에 그래프의 노드 이름·별칭이나 T04의 후보 용어가 있는 구역만 모델에 보낸다. 문서 전체를 보내지 않는다.
   - 한 번의 호출에 구역 하나를 넣는다. 구역이 길면 문장 경계에서 나누고, 조각마다 구역 제목을 붙인다.
   - 입력: 문서 정보(회사, 발행일), 구역 제목과 텍스트, 허용되는 노드 종류와 관계 종류(이름, 방향, 뜻).
   - 출력 스키마: 관계 목록. 항목마다 `type`, `src{name,type}`, `dst{name,type}`, `quote`, `attrs`.
   - 프롬프트에 넣을 규칙: 본문에 적힌 관계만 뽑는다. `quote`는 본문에서 글자 그대로 복사한다. 종류 목록에 없는 관계는 내지 않는다. 관계가 없으면 빈 목록을 낸다.
4. `verify.py`: `Proposed` 하나를 받아 그래프에 추가하거나 거부한다.

   | 확인 | 실패하면 |
   |---|---|
   | `quote`가 그 구역 텍스트에 그대로 있는가. 비교 전에 양쪽의 공백을 하나로 줄인다 | `quote_not_found` |
   | `quote` 안에 src와 dst의 이름이 있는가. 문서 주체를 가리키는 말("동사" 등)은 그 회사 이름으로 본다 | `quote_not_found` |
   | 관계 종류와 노드 종류의 조합이 `schema`에서 허용되는가 | `unknown_type` |
   | 근거 문서의 발행일이 `as_of` 이전인가 | `after_as_of` |
   | src와 dst가 서로 다른 노드인가 | `unresolved_entity` |

   - 이름은 T05의 `resolve`로 노드를 찾고, 없으면 새 노드를 만든다. `suggest`에 후보가 있으면 새 노드를 만들되 `needs_review: true`를 붙인다.
   - 같은 `(type, src, dst, doc_id, section_id)`가 이미 있으면 추가하지 않는다. 규칙과 모델이 같은 관계를 냈으면 규칙의 것만 남긴다.
5. `tele extract <doc_id>|--all [--rules-only]`: 추가된 수와 거부된 수를 사유별로 출력한다.

## 하지 않을 것

- 근거 문구를 고치거나 비슷한 문구로 대신 맞추지 않는다. 글자 그대로 일치하지 않으면 거부한다.
- 모델에게 노드 식별자나 고유번호를 내게 하지 않는다. 이름만 받는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_extract_rules.py tests/test_extract_llm.py tests/test_verify.py
cd /tmp/demo && tele extract --all --rules-only && tele graph edges
```
테스트에는 다음 경우가 있어야 한다: 표 행에서 지분율 읽기, 원문에 없는 `quote` 거부, 이름이 `quote`에 없는 관계 거부, "동사"의 해석, 규칙과 모델의 중복 처리, 같은 문서를 두 번 추출해도 그래프가 늘지 않음.

## 관찰 기록

(구현하면서 채운다)
