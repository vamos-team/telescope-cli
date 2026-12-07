"""단축키 표(T13 요구 7). 임의로 정한 값이다. 키마다 화면의 동작 이름과 설명, 부르는 `ops` 함수를 적는다."""

from __future__ import annotations

#: (키, 동작 이름, 설명, 부르는 ops 함수)
KEYS: tuple[tuple[str, str, str, str], ...] = (
    ("tab", "focus_next", "칸 옮기기", "-"),
    ("enter", "expand", "고른 마디나 주장 펼치기(claim --tree)", "claims.claim_show"),
    ("a", "node_add", "마디 추가", "agenda.add"),
    ("e", "node_edit", "마디 고치기", "agenda.edit"),
    ("h", "node_hold", "마디 보류", "agenda.hold"),
    ("d", "node_drop", "마디 빼기(보류로 남음)", "agenda.drop"),
    ("o", "node_reopen", "마디 다시 열기", "agenda.reopen"),
    ("w", "watch", "지켜보기 표시와 해제", "agenda.watch"),
    ("y", "yes", "받아들이기 / 승인 / 확인", "claims.accept, session.approve"),
    ("n", "no", "기각 / 거절 / 취소", "claims.reject, session.deny"),
    ("p", "premise", "사용자 전제 적기", "claims.premise"),
    ("r", "run", "조사 이어 가기", "session.run"),
    ("s", "stop", "조사 멈추기", "session.stop"),
    ("m", "switch", "전송 모드 바꾸기(확인받는다)", "session.switch"),
    ("x", "export", "보고서 내보내기", "session.export"),
    ("b", "toggle_bounds", "경계 보기와 근거 보기 사이 바꾸기", "session.bounds_view"),
    ("slash", "command", "명령 입력", "-"),
    ("question_mark", "help", "단축키 목록", "-"),
    ("q", "quit", "닫기", "-"),
)


def help_lines() -> list[str]:
    return [f"{k:>13}  {desc}  ({fn})" for k, _, desc, fn in KEYS]


__all__ = ["KEYS", "help_lines"]
