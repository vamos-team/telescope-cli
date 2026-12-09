package local

import (
	"archive/zip"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"stella/internal/tool"
)

func write(t *testing.T, p, body string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
}

func writeZip(t *testing.T, p string, files map[string]string) {
	t.Helper()
	f, err := os.Create(p)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	zw := zip.NewWriter(f)
	for name, body := range files {
		w, err := zw.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		_, _ = w.Write([]byte(body))
	}
	if err := zw.Close(); err != nil {
		t.Fatal(err)
	}
}

func find(t *testing.T, tools []tool.Tool, name string) tool.Tool {
	t.Helper()
	for _, tl := range tools {
		if tl.Name == name {
			return tl
		}
	}
	t.Fatalf("도구 %s 가 없다", name)
	return tool.Tool{}
}

// call 은 도구를 부르고 결과를 JSON 을 거쳐 out 에 푼다(에이전트가 보는 모양).
func call(t *testing.T, tl tool.Tool, args string, out any) error {
	t.Helper()
	res, err := tl.Run(context.Background(), json.RawMessage(args))
	if err != nil {
		return err
	}
	b, err := json.Marshal(res)
	if err != nil {
		t.Fatal(err)
	}
	if out != nil {
		if err := json.Unmarshal(b, out); err != nil {
			t.Fatal(err)
		}
	}
	return nil
}

func setup(t *testing.T) (dir, outside string) {
	t.Helper()
	base := t.TempDir()
	dir, outside = filepath.Join(base, "자료"), filepath.Join(base, "밖")
	write(t, filepath.Join(dir, "메모.txt"), "첫 줄\n위약금은 계약 금액의 10%이다\n셋째 줄\n")
	write(t, filepath.Join(dir, "계약", "조건.md"), "# 조건\n납기 지연 시 위약금 부과\n")
	write(t, filepath.Join(dir, "계약", "스캔.pdf"), "%PDF-1.4 위약금")
	write(t, filepath.Join(dir, ".비밀.txt"), "위약금 숨김")
	write(t, filepath.Join(dir, ".git", "config.txt"), "위약금 숨김 폴더")
	write(t, filepath.Join(outside, "밖.txt"), "위약금 바깥 내용")
	return dir, outside
}

func TestToolsEmptyDir(t *testing.T) {
	if got := Tools(""); got == nil || len(got) != 0 {
		t.Errorf("빈 폴더: %v", got)
	}
	tools := Tools("/x")
	if len(tools) != 3 {
		t.Fatalf("도구 수 %d", len(tools))
	}
	for _, tl := range tools {
		if !strings.Contains(tl.Description, "이 파일의 내용은 답변에만 쓰고 페이지 메모나 카드에는 적지 않습니다") {
			t.Errorf("%s 설명에 안내가 없다", tl.Name)
		}
		if tl.Schema["type"] != "object" {
			t.Errorf("%s 스키마", tl.Name)
		}
	}
	if err := call(t, tools[0], `{}`, nil); err == nil {
		t.Error("없는 폴더인데 오류가 없다")
	}
}

func TestList(t *testing.T) {
	dir, _ := setup(t)
	big := filepath.Join(dir, "큰파일.txt")
	f, _ := os.Create(big)
	_ = f.Truncate(maxFileBytes + 1)
	f.Close()

	var res listResult
	if err := call(t, find(t, Tools(dir), "list_internal_files"), ``, &res); err != nil {
		t.Fatal(err)
	}
	var paths []string
	for _, f := range res.Files {
		paths = append(paths, fmt.Sprintf("%s:%v", f.Path, f.Readable))
		if f.Modified == "" || f.Size <= 0 {
			t.Errorf("빈 값: %+v", f)
		}
	}
	if got := strings.Join(paths, " "); got != "계약/스캔.pdf:false 계약/조건.md:true 메모.txt:true" {
		t.Errorf("목록: %s", got)
	}
	if res.SkippedLarge != 1 || res.Truncated {
		t.Errorf("%+v", res)
	}
	if err := call(t, find(t, Tools(dir), "list_internal_files"), `{"folder":"계약"}`, &res); err != nil || res.Count != 2 {
		t.Errorf("하위 폴더: %v %+v", err, res)
	}
}

func TestListLimit(t *testing.T) {
	dir := t.TempDir()
	for i := 0; i < maxListed+5; i++ {
		write(t, filepath.Join(dir, fmt.Sprintf("f%04d.txt", i)), "x")
	}
	var res listResult
	if err := call(t, find(t, Tools(dir), "list_internal_files"), `{}`, &res); err != nil {
		t.Fatal(err)
	}
	if res.Count != maxListed || !res.Truncated || res.Note == "" {
		t.Errorf("count=%d truncated=%v note=%q", res.Count, res.Truncated, res.Note)
	}
}

