// Package local 은 사내 자료 폴더를 읽는 도구다. 이 폴더의 내용은 서버로 보내지 않는다.
package local

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf8"

	"stella/internal/tool"
)

const (
	maxFileBytes   = 10 << 20 // 이보다 큰 파일은 건너뛴다
	maxListed      = 500
	maxMatches     = 50
	defaultChars   = 20000
	maxChars       = 100000
	maxLineChars   = 300  // 찾기 결과의 한 줄 길이
	maxSearchFiles = 5000 // 한 번에 훑는 파일 수
)

const privacy = "이 파일의 내용은 답변에만 쓰고 페이지 메모나 카드에는 적지 않습니다."

// Tools 는 사내 자료 폴더 도구 묶음이다. dir 이 비면 빈 목록이다.
func Tools(dir string) []tool.Tool {
	if strings.TrimSpace(dir) == "" {
		return []tool.Tool{}
	}
	return []tool.Tool{
		{
			Name: "list_internal_files",
			Description: "사용자 컴퓨터의 사내 자료 폴더에 어떤 파일이 있는지 보여 줍니다. 하위 폴더까지 훑어 파일마다 경로(path), 크기(size, 바이트), 고친 날(modified), 읽을 수 있는지(readable)를 돌려줍니다. " +
				"사내 자료를 참고해야 하는 질문이면 먼저 이 도구로 파일을 확인한 뒤, 읽을 파일의 path 를 read_internal_file 에 넣거나 search_internal_files 로 낱말을 찾습니다. " +
				"한 번에 최대 500개까지 보여 주며, 더 있으면 truncated 가 true 이므로 folder 로 범위를 좁혀 다시 부릅니다. 숨김 파일과 10MB 넘는 파일은 목록에 나오지 않습니다. " + privacy,
			Schema: tool.Object(map[string]any{
				"folder": tool.Prop("string", "살펴볼 하위 폴더의 상대 경로입니다(예: \"계약/2026\"). 비우면 사내 자료 폴더 전체를 봅니다."),
			}),
			Run: func(ctx context.Context, args json.RawMessage) (any, error) {
				var a struct {
					Folder string `json:"folder"`
				}
				if err := parse(args, &a); err != nil {
					return nil, err
				}
				return listFiles(ctx, dir, a.Folder)
			},
		},
		{
			Name: "read_internal_file",
			Description: "사내 자료 폴더의 파일 하나를 글로 읽어 줍니다. 읽을 수 있는 형식은 txt, md, csv, tsv, json, xml, html, yaml 과 xlsx(시트별로 칸 값을 탭으로 구분한 줄), docx(본문과 표의 글자)입니다. pdf, 그림, 옛 형식(xls, doc, hwp) 등은 읽지 못하며 그 경우 읽지 못한다고 알려 줍니다. " +
				"path 에는 list_internal_files 나 search_internal_files 가 돌려준 경로를 그대로 넣습니다. 긴 파일은 max_chars 만큼만 돌려주고 truncated 가 true 가 되며, 이어서 읽으려면 next_offset 값을 offset 에 넣어 다시 부릅니다. " +
				"파일에서 특정 낱말이 있는 곳만 필요하면 search_internal_files 가 더 빠릅니다. " + privacy,
			Schema: tool.Object(map[string]any{
				"path":      tool.Prop("string", "읽을 파일의 상대 경로입니다(예: \"계약/공급계약서.docx\"). 사내 자료 폴더 밖의 경로는 읽을 수 없습니다."),
				"max_chars": tool.Prop("integer", "한 번에 돌려줄 최대 글자 수입니다. 기본 20000, 최대 100000."),
				"offset":    tool.Prop("integer", "읽기 시작할 위치(글자 수, 0부터)입니다. 앞선 결과의 next_offset 을 넣으면 이어서 읽습니다. 기본 0."),
			}, "path"),
			Run: func(ctx context.Context, args json.RawMessage) (any, error) {
				var a struct {
					Path     string `json:"path"`
					MaxChars int    `json:"max_chars"`
					Offset   int    `json:"offset"`
				}
				if err := parse(args, &a); err != nil {
					return nil, err
				}
				return readFile(ctx, dir, a.Path, a.MaxChars, a.Offset)
			},
		},
		{
			Name: "search_internal_files",
			Description: "사내 자료 폴더의 파일 내용에서 낱말을 찾습니다. 대소문자를 가리지 않고 query 가 그대로 들어 있는 줄을 찾아, 파일 경로(path), 줄 번호(line), 그 줄(text)과 앞뒤 한 줄(before, after)을 돌려줍니다. 줄 번호는 read_internal_file 로 읽은 글에서의 줄 번호입니다(엑셀은 시트 제목 줄을 포함해 한 행이 한 줄). " +
				"글 파일(txt, md, csv, tsv, json, xml, html, yaml)과 xlsx, docx 를 찾으며 pdf 등은 찾지 못합니다. 최대 50건까지 돌려주고, 더 있으면 truncated 가 true 이므로 낱말을 더 구체적으로 바꾸거나 folder 로 범위를 좁힙니다. " +
				"문장 전체보다 핵심 낱말 하나(회사 이름, 계정 이름, 계약 번호 등)를 넣어야 잘 찾습니다. 찾은 곳의 앞뒤를 더 읽으려면 그 path 를 read_internal_file 에 넣습니다. " + privacy,
			Schema: tool.Object(map[string]any{
				"query":  tool.Prop("string", "찾을 낱말이나 짧은 구절입니다(예: \"위약금\"). 두 글자 이상을 권합니다."),
				"folder": tool.Prop("string", "찾을 하위 폴더의 상대 경로입니다. 비우면 사내 자료 폴더 전체에서 찾습니다."),
			}, "query"),
			Run: func(ctx context.Context, args json.RawMessage) (any, error) {
				var a struct {
					Query  string `json:"query"`
					Folder string `json:"folder"`
				}
				if err := parse(args, &a); err != nil {
					return nil, err
				}
				return searchFiles(ctx, dir, a.Query, a.Folder)
			},
		},
	}
}

