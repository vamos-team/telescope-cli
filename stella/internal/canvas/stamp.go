package canvas

import "errors"

// 도장(#763, 화면 #245): telescope 웹 화면에서 사용자가 페이지에 찍는 반응 표시다. 카드 종류는 stamp 이고
// {stamp, createdBy, x, y} 만 있다. 근거가 아니고, 서버는 도장에 선(add_link)이나 카드 메모(set_card_memo)를 받지 않으며(400 C001),
// 남이 찍은 도장을 옮기거나 지우면 묶음 전체를 거절한다(403 K005). stella 는 도장을 읽기만 하고 찍지 않는다.

// stampNames 는 도장 값의 이름이다(telescope frontend stores/stamps.ts 의 STAMP_NAMES 와 같다).
var stampNames = map[string]string{
	"best": "최고예요", "like": "좋아요", "meh": "별로예요", "important": "중요", "review": "검토 요청",
	"attention": "주목", "checked": "확인 완료", "fix": "수정 필요", "idea": "아이디어", "thanks": "고마워요",
}

// IsStamp 는 도장 카드 종류인지 본다.
func IsStamp(kind string) bool { return kind == "stamp" }

// StampName 은 도장 값의 이름이다. 모르는 값은 그대로 돌려준다.
func StampName(v string) string {
	if n := stampNames[v]; n != "" {
		return n
	}
	return v
}

// stampNote 는 도장 카드에 붙여 에이전트에게 알리는 말이다.
const stampNote = "사용자가 telescope 웹 화면에서 찍은 반응 도장입니다. 근거가 아니며, 선으로 잇거나 메모를 달 수 없고, stella 는 도장을 찍거나 옮기거나 지우지 않습니다. 어느 카드에 찍었는지는 좌표가 가까운 카드로 짐작할 뿐입니다."

// errStampAdd 는 도장을 찍으려 할 때 알리는 말이다.
const errStampAdd = "도장은 사용자가 telescope 웹 화면에서 찍는 반응 표시라 stella 는 찍지 않습니다"

// errStampTouch 는 도장을 옮기거나 지우려 할 때 알리는 말이다. 서버는 사용자 본인이 찍은 도장은 허용하지만(K005 는 남의 도장만) stella 는 손대지 않는다.
const errStampTouch = "도장은 사용자가 telescope 웹 화면에서 찍은 반응 표시라 stella 는 옮기거나 지우지 않습니다. 필요하면 사용자에게 웹 화면에서 직접 하도록 알려 주세요"

// errStampLink 는 도장에 선을 이으려 할 때 알리는 말이다.
const errStampLink = "도장은 사용자의 반응 표시라 선으로 잇지 않습니다. 도장 옆의 카드를 이어 주세요"

// refuseStamp 는 telescope 페이지에서 고른 카드 가운데 도장이 있으면 거절한다. 내 컴퓨터 페이지에는 도장이 없다.
func refuseStamp(d *detail, cardIDs ...string) error {
	for _, x := range cardIDs {
		if c := findCard(d, x); c != nil && IsStamp(str(c, "kind")) {
			return errors.New(errStampTouch)
		}
	}
	return nil
}