func TestReadTextAndPaging(t *testing.T) {
	dir, _ := setup(t)
	rd := find(t, Tools(dir), "read_internal_file")
	var res readResult
	if err := call(t, rd, `{"path":"메모.txt"}`, &res); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(res.Content, "위약금은 계약 금액의 10%이다") || res.Truncated {
		t.Errorf("%+v", res)
	}
	if err := call(t, rd, `{"path":"메모.txt","max_chars":4}`, &res); err != nil {
		t.Fatal(err)
	}
	if res.Content != "첫 줄\n" || !res.Truncated || res.NextOffset != 4 || !strings.Contains(res.Note, "offset") {
		t.Errorf("%+v", res)
	}
	if err := call(t, rd, `{"path":"메모.txt","max_chars":3,"offset":4}`, &res); err != nil || res.Content != "위약금" {
		t.Errorf("이어 읽기: %v %+v", err, res)
	}
	if err := call(t, rd, `{"path":"메모.txt","offset":9999}`, &res); err != nil || res.Content != "" || !strings.Contains(res.Note, "끝을 넘었습니다") {
		t.Errorf("끝 너머: %v %+v", err, res)
	}
	if err := call(t, rd, `{"path":"계약/스캔.pdf"}`, nil); err == nil || !strings.Contains(err.Error(), "읽지 못하는 형식") {
		t.Errorf("pdf: %v", err)
	}
	if err := call(t, rd, `{"path":"계약"}`, nil); err == nil {
		t.Error("폴더를 읽었다")
	}
	if err := call(t, rd, `{}`, nil); err == nil {
		t.Error("빈 경로를 받았다")
	}
}

func TestReadEncodings(t *testing.T) {
	dir := t.TempDir()
	// UTF-16LE BOM "가A"
	if err := os.WriteFile(filepath.Join(dir, "u16.txt"), []byte{0xFF, 0xFE, 0x00, 0xAC, 'A', 0x00}, 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "bad.csv"), []byte{'a', 0xB0, 0xA1, 'b'}, 0o644); err != nil {
		t.Fatal(err)
	}
	write(t, filepath.Join(dir, "bom.txt"), "\xEF\xBB\xBF머리\r\n꼬리")
	rd := find(t, Tools(dir), "read_internal_file")
	var res readResult
	if err := call(t, rd, `{"path":"u16.txt"}`, &res); err != nil || res.Content != "가A" {
		t.Errorf("utf16: %v %q", err, res.Content)
	}
	if err := call(t, rd, `{"path":"bad.csv"}`, &res); err != nil || !strings.Contains(res.Note, "UTF-8") {
		t.Errorf("깨진 글자: %v %+v", err, res)
	}
	if err := call(t, rd, `{"path":"bom.txt"}`, &res); err != nil || res.Content != "머리\n꼬리" {
		t.Errorf("bom: %v %q", err, res.Content)
	}
}

func TestConfinement(t *testing.T) {
	dir, outside := setup(t)
	if err := os.Symlink(filepath.Join(outside, "밖.txt"), filepath.Join(dir, "링크.txt")); err != nil {
		t.Skip("심볼릭 링크를 만들 수 없다")
	}
	_ = os.Symlink(outside, filepath.Join(dir, "링크폴더"))
	_ = os.Symlink(filepath.Join(dir, "메모.txt"), filepath.Join(dir, "안쪽링크.txt"))
	tools := Tools(dir)
	rd := find(t, tools, "read_internal_file")
	abs, _ := json.Marshal(map[string]string{"path": filepath.Join(outside, "밖.txt")})
	bad := []string{
		string(abs),
		`{"path":"../밖/밖.txt"}`,
		`{"path":"계약/../../밖/밖.txt"}`,
		`{"path":"계약\\..\\..\\밖\\밖.txt"}`,
		`{"path":"링크.txt"}`,
		`{"path":"링크폴더/밖.txt"}`,
		`{"path":".비밀.txt"}`,
		`{"path":".git/config.txt"}`,
		`{"path":"~/밖.txt"}`,
	}
	for _, args := range bad {
		var res readResult
		if err := call(t, rd, args, &res); err == nil {
			t.Errorf("%s 를 읽었다: %q", args, res.Content)
		}
	}
	var res readResult
	if err := call(t, rd, `{"path":"안쪽링크.txt"}`, &res); err != nil || !strings.Contains(res.Content, "첫 줄") {
		t.Errorf("안쪽 링크: %v", err)
	}
	for _, name := range []string{"list_internal_files", "search_internal_files"} {
		for _, folder := range []string{"..", "링크폴더", outside, ".git"} {
			args, _ := json.Marshal(map[string]string{"folder": folder, "query": "위약금"})
			if err := call(t, find(t, tools, name), string(args), nil); err == nil {
				t.Errorf("%s 가 folder=%s 를 받았다", name, folder)
			}
		}
	}
	// 훑을 때도 밖의 내용과 숨김 파일이 나오지 않는다.
	var lr listResult
	if err := call(t, find(t, tools, "list_internal_files"), `{}`, &lr); err != nil {
		t.Fatal(err)
	}
	for _, f := range lr.Files {
		if strings.Contains(f.Path, "링크.txt") && f.Path == "링크.txt" || strings.HasPrefix(f.Path, "링크폴더") || strings.Contains(f.Path, ".비밀") || strings.Contains(f.Path, ".git") {
			t.Errorf("목록에 나오면 안 되는 파일: %s", f.Path)
		}
	}
	var sr searchResult
	if err := call(t, find(t, tools, "search_internal_files"), `{"query":"바깥"}`, &sr); err != nil || sr.Count != 0 {
		t.Errorf("밖의 내용을 찾았다: %v %+v", err, sr)
	}
	if err := call(t, find(t, tools, "search_internal_files"), `{"query":"숨김"}`, &sr); err != nil || sr.Count != 0 {
		t.Errorf("숨김 파일을 찾았다: %+v", sr)
	}
}

