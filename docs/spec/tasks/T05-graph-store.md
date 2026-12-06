# T05. 그래프 저장과 조회

## 목표

노드와 관계를 추가 전용 파일에 쌓고, 메모리 그래프로 올려 이웃, 경로, 시점별 조회를 한다.

## 만들 파일

- `src/telescope_cli/graph/schema.py`, `store.py`, `resolve.py`, `query.py`
- `cli.py`에 `graph` 명령
- `tests/test_graph_store.py`, `tests/test_graph_resolve.py`, `tests/test_graph_query.py`

## 요구 사항

1. `schema.py`: 02의 노드 종류와 관계 종류를 한곳에 정의한다. 관계마다 허용되는 src·dst 노드 종류, 방향 유무를 가진다. 다른 모듈은 종류 이름을 문자열로 직접 쓰지 않고 여기서 가져온다.
2. `store.py`
   - `add_node`, `add_edge`: 02의 형식으로 한 줄을 추가한다. 형식과 종류를 검증하고, 틀리면 추가하지 않고 예외를 낸다.
   - 방향 없는 관계(`affiliate`, `competes`)는 `src < dst`가 되게 정렬해서 저장한다.
   - `reject(edge, reason)`: `rejected.jsonl`에 추가한다.
   - `load(ws, as_of=None) -> Graph`: 파일을 읽어 networkx `MultiDiGraph`로 올린다. `supersedes`로 대체된 줄은 뺀다. `as_of`를 주면 그 이후 발행 근거의 관계를 뺀다.
   - 파일 쓰기는 한 줄 단위로 끝까지 쓰고 닫는다. 중간에 멈춰도 반쪽 줄이 남지 않게 한다.
3. `resolve.py` (같은 개체 합치기)
   - `resolve(name, type, corp_code=None) -> node_id | None`
   - 순서: ① `corp_code`가 같으면 그 노드. ② `aliases.json`에 있으면 그 노드. ③ 정규화한 이름이 같으면 그 노드. ④ 없으면 `None`.
   - 이름 정규화: 공백 제거, 법인 표기 제거(주식회사, ㈜, (주), Co., Ltd., Inc.), 영문 소문자화, 전각 문자를 반각으로.
   - `suggest(name, type) -> list[node_id]`: 정규화한 이름이 포함 관계이거나 글자가 조금만 다른 노드를 후보로 준다. 자동으로 합치지 않는다. 사용자가 확정하면 `aliases.json`에 넣는다.
   - "동사", "당사", "회사"처럼 문서의 주체를 가리키는 말은 그 문서의 `corp_code` 노드로 푼다.
4. `query.py`
   - `neighbors(g, node_id, types=None, direction="both")`
   - `paths(g, src, dst, max_hops)`: 관계의 방향을 무시하고 찾되, 결과에 각 관계의 원래 방향을 남긴다.
   - `edges_by_period(g, src, type, dst)`: 같은 관계의 기간별 근거 목록.
   - `distance(g, targets) -> dict[node_id, int]`: 대상 회사에서 각 노드까지의 단계 수. 깊이 한도에 쓴다.
5. `tele graph nodes|edges|neighbors <이름>|path <이름> <이름>`: 표로 출력한다. `--json`을 주면 JSON으로 낸다.

## 하지 않을 것

- 파일을 덮어쓰거나 줄을 지우지 않는다.
- 이름이 비슷하다는 이유만으로 노드를 자동으로 합치지 않는다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_graph_store.py tests/test_graph_resolve.py tests/test_graph_query.py
```
테스트에는 다음 경우가 있어야 한다: 허용되지 않는 종류 조합 거부, 방향 없는 관계의 정렬, `supersedes`로 대체된 줄 제외, `as_of` 거르기, 법인 표기가 다른 이름의 합치기, 비슷한 이름의 후보 제안(자동 합치기 없음), 두 단계 경로 찾기.
