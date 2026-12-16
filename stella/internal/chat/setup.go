package chat

import (
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// Account 는 지금의 로그인과 폴더 설정이다.
type Account struct {
	LoggedIn  bool
	User      string // 화면에 보일 이름
	Employee  string // 지난번에 로그인한 사번. 로그인 물음의 기본값으로 쓴다
	Dir       string // 사내 자료 폴더. 비면 쓰지 않는다
	ReportDir string // 보고서를 저장하는 폴더
}

// account 는 지금 상태를 돌려준다. 물어볼 곳이 없으면 처음 받은 값으로 로그인된 것으로 본다.
func (s *Session) account() Account {
	if s.Account != nil {
		return s.Account()
	}
	return Account{LoggedIn: true, User: s.User, Dir: s.Dir}
}

// choice 는 첫 화면에서 번호로 고르는 일 하나다.
type choice struct{ label, cmd string }

// choices 는 지금 상태에서 먼저 권할 일들이다. 첫 화면과 번호 입력이 함께 쓴다.
func choices(a Account, hasCanvas bool) []choice {
	if !a.LoggedIn {
		return []choice{{"로그인하기", "/login"}, {"사내 자료 폴더 정하기", "/folder"}}
	}
	var out []choice
	if hasCanvas {
		out = append(out, choice{"브라우저에서 페이지 열기", "/open"}, choice{"터미널에서 페이지 보기", "/view"}, choice{"다른 페이지로 바꾸기", "/page"})
	} else {
		out = append(out, choice{"내 페이지에서 고르기", "/page"})
	}
	out = append(out, choice{"새 페이지 만들기", "/new"})
	if a.Dir == "" || dirGone(a.Dir) {
		out = append(out, choice{"사내 자료 폴더 정하기", "/folder"})
	}
	return out
}

// dirGone 은 정해 둔 사내 자료 폴더를 지금 찾지 못하는지다(지워졌거나 외장 디스크가 빠짐). 그때 stella 는 사내 자료 없이 돈다.
func dirGone(dir string) bool {
	if dir == "" {
		return false
	}
	st, err := os.Stat(dir)
	return err != nil || !st.IsDir()
}

// shortcut 은 첫 화면의 번호를 명령으로 바꾼다. 번호가 아니면 빈 글이다.
func shortcut(line string, a Account, hasCanvas bool) string {
	list := choices(a, hasCanvas)
	if len(line) == 1 && line[0] >= '1' && int(line[0]-'0') <= len(list) {
		return list[line[0]-'1'].cmd
	}
	return ""
}

// secret 은 글자를 화면에 보이지 않고 한 줄을 받는다. 비밀번호를 받을 때 쓴다.
func (e *lineEditor) secret(prompt string) (string, bool) {
	fmt.Fprint(e.out, prompt)
	if e.tape != nil { // 물은 말만 적어 둔다. 친 값은 화면에도 기록에도 남기지 않는다
		e.tape.keep([]byte(prompt + "\n"))
	}
	if !e.raw() {
		line, err := e.in.ReadString('\n')
		return strings.TrimRight(line, "\r\n"), err == nil || line != ""
	}
	defer func() {
		e.restore()
		fmt.Fprintln(e.out)
	}()
	var buf []rune
	for {
		r, _, err := e.in.ReadRune()
		if err != nil {
			return "", false
		}
		switch r {
		case '\r', '\n':
			return string(buf), true
		case 0x03, 0x04, 0x1b:
			return "", false
		case 0x7f, 0x08:
			if len(buf) > 0 {
				buf = buf[:len(buf)-1]
			}
		default:
			if r >= 0x20 {
				buf = append(buf, r)
			}
		}
	}
}

// ask 는 감싸는 선 없이 한 줄을 받는다. def 가 있으면 빈 입력일 때 그 값을 쓴다.
func (s *Session) ask(ed *lineEditor, live bool, label, def string) (string, bool) {
	prompt := "  " + label + ": "
	if def != "" {
		prompt = "  " + label + " [" + def + "]: "
	}
	var line string
	var err error
	if live {
		ed.frame = nil
		line, err = ed.read(prompt)
	} else {
		fmt.Fprint(s.Out, prompt)
		line, err = ed.in.ReadString('\n')
	}
	line = strings.TrimSpace(line)
	if err != nil && line == "" {
		return "", false
	}
	if line == "" {
		line = def
	}
	return line, true
}

// loginTries 는 비밀번호가 틀렸을 때 다시 묻는 것까지 합친 횟수다.
const loginTries = 3

// login 은 대화 안에서 사번과 비밀번호를 받아 로그인한다. 비밀번호가 틀리면 사번은 두고 비밀번호만 다시 묻는다.
func (s *Session) login(ed *lineEditor, st style, live bool) bool {
	if s.Login == nil {
		s.note(st, noteInfo, "여기서는 로그인할 수 없습니다. 대화 밖에서 stella login 을 실행해 주세요.")
		return false
	}
	emp, ok := s.ask(ed, live, "사번", s.account().Employee)
	if !ok || emp == "" {
		s.note(st, noteInfo, "로그인하지 않았습니다.")
		return false
	}
	for try := 1; ; try++ {
		label := "  비밀번호: "
		if try > 1 {
			label = "  비밀번호를 다시 입력해 주세요 (Enter 만 치면 그만둡니다): "
		}
		pw, ok := ed.secret(label)
		if !ok || pw == "" {
			s.note(st, noteInfo, "로그인하지 않았습니다.")
			return false
		}
		p := s.spin(st, live, "로그인하고 있습니다", false)
		text, err := s.Login(emp, pw)
		p.quit()
		if err == nil {
			s.show(st, text)
			return true
		}
		s.note(st, noteErr, s.Explain(err))
		bad, offline := false, false
		if s.LoginIssue != nil {
			bad, offline = s.LoginIssue(err)
		}
		if offline {
			s.note(st, noteInfo, "연결 상태는 /status 로 확인합니다.")
		}
		if !bad || try >= loginTries {
			return false
		}
	}
}

// short 는 홈 폴더를 ~ 로 줄여 적는다.
func short(path string) string {
	home, err := os.UserHomeDir()
	if err == nil && home != "" {
		if path == home {
			return "~"
		}
		if strings.HasPrefix(path, home+string(filepath.Separator)) {
			return "~" + path[len(home):]
		}
	}
	return path
}

// subdirs 는 폴더 안의 하위 폴더 이름과 파일 수다. 숨김 폴더는 뺀다.
func subdirs(dir string) (names []string, files int) {
	list, err := os.ReadDir(dir)
	if err != nil {
		return nil, 0
	}
	for _, e := range list {
		if strings.HasPrefix(e.Name(), ".") || strings.HasSuffix(e.Name(), ".app") {
			continue // 숨김 폴더와 앱 꾸러미는 자료 폴더가 아니다
		}
		isDir := e.IsDir()
		if !isDir && e.Type()&os.ModeSymlink != 0 {
			if st, err := os.Stat(filepath.Join(dir, e.Name())); err == nil {
				isDir = st.IsDir()
			}
		}
		if isDir {
			names = append(names, e.Name())
		} else {
			files++
		}
	}
	sort.Strings(names)
	return names, files
}

// folderKinds 는 정할 수 있는 폴더의 종류다.
var folderKinds = []struct{ key, name, about string }{
	{"internal", "사내 자료 폴더", "에이전트가 이 폴더의 파일만 읽습니다"},
	{"report", "보고서를 저장할 폴더", "/report 로 만든 파일이 여기에 저장됩니다"},
}

// folder 는 폴더를 정한다. 적은 경로가 있으면 사내 자료 폴더로 바로 정하고, 없으면 목록에서 펼쳐 가며 고른다.
func (s *Session) folder(ed *lineEditor, st style, live bool, arg string) {
	if s.SetFolder == nil {
		s.note(st, noteInfo, "여기서는 폴더를 정할 수 없습니다.")
		return
	}
	set := func(kind, dir string) {
		text, err := s.SetFolder(kind, dir)
		if err != nil {
			s.note(st, noteErr, s.Explain(err))
			return
		}
		s.show(st, text)
	}
	if arg != "" {
		set("internal", arg)
		return
	}
	a := s.account()
	now := map[string]string{"internal": a.Dir, "report": a.ReportDir}
	if !live {
		for _, k := range folderKinds {
			v := now[k.key]
			if v == "" {
				v = "정하지 않음"
			}
			fmt.Fprintf(s.Out, "  %s: %s\n", k.name, short(v))
		}
		s.note(st, noteInfo, "사내 자료 폴더는 /folder <경로> 로 정합니다. 쓰지 않으려면 /folder none 을 입력합니다.")
		return
	}
	// 어떤 폴더를 정할지 고른다.
	var kinds []Page
	for _, k := range folderKinds {
		v := now[k.key]
		if v == "" {
			v = "정하지 않음"
		}
		kinds = append(kinds, Page{ID: k.key, Name: k.name, Info: "지금: " + short(v)})
	}
	ed.hint = "↑↓ 고르기 · Enter 정하기 · q 그만두기"
	defer func() { ed.hint = "" }()
	ki := ed.pick("어떤 폴더를 정할까요?", kinds, "")
	if ki < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return
	}
	kind := folderKinds[ki]
	// 먼저 자주 쓰는 곳을 보이고, 고르면 그 안을 펼친다.
	home, _ := os.UserHomeDir()
	var start []Page
	add := func(name, dir string) {
		if dir == "" {
			return
		}
		if st, err := os.Stat(dir); err != nil || !st.IsDir() {
			return
		}
		for _, p := range start {
			if p.ID == dir {
				return
			}
		}
		start = append(start, Page{ID: dir, Name: name, Info: short(dir)})
	}
	add("지금 정해진 폴더", now[kind.key])
	if home != "" {
		add("문서", filepath.Join(home, "Documents"))
		add("바탕화면", filepath.Join(home, "Desktop"))
		add("내려받기", filepath.Join(home, "Downloads"))
		add("홈", home)
	}
	if wd, err := os.Getwd(); err == nil {
		add("지금 터미널이 있는 폴더", wd)
	}
	if kind.key == "internal" && now["internal"] != "" {
		start = append(start, Page{ID: "none", Name: "사내 자료를 쓰지 않기", Info: "폴더 설정을 지웁니다"})
	}
	i := ed.pick(kind.name+"를 고릅니다. "+kind.about+". 어디에서 찾을까요?", start, now[kind.key])
	if i < 0 {
		s.note(st, noteInfo, "바꾸지 않았습니다.")
		return
	}
	if start[i].ID == "none" {
		set(kind.key, "none")
		return
	}
	dir := start[i].ID
	for {
		names, files := subdirs(dir)
		items := []Page{{ID: "\x00here", Name: "✓ 이 폴더로 정하기", Info: fmt.Sprintf("폴더 %d개, 파일 %d개", len(names), files)}}
		if parent := filepath.Dir(dir); parent != dir {
			items = append(items, Page{ID: "\x00up", Name: "↑ 위 폴더로", Info: short(parent)})
		}
		for _, n := range names {
			items = append(items, Page{ID: n, Name: n + "/"})
		}
		ed.hint = "↑↓ 고르기 · Enter 로 들어가거나 정하기 · q 그만두기"
		i := ed.pick(short(dir), items, "")
		switch {
		case i < 0:
			s.note(st, noteInfo, "바꾸지 않았습니다.")
			return
		case items[i].ID == "\x00here":
			set(kind.key, dir)
			return
		case items[i].ID == "\x00up":
			dir = filepath.Dir(dir)
		default:
			dir = filepath.Join(dir, items[i].ID)
		}
	}
}

