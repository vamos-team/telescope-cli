# T06. 모델 어댑터와 실행 기록

## 목표

어떤 모델이든 같은 함수 모양으로 부르고, 모든 호출이 실행 기록에 남는다.

## 만들 파일

- `src/telescope_cli/llm/base.py`, `openai_compat.py`, `json_repair.py`
- `src/telescope_cli/runlog.py`
- `prompts/default/`의 네 파일(빈 틀. 내용은 T07, T08, T09, T10에서 채운다)
- `tests/test_llm.py`, `tests/test_json_repair.py`, `tests/test_runlog.py`

## 요구 사항

1. `base.py`
   - `LLM = Callable[[list[dict], dict], Any]`: `(messages, JSON 스키마) → 파싱한 JSON`.
   - `load_prompt(ws, step) -> (text, hash)`: `tele.toml`의 `prompts` 폴더에서 `<step>.md`를 읽는다. 워크스페이스 기준 상대 경로가 없으면 레포의 `prompts/`에서 찾는다. `NOTES.md`가 비어 있지 않으면 끝에 붙인다. 해시는 붙이기 전 프롬프트 파일 내용으로 계산한다.
   - `call_json(llm, system, data, model_cls, check=None, log=None) -> model_cls`
     - 입력 `data`는 JSON 문자열로 사용자 메시지에 넣는다.
     - 출력을 pydantic 모델로 검증한다. 모양이 틀리거나 `check`가 사유를 돌려주면 그 사유를 알려 **한 번** 다시 부른다. 또 틀리면 `LLMOutputError`.
     - 호출마다 `log`에 `llm_call` 사건을 남긴다.
   - `get_llm(ws) -> LLM`: `tele.toml`의 모델 별칭을 사용자 설정에서 찾아 어댑터를 만든다. 모델이 `external = true`이고 워크스페이스가 `allow_external = false`이면 호출 전에 실패한다.
2. `openai_compat.py`
   - `/chat/completions`를 httpx로 직접 부른다. openai 패키지를 쓰지 않는다.
   - 모델 설정의 `json_schema`가 참이면 `response_format`에 JSON 스키마를 넣는다. 거짓이면 넣지 않고, 시스템 메시지 끝에 스키마와 "JSON만 출력" 지시를 붙인다.
   - 시간 제한과 연결 오류·429·5xx에 대한 한 번의 재시도를 둔다.
   - 응답의 토큰 수가 있으면 돌려준다. 없으면 `null`.
   - 오류 메시지와 기록에 키를 남기지 않는다. 상태 코드와 오류 종류만 남긴다.
3. `json_repair.py`: 모델 출력 문자열에서 JSON을 꺼낸다.
   - 코드 블록 표시 제거, 앞뒤 설명 문장 제거(첫 `{` 또는 `[`부터 짝이 맞는 끝까지), 끝의 쉼표 제거.
   - 고칠 수 없으면 원문 문자열을 그대로 돌려준다. 그러면 `call_json`의 검증이 실패 사유를 만들어 다시 부른다.
4. `runlog.py` (02의 실행 기록)
   - `RunLog.start(ws, model, prompt_hashes, limits)`: `run_id`를 발급하고 첫 줄을 쓴다.
   - `event(name, **fields)`: 한 줄 추가. 시각을 자동으로 붙인다.
   - `llm_call`에는 메시지 전체와 출력 전체를 남긴다. 키와 인증 헤더는 넣지 않는다.
   - `end(stop_reason)`.
5. 테스트용 `FakeLLM`: 미리 정한 응답을 순서대로 돌려주고 받은 메시지를 기억한다. `tests/`에서 공용으로 쓴다.

## 하지 않을 것

- OpenAI 호환이 아닌 공급자용 어댑터를 만들지 않는다(03의 A11).
- 스트리밍, 도구 호출 기능을 쓰지 않는다. 모델은 JSON을 내는 함수로만 쓴다.

## 완료 확인

```bash
.venv/bin/pytest -q tests/test_llm.py tests/test_json_repair.py tests/test_runlog.py
```
테스트에는 다음 경우가 있어야 한다: 형식이 틀린 출력의 한 번 재시도와 두 번째 실패, `check` 사유 전달, 코드 블록으로 감싼 JSON 꺼내기, 외부 전송이 막힌 워크스페이스에서 외부 모델 호출 거부, 실행 기록에 키가 없는지 확인.