func parse(args json.RawMessage, v any) error {
	if len(strings.TrimSpace(string(args))) == 0 || string(args) == "null" {
		return nil
	}
	if err := json.Unmarshal(args, v); err != nil {
		return errors.New("입력을 알아볼 수 없습니다. 도구 설명의 입력 형식을 확인해 주세요")
	}
	return nil
}

// ---------- 경로 가두기 ----------

// openRoot 는 사내 자료 폴더의 실제 경로를 구한다.
func openRoot(dir string) (string, error) {
	root, err := filepath.EvalSymlinks(dir)
	if err == nil {
		root, err = filepath.Abs(root)
	}
	if err != nil {
		return "", errors.New("사내 자료 폴더를 열지 못했습니다. 설정한 폴더가 있는지 확인해 주세요")
	}
	if st, err := os.Stat(root); err != nil || !st.IsDir() {
		return "", errors.New("사내 자료 폴더로 설정한 경로가 폴더가 아닙니다")
	}
	return root, nil
}

var errOutside = errors.New("사내 자료 폴더 밖의 경로는 쓸 수 없습니다. list_internal_files 가 돌려준 상대 경로를 넣어 주세요")

func hidden(rel string) bool {
	for _, p := range strings.Split(filepath.ToSlash(rel), "/") {
		if strings.HasPrefix(p, ".") && p != "." {
			return true
		}
	}
	return false
}

// inside 는 real 이 root 안이면 root 기준 상대 경로를 돌려준다.
func inside(root, real string) (string, bool) {
	rel, err := filepath.Rel(root, real)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) || filepath.IsAbs(rel) {
		return "", false
	}
	return rel, true
}

