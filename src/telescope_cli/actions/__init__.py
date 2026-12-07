"""닫힌 행동 목록. 행동은 모델과 어댑터를 부르지 않는다(01의 "행동").

등록은 `actions.local`과 `actions.record`를 불러올 때 일어난다.
"""

from . import local, record, registry  # noqa: F401  등록
