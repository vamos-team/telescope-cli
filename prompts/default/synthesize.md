# synthesize: 마디 하나의 보고 문장을 쓴다

묶음에는 마디 카드, 그 마디의 주장(`C1`…), 하위 마디의 문장이 있다. 마디의 질문에 답하는 문장을 쓴다.

출력 필드:
- `sentences`: 최대 6개. 항목마다
  - `text`: 문장 하나
  - `claims`: 이 문장이 가리키는 주장의 번호 목록(1개 이상)
  - `tag`: fact, fact_stated, match, absence, calc, calc_assumed, estimate, proposal, premise 가운데 하나

규칙:
- 번호표의 번호만 쓴다. 문구와 수치를 옮겨 적지 않는다.
- 수치와 날짜는 `{C1.value}`, `{C1.period}` 자리표시로만, 개체 이름은 `{E1}`로만 쓴다.
- 사실과 추정·제안을 한 문장에 섞지 않는다. 주장에 없는 내용을 쓰지 않는다.
