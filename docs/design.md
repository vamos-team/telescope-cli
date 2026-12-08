# stella 설계 (한 쪽)

## 목적

1. 공개 데이터는 telescope에서 조회합니다. 새로 수집하거나 파싱하지 않습니다.
2. 사내 자료는 사용자 컴퓨터의 지정한 폴더에서만 읽습니다.
3. 사용자가 평소 말하듯 요청하면 에이전트가 두 곳에서 자료를 찾아 답하고, telescope 페이지에 정리합니다.
4. 사용자가 페이지를 직접 고치면, 에이전트가 그 상태를 읽고 다시 분석합니다.
5. 최종 목적은 분석과 검토로 의사결정을 돕는 것입니다.

## 구조

```
사용자 ── stella 대화 화면 ── Claude Code(에이전트) ── stella 도구 묶음 ── telescope 공개 API
                                        └─ 사내 자료 폴더(읽기만)          └─ telescope 페이지(브라우저)
```

- **대화 화면** (`internal/chat`): 질문을 받고, 에이전트가 하는 일을 한 줄씩 보여 주고, 답을 그립니다. 켜면 첫 화면에 연결 상태와 작업 중인 페이지(카드 구성, 함께 쓰는 사람)가 보이고, 로그인 전이면 그 자리에서 로그인(`/login`)과 폴더 설정(`/folder`, 목록을 펼쳐 가며 고름)을 합니다. `/new`는 새 페이지를 만들고 `/refresh`는 대화만 새로 시작합니다. 입력 칸은 위아래 선으로 감싸고, 그 아래 줄에 작업 중인 페이지의 이름과 번호가 보입니다. 답의 숫자와 사실에는 근거 번호가 붙고, 답 아래에 그 근거(어느 표의 어느 계정과 값, 어느 문서의 몇 쪽)를 telescope에서 다시 읽어 보여 줍니다. 번호가 가리키는 칸이나 대목이 없으면 그렇다고 알립니다.
- **페이지 화면** (`internal/view`): 터미널 안에서 작업 중인 페이지를 봅니다(`/view`). 메모마다 이어진 근거 카드를 묶어 보여 주고, 표와 문서를 낱말로 찾아 올리거나 카드를 지우고, 카드를 골라 질문합니다. 표 카드는 표 전체에서 고른 행을 칠해 볼 수 있고, 문서 안에서 찾은 낱말도 칠해 보입니다. 데이터는 telescope 페이지 그대로라 웹 화면과 같은 내용이 보입니다.
- **에이전트 연결** (`internal/agent`): 설치된 Claude Code를 화면 없이 부릅니다. 읽기 도구만 주고, 파일 쓰기와 명령 실행, 웹 접근은 막습니다. 대화는 번호로 이어 갑니다.
- **도구 묶음** (`internal/mcp`, `internal/tool`): 에이전트가 부르는 도구를 표준 입출력 MCP 서버로 내줍니다.
- **보고서** (`internal/report`): `/report`나 "보고서로 만들어 줘"라고 하면 혼자 열리는 HTML 파일 하나를 `~/Documents/stella`에 만들어 브라우저에 띄웁니다. 에이전트는 글과 구성(어느 자리에 어떤 그림과 표)만 정하고, 그림과 표의 숫자는 도구가 telescope에서 받아 정해진 틀에 채웁니다. 근거가 되는 표의 행과 칸, 원문의 구절을 칠해 보이고(원문에 없는 구절은 받지 않습니다), 글의 문장에서 그 근거로 가는 고리를 답니다. 끝에는 바탕이 된 페이지의 메모와 보고서에 실린 카드를 붙입니다. 밖에서 받아 오는 것이 없어 망이 막힌 곳에서도 열립니다.
- **telescope 호출** (`internal/api`, `internal/auth`, `internal/telescope`, `internal/canvas`): 사용자 토큰으로 공개 API를 부릅니다.
- **사내 자료** (`internal/local`): 지정한 폴더 안의 파일만 읽습니다.
- **설정과 비밀 값** (`internal/config`, `internal/keychain`): 설정(사내 자료 폴더, 보고서 폴더 등)은 `~/.config/stella/config.json`, 토큰은 키체인에 둡니다.

## 도구