func TestSearch(t *testing.T) {
	dir, _ := setup(t)
	write(t, filepath.Join(dir, "영문.txt"), "Alpha\nPenalty Clause applies\nOmega\n")
	se := find(t, Tools(dir), "search_internal_files")
	var res searchResult
	if err := call(t, se, `{"query":"위약금"}`, &res); err != nil {
		t.Fatal(err)
	}
	if res.Count != 2 || res.Unreadable != 1 || !strings.Contains(res.Note, "읽지 못하는 파일 1개") {
		t.Fatalf("%+v", res)
	}
	m := res.Matches[1]
	if m.Path != "메모.txt" || m.Line != 2 || m.Before != "첫 줄" || m.After != "셋째 줄" {
		t.Errorf("%+v", m)
	}
	if err := call(t, se, `{"query":"penalty clause"}`, &res); err != nil || res.Count != 1 || res.Matches[0].Line != 2 {
		t.Errorf("대소문자: %v %+v", err, res)
	}
	if err := call(t, se, `{"query":"없는낱말"}`, &res); err != nil || res.Count != 0 || res.Note == "" {
		t.Errorf("없음: %v %+v", err, res)
	}
	if err := call(t, se, `{"query":"  "}`, nil); err == nil {
		t.Error("빈 낱말을 받았다")
	}
}

func TestSearchLimitAndLongLine(t *testing.T) {
	dir := t.TempDir()
	write(t, filepath.Join(dir, "many.txt"), strings.Repeat("표적 낱말\n", maxMatches+10))
	write(t, filepath.Join(dir, "z_long.json"), strings.Repeat("가", 1000)+"바늘"+strings.Repeat("나", 1000))
	se := find(t, Tools(dir), "search_internal_files")
	var res searchResult
	if err := call(t, se, `{"query":"표적"}`, &res); err != nil || res.Count != maxMatches || !res.Truncated {
		t.Errorf("한도: %v count=%d truncated=%v", err, res.Count, res.Truncated)
	}
	if err := call(t, se, `{"query":"바늘"}`, &res); err != nil || res.Count != 1 {
		t.Fatalf("%v %+v", err, res)
	}
	txt := res.Matches[0].Text
	if !strings.Contains(txt, "바늘") || len([]rune(txt)) > maxLineChars+2 {
		t.Errorf("긴 줄: %d자", len([]rune(txt)))
	}
}

const sheetXML = `<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
<row r="2"><c r="A2" t="s"><v>2</v></c><c r="C2"><v>1234.5</v></c><c r="D2" t="inlineStr"><is><t>직접 쓴 글</t></is></c><c r="E2" t="b"><v>1</v></c><c r="F2" t="str"><f>A1</f><v>수식 결과</v></c></row>
<row r="3"></row>
</sheetData></worksheet>`

