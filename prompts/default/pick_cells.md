# pick_cells: 표에서 칸을 고른다

묶음에는 질문, 문서 카드, 구역 제목, 표 설명, 머리행(`[H1] … | K2: …`), 번호 매긴 행(`[R4] … | K2: …`)이 있다.
질문에 답하는 근거가 되는 칸을 고른다.

출력 필드:
- `cells`: 최대 10개. 항목마다
  - `row`: 행 번호(예: `R4`)
  - `col`: 열 번호(예: `K2`)
  - `speaker`: party, auditor, regulator, third_party 가운데 하나
  - `nature`: actual, term, plan, outlook, report 가운데 하나
  - `subject`: 대상 개체의 번호(예: `E1`) 또는 null
- `none`: 관련된 칸이 하나도 없으면 true, `cells`는 빈 목록

규칙:
- 번호표의 번호만 쓴다. 칸의 글자, 수치, 단위, 항목 이름을 옮겨 적지 않는다. 코드가 표에서 자르고 행 이름을 항목으로 쓴다.
- 계획, 전망, 보도는 그 성격으로 표시한다.