| 묶음 | 도구 |
|---|---|
| 조회 | `search_filing_tables`, `get_filing_table`, `list_filing_tables`, `get_document_table`, `list_documents`, `get_document`, `list_document_units`, `get_document_unit`, `search_documents`, `find_in_document`, `list_metric_keys`, `get_dashboard` |
| 페이지 | `list_canvases`, `create_canvas`, `open_canvas`, `add_table_card`, `add_document_card`, `add_dashboard_card`, `add_memo`, `create_compare_card`, `link_cards`, `unlink_cards`, `move_card`, `remove_card`, `update_memo`, `send_canvas_events`, `canvas_changes`, `find_people`, `list_canvas_members`, `share_canvas` |
| 보고서 | `write_report` |
| 사내 자료 | `list_internal_files`, `read_internal_file`, `search_internal_files` (폴더를 정했을 때만) |

## 작업 중인 페이지

stella는 페이지 하나를 "작업 중"으로 기억합니다. 카드와 메모는 그 페이지에 올리고, 새 페이지는 사용자가 분명히 말했을 때만 만듭니다. `stella page`, `/page`로 바꿉니다.

## 하지 않는 것

- 수집, 파싱, 적재, 임베딩 (telescope가 합니다)
- 에이전트의 행동을 코드로 묶는 장치 (단계, 번호표, 주장 장부, 멈춤 기준)
- 자체 웹 화면과 따로 저장하는 페이지 (터미널 화면도 telescope 페이지를 그대로 읽고 씁니다). 보고서 파일은 내보낸 결과물일 뿐이고, stella가 다시 읽어 작업하지 않습니다
- telescope의 DB나 내부 경로에 직접 붙기

## telescope에 기대는 것

| 필요한 것 | 상태 |
|---|---|
| 문서 내용 검색 (`GET /api/v1/documents/search`) | 반영됨. `search_documents`가 씁니다. 그림을 모델이 읽은 쪽(일부 IR 자료)은 판독 표시가 붙은 채 검색 저장소에 들어 있어 평소 질문으로는 잘 나오지 않습니다. 그래서 질문 앞에 같은 표시를 붙여 한 번 더 찾아 합칩니다. telescope가 표시를 빼고 다시 적재하면 이 두 번째 검색을 없앱니다 |
| 계정별·분기별 수치와 계정 키 목록 | 지표 이름 목록은 반영됨(`list_metric_keys`). 주석 표는 아직 낱말로 찾지 못하고 주석 번호로만 엽니다 |
| 오래 유지되는 로그인 (리프레시 토큰) | 반영됨. 한 번 로그인하면 14일 동안 유지됩니다 |

## 알아 둘 것

- 에이전트는 파일을 직접 쓰지 못합니다. 보고서 파일은 도구가 정해진 폴더에만 씁니다. 사내 자료의 내용은 보고서에는 넣을 수 있고(첫머리에 표시됩니다), 페이지와 telescope 서버로는 보내지 않습니다.
- 보고서의 그림은 telescope가 주는 9종(SKT, KT, LGU+)만 그립니다. 그 밖의 내용은 표로 넣습니다. 사내 자료로 그림을 그리는 일은 나중에 합니다.
- 조회한 내용과 페이지의 카드·메모, 그리고 에이전트가 사내 자료 폴더에서 읽은 내용은 에이전트 모델(Claude)로 전송됩니다. 사내 자료는 telescope 서버로는 보내지 않습니다.
- 페이지 조작은 로그인한 사용자의 권한으로 기록됩니다.
- 이 도구의 예전 이름은 stela입니다. telescope는 페이지 변경의 출처를 `stela`라는 값으로 기록하므로(#561), 이름을 바꾼 뒤에도 `X-Client-Source: stela`를 그대로 보냅니다. 예전 이름의 설정 폴더와 키체인 값은 처음 켤 때 새 이름으로 옮깁니다.
- 페이지 공유는 소유자만 바꿀 수 있고, 초대는 수락 없이 바로 반영됩니다. 사람을 찾으면 이름, 부서, 직무가 에이전트 모델로 전송됩니다(사번은 보내지 않습니다).
- 숫자를 "조·억"으로 옮겨 말할 때 가벼운 모델은 틀릴 수 있습니다. 도구가 읽기 좋은 표기를 함께 주는 보완은 나중에 합니다.
- Claude Code가 없을 때 모델 API를 직접 부르는 방식은 아직 없습니다.