// resolve 는 사용자가 준 상대 경로를 root 안의 실제 경로로 바꾼다. 밖을 가리키면 거부한다.
func resolve(root, rel string) (string, error) {
	rel = strings.TrimSpace(rel)
	if rel == "" || rel == "." {
		return root, nil
	}
	if strings.ContainsRune(rel, 0) || filepath.IsAbs(rel) || strings.HasPrefix(rel, "/") || strings.HasPrefix(rel, `\`) ||
		strings.HasPrefix(rel, "~") || filepath.VolumeName(rel) != "" {
		return "", errOutside
	}
	for _, p := range strings.FieldsFunc(rel, func(r rune) bool { return r == '/' || r == '\\' }) {
		if p == ".." {
			return "", errOutside
		}
	}
	clean := filepath.Clean(filepath.FromSlash(rel))
	if hidden(clean) {
		return "", errors.New("숨김 파일과 숨김 폴더는 읽지 않습니다")
	}
	real, err := filepath.EvalSymlinks(filepath.Join(root, clean))
	if err != nil {
		return "", fmt.Errorf("%q 을(를) 찾지 못했습니다. list_internal_files 로 경로를 확인해 주세요", rel)
	}
	inRel, ok := inside(root, real)
	if !ok {
		return "", errOutside
	}
	if hidden(inRel) {
		return "", errors.New("숨김 파일과 숨김 폴더는 읽지 않습니다")
	}
	return real, nil
}

// openInside 는 root 안의 파일만 연다. 확인한 뒤에 링크로 바뀌어 밖을 가리키게 된 경로는 os.Root 가 막는다.
func openInside(root, real string) (*os.File, error) {
	rel, ok := inside(root, real)
	if !ok {
		return nil, errOutside
	}
	r, err := os.OpenRoot(root)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	return r.Open(rel)
}

type entry struct {
	rel  string // root 기준, / 로 구분
	abs  string
	info fs.FileInfo
}

// walk 는 start 아래의 보통 파일을 이름 순으로 훑는다. 숨김, 밖을 가리키는 링크, 폴더 링크는 건너뛴다.
// fn 이 false 를 돌려주면 멈춘다. 10MB 넘는 파일은 fn 을 부르지 않고 센다.
func walk(ctx context.Context, root, start string, fn func(entry) bool) (tooLarge int, err error) {
	err = filepath.WalkDir(start, func(p string, d fs.DirEntry, werr error) error {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if werr != nil {
			if d != nil && d.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if p != start && strings.HasPrefix(d.Name(), ".") {
			if d.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if d.IsDir() {
			return nil
		}
		abs := p
		if d.Type()&fs.ModeSymlink != 0 {
			real, e := filepath.EvalSymlinks(p)
			if e != nil {
				return nil
			}
			if r, ok := inside(root, real); !ok || hidden(r) {
				return nil
			}
			abs = real
		}
		info, e := os.Stat(abs)
		if e != nil || !info.Mode().IsRegular() {
			return nil
		}
		if info.Size() > maxFileBytes {
			tooLarge++
			return nil
		}
		rel, e := filepath.Rel(root, p)
		if e != nil {
			return nil
		}
		if !fn(entry{rel: filepath.ToSlash(rel), abs: abs, info: info}) {
			return fs.SkipAll
		}
		return nil
	})
	return tooLarge, err
}

func startDir(root, folder string) (string, error) {
	start, err := resolve(root, folder)
	if err != nil {
		return "", err
	}
	if st, err := os.Stat(start); err != nil || !st.IsDir() {
		return "", fmt.Errorf("%q 은(는) 폴더가 아닙니다", folder)
	}
	return start, nil
}

// ---------- list ----------

type fileItem struct {
	Path     string `json:"path"`
	Size     int64  `json:"size"`
	Modified string `json:"modified"`
	Readable bool   `json:"readable"`
}

type listResult struct {
	Files        []fileItem `json:"files"`
	Count        int        `json:"count"`
	Truncated    bool       `json:"truncated"`
	SkippedLarge int        `json:"skipped_large,omitempty"`
	Note         string     `json:"note,omitempty"`
}

func listFiles(ctx context.Context, dir, folder string) (any, error) {
	root, err := openRoot(dir)
	if err != nil {
		return nil, err
	}
	start, err := startDir(root, folder)
	if err != nil {
		return nil, err
	}
	res := listResult{Files: []fileItem{}}
	large, err := walk(ctx, root, start, func(e entry) bool {
		if len(res.Files) >= maxListed {
			res.Truncated = true
			return false
		}
		res.Files = append(res.Files, fileItem{Path: e.rel, Size: e.info.Size(),
			Modified: e.info.ModTime().Format("2006-01-02"), Readable: kindOf(e.rel) != kindNone})
		return true
	})
	if err != nil {
		return nil, err
	}
	res.Count, res.SkippedLarge = len(res.Files), large
	var notes []string
	if res.Truncated {
		notes = append(notes, fmt.Sprintf("파일이 많아 앞의 %d개만 보여 드렸습니다. folder 로 하위 폴더를 지정해 다시 확인해 주세요.", maxListed))
	}
	if large > 0 {
		notes = append(notes, fmt.Sprintf("10MB 넘는 파일 %d개는 목록에서 뺐습니다.", large))
	}
	if res.Count == 0 && large == 0 {
		notes = append(notes, "이 폴더에는 읽을 파일이 없습니다.")
	}
	res.Note = strings.Join(notes, " ")
	return res, nil
}

// ---------- read ----------

type readResult struct {
	Path       string `json:"path"`
	TotalChars int    `json:"total_chars"`
	Offset     int    `json:"offset"`
	Chars      int    `json:"chars"`
	Truncated  bool   `json:"truncated"`
	NextOffset int    `json:"next_offset,omitempty"`
	Note       string `json:"note,omitempty"`
	Content    string `json:"content"`
}

func readFile(ctx context.Context, dir, rel string, limit, offset int) (any, error) {
	root, err := openRoot(dir)
	if err != nil {
		return nil, err
	}
	if strings.TrimSpace(rel) == "" {
		return nil, errors.New("읽을 파일의 경로(path)를 넣어 주세요")
	}
	abs, err := resolve(root, rel)
	if err != nil {
		return nil, err
	}
	f, err := openInside(root, abs)
	if err != nil {
		return nil, fmt.Errorf("%q 을(를) 열지 못했습니다", rel)
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return nil, fmt.Errorf("%q 을(를) 열지 못했습니다", rel)
	}
	if st.IsDir() {
		return nil, fmt.Errorf("%q 은(는) 폴더입니다. list_internal_files 의 folder 에 넣어 안의 파일을 확인해 주세요", rel)
	}
	if !st.Mode().IsRegular() {
		return nil, fmt.Errorf("%q 은(는) 읽을 수 있는 파일이 아닙니다", rel)
	}
	if st.Size() > maxFileBytes {
		return nil, fmt.Errorf("%q 은(는) 10MB 를 넘어 읽지 않습니다", rel)
	}
	text, note, err := extract(ctx, f, rel)
	if err != nil {
		return nil, err
	}
	if limit <= 0 {
		limit = defaultChars
	}
	if limit > maxChars {
		limit = maxChars
	}
	if offset < 0 {
		offset = 0
	}
	runes := []rune(text)
	res := readResult{Path: filepath.ToSlash(rel), TotalChars: len(runes), Offset: offset}
	if offset > len(runes) {
		offset = len(runes)
		res.Offset = offset
		note = strings.TrimSpace(note + fmt.Sprintf(" offset 이 파일 끝을 넘었습니다. 이 파일은 전체 %d자입니다.", len(runes)))
	}
	end := offset + limit
	if end < len(runes) {
		res.Truncated, res.NextOffset = true, end
		note = strings.TrimSpace(note + fmt.Sprintf(" 전체 %d자 가운데 %d자까지만 보여 드렸습니다. 이어서 읽으려면 offset 에 %d 을(를) 넣어 다시 불러 주세요.", len(runes), end, end))
	} else {
		end = len(runes)
	}
	res.Content = string(runes[offset:end])
	res.Chars = end - offset
	if len(runes) == 0 {
		note = strings.TrimSpace(note + " 파일에 읽을 글자가 없습니다.")
	}
	res.Note = note
	return res, nil
}

// ---------- search ----------

type match struct {
	Path   string `json:"path"`
	Line   int    `json:"line"`
	Text   string `json:"text"`
	Before string `json:"before,omitempty"`
	After  string `json:"after,omitempty"`
}

type searchResult struct {
	Query        string  `json:"query"`
	Matches      []match `json:"matches"`
	Count        int     `json:"count"`
	Truncated    bool    `json:"truncated"`
	FilesScanned int     `json:"files_scanned"`
	Unreadable   int     `json:"files_unreadable,omitempty"`
	Note         string  `json:"note,omitempty"`
}

func clip(s string) string {
	s = strings.TrimSpace(s)
	if utf8.RuneCountInString(s) <= maxLineChars {
		return s
	}
	return string([]rune(s)[:maxLineChars]) + "…"
}

// clipAround 는 긴 줄에서 찾은 낱말 둘레만 남긴다.
func clipAround(line, lowerQuery string) string {
	line = strings.TrimSpace(line)
	r := []rune(line)
	if len(r) <= maxLineChars {
		return line
	}
	i := strings.Index(strings.ToLower(line), lowerQuery)
	if i < 0 {
		return clip(line)
	}
	pos := utf8.RuneCountInString(line[:min(i, len(line))])
	from := max(0, pos-maxLineChars/3)
	to := min(len(r), from+maxLineChars)
	out := string(r[from:to])
	if from > 0 {
		out = "…" + out
	}
	if to < len(r) {
		out += "…"
	}
	return out
}

func searchFiles(ctx context.Context, dir, query, folder string) (any, error) {
	query = strings.TrimSpace(query)
	if query == "" {
		return nil, errors.New("찾을 낱말(query)을 넣어 주세요")
	}
	root, err := openRoot(dir)
	if err != nil {
		return nil, err
	}
	start, err := startDir(root, folder)
	if err != nil {
		return nil, err
	}
	lq := strings.ToLower(query)
	res := searchResult{Query: query, Matches: []match{}}
	stoppedEarly := false
	_, err = walk(ctx, root, start, func(e entry) bool {
		if kindOf(e.rel) == kindNone {
			res.Unreadable++
			return true
		}
		if res.FilesScanned >= maxSearchFiles {
			stoppedEarly = true
			return false
		}
		res.FilesScanned++
		f, err := openInside(root, e.abs)
		if err != nil {
			res.Unreadable++
			return true
		}
		text, _, err := extract(ctx, f, e.rel)
		f.Close()
		if err != nil {
			res.Unreadable++
			return true
		}
		if !strings.Contains(strings.ToLower(text), lq) {
			return true
		}
		lines := strings.Split(text, "\n")
		for i, ln := range lines {
			if !strings.Contains(strings.ToLower(ln), lq) {
				continue
			}
			if len(res.Matches) >= maxMatches {
				res.Truncated = true
				return false
			}
			m := match{Path: e.rel, Line: i + 1, Text: clipAround(ln, lq)}
			if i > 0 {
				m.Before = clip(lines[i-1])
			}
			if i+1 < len(lines) {
				m.After = clip(lines[i+1])
			}
			res.Matches = append(res.Matches, m)
		}
		return true
	})
	if err != nil {
		return nil, err
	}
	res.Count = len(res.Matches)
	var notes []string
	switch {
	case res.Truncated:
		notes = append(notes, fmt.Sprintf("찾은 곳이 많아 앞의 %d건만 보여 드렸습니다. 낱말을 더 구체적으로 바꾸거나 folder 로 범위를 좁혀 주세요.", maxMatches))
	case stoppedEarly:
		notes = append(notes, fmt.Sprintf("파일이 많아 앞의 %d개만 찾아보았습니다. folder 로 범위를 좁혀 주세요.", maxSearchFiles))
	case res.Count == 0:
		notes = append(notes, fmt.Sprintf("파일 %d개에서 찾았지만 이 낱말이 들어 있는 줄이 없습니다. 다른 낱말이나 띄어쓰기로 다시 찾아보세요.", res.FilesScanned))
	}
	if res.Unreadable > 0 {
		notes = append(notes, fmt.Sprintf("pdf 처럼 읽지 못하는 파일 %d개는 찾아보지 못했습니다.", res.Unreadable))
	}
	res.Note = strings.Join(notes, " ")
	return res, nil
}

// ReadText 는 사내 자료 폴더 안의 파일 하나를 글로 읽는다. read_internal_file 과 같은 규칙(폴더 밖, 숨김, 10MB 넘는 파일 거부)을 따른다.
// 페이지 화면과 내 컴퓨터 페이지의 사내 자료 카드가 쓴다.
func ReadText(dir, rel string) (string, error) {
	if strings.TrimSpace(dir) == "" {
		return "", errors.New("사내 자료 폴더를 정하지 않았습니다. /folder 로 먼저 정해 주세요")
	}
	root, err := openRoot(dir)
	if err != nil {
		return "", err
	}
	if strings.TrimSpace(rel) == "" {
		return "", errors.New("읽을 파일의 경로(path)를 넣어 주세요")
	}
	abs, err := resolve(root, rel)
	if err != nil {
		return "", err
	}
	f, err := openInside(root, abs)
	if err != nil {
		return "", fmt.Errorf("%q 을(를) 열지 못했습니다", rel)
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		return "", fmt.Errorf("%q 은(는) 읽을 수 있는 파일이 아닙니다", rel)
	}
	text, _, err := extract(context.Background(), f, rel)
	return text, err
}