// newPage 는 새 페이지를 만들고 작업 중인 페이지로 정한다. 만들었으면 true 다.
func (s *Session) newPage(ed *lineEditor, st style, live bool, name string) bool {
	if s.NewPage == nil {
		s.note(st, noteInfo, "여기서는 페이지를 만들 수 없습니다. \"새 페이지를 만들어 줘\"라고 말해 보세요.")
		return false
	}
	if name == "" {
		var ok bool
		if name, ok = s.ask(ed, live, "새 페이지 이름", ""); !ok || name == "" {
			s.note(st, noteInfo, "만들지 않았습니다.")
			return false
		}
	}
	local, from := false, ""
	if live {
		opts := []Page{
			{ID: "telescope", Name: "telescope 페이지", Info: "서버에 저장되고 웹 화면에서도 보입니다. 사내 자료는 올리지 않습니다"},
			{ID: "local", Name: "내 컴퓨터 페이지", Info: "이 컴퓨터에만 저장됩니다. 사내 자료를 메모와 카드로 올릴 수 있습니다"},
		}
		if id, nm := s.Canvas(); id != "" && !localID(id) {
			opts = append(opts, Page{ID: "copy:" + id, Name: "지금 페이지를 내 컴퓨터로 복사", Info: "「" + nm + "」의 카드와 연결을 가져와 시작합니다. 원래 페이지는 그대로입니다"})
		}
		ed.hint = "↑↓ 고르기 · Enter 정하기 · q 그만두기"
		i := ed.pick("어디에 만들까요?", opts, "")
		ed.hint = ""
		if i < 0 {
			s.note(st, noteInfo, "만들지 않았습니다.")
			return false
		}
		local = opts[i].ID != "telescope"
		from, _ = strings.CutPrefix(opts[i].ID, "copy:")
		if from == opts[i].ID {
			from = ""
		}
	}
	p := s.spin(st, live, "페이지를 만들고 있습니다", false)
	text, err := s.NewPage(name, local, from)
	p.quit()
	if err != nil {
		s.note(st, noteErr, s.Explain(err))
		return false
	}
	s.show(st, text)
	return true
}

// openAlias 는 터미널 명령 모양("stella page open")이나 / 를 빠뜨린 "page open" 을 /open 으로 바꾼다.
// 질문으로 에이전트에게 넘기면 페이지를 읽기만 하고 열지 못하기 때문이다. 다른 글은 그대로 둔다.
func openAlias(line string) string {
	switch strings.ToLower(strings.Join(strings.Fields(line), " ")) {
	case "page open", "stella page open", "/page open", "/open":
		return "/open"
	}
	return line
}