func TestXlsx(t *testing.T) {
	dir := t.TempDir()
	writeZip(t, filepath.Join(dir, "표.xlsx"), map[string]string{
		"xl/workbook.xml":            `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="매출" sheetId="1" r:id="rId1"/><sheet name="빈 시트" sheetId="2" r:id="rId2"/></sheets></workbook>`,
		"xl/_rels/workbook.xml.rels": `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="x" Target="/xl/worksheets/sheet2.xml"/><Relationship Id="rId3" Type="x" Target="sharedStrings.xml"/></Relationships>`,
		"xl/sharedStrings.xml":       `<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>구분</t></si><si><t>금액</t></si><si><r><t>가상</t></r><r><t xml:space="preserve"> 거래처</t></r><rPh><t>읽기</t></rPh></si></sst>`,
		"xl/worksheets/sheet1.xml":   sheetXML,
		"xl/worksheets/sheet2.xml":   `<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>`,
	})
	tools := Tools(dir)
	var res readResult
	if err := call(t, find(t, tools, "read_internal_file"), `{"path":"표.xlsx"}`, &res); err != nil {
		t.Fatal(err)
	}
	want := "## 시트: 매출\n구분\t금액\n가상 거래처\t\t1234.5\t직접 쓴 글\tTRUE\t수식 결과\n\n## 시트: 빈 시트\n"
	if res.Content != want {
		t.Errorf("내용:\n%q\n바란 값:\n%q", res.Content, want)
	}
	var sr searchResult
	if err := call(t, find(t, tools, "search_internal_files"), `{"query":"거래처"}`, &sr); err != nil || sr.Count != 1 || sr.Matches[0].Line != 3 {
		t.Errorf("엑셀 찾기: %v %+v", err, sr)
	}

	// 통합 문서 정보가 없어도 시트 파일 순서로 읽는다.
	writeZip(t, filepath.Join(dir, "맨.xlsx"), map[string]string{
		"xl/worksheets/sheet1.xml": `<worksheet><sheetData><row><c><v>7</v></c><c><v>8</v></c></row></sheetData></worksheet>`,
	})
	if err := call(t, find(t, tools, "read_internal_file"), `{"path":"맨.xlsx"}`, &res); err != nil || res.Content != "## 시트: sheet1\n7\t8\n" {
		t.Errorf("맨 시트: %v %q", err, res.Content)
	}
	write(t, filepath.Join(dir, "깨짐.xlsx"), "zip 이 아니다")
	if err := call(t, find(t, tools, "read_internal_file"), `{"path":"깨짐.xlsx"}`, nil); err == nil {
		t.Error("깨진 엑셀을 읽었다")
	}
}

func TestDocx(t *testing.T) {
	dir := t.TempDir()
	writeZip(t, filepath.Join(dir, "문서.docx"), map[string]string{
		"word/document.xml": `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:t>제1조 </w:t></w:r><w:r><w:t>목적</w:t></w:r></w:p>
<w:p><w:r><w:t>첫 줄</w:t><w:br/><w:t>둘째 줄</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>항목</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>값</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>기간</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>12</w:t></w:r></w:p><w:p><w:r><w:t>개월</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:p><w:r><w:instrText>숨은 필드</w:instrText></w:r></w:p>
</w:body></w:document>`,
	})
	var res readResult
	if err := call(t, find(t, Tools(dir), "read_internal_file"), `{"path":"문서.docx"}`, &res); err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"제1조 목적\n", "첫 줄\n둘째 줄\n", "항목\t값\n", "기간\t12 개월\n"} {
		if !strings.Contains(res.Content, want) {
			t.Errorf("%q 가 없다:\n%q", want, res.Content)
		}
	}
	if strings.Contains(res.Content, "숨은 필드") {
		t.Error("본문이 아닌 글자가 들어갔다")
	}
	writeZip(t, filepath.Join(dir, "빈.docx"), map[string]string{"other.xml": "<a/>"})
	if err := call(t, find(t, Tools(dir), "read_internal_file"), `{"path":"빈.docx"}`, nil); err == nil {
		t.Error("본문 없는 워드를 읽었다")
	}
}

// 확인한 뒤에 밖을 가리키는 링크로 바뀐 경로는 열지 않는다.
func TestOpenInsideRefusesSwappedLink(t *testing.T) {
	dir, outside := setup(t)
	root, err := openRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	secret := filepath.Join(outside, "swap-secret.txt")
	write(t, secret, "밖의 내용")
	p := filepath.Join(root, "swap.txt")
	write(t, p, "안의 내용")
	if f, err := openInside(root, p); err != nil {
		t.Fatalf("안의 파일을 열지 못했다: %v", err)
	} else {
		f.Close()
	}
	if err := os.Remove(p); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(secret, p); err != nil {
		t.Skip("링크를 만들 수 없다")
	}
	if f, err := openInside(root, p); err == nil {
		f.Close()
		t.Error("밖을 가리키는 링크를 열었다")
	}
	if f, err := openInside(root, secret); err == nil {
		f.Close()
		t.Error("폴더 밖의 경로를 열었다")
	}
}

func TestCellTextLimit(t *testing.T) {
	long := strings.Repeat("가", maxCell+10)
	if got := []rune(cellText(long)); len(got) != maxCell+1 {
		t.Errorf("칸 글자 수: %d", len(got))
	}
}
