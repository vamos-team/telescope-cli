package local

import (
	"archive/zip"
	"bytes"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

type kind int

const (
	kindNone kind = iota
	kindText
	kindXlsx
	kindDocx
)

var textExts = map[string]bool{".txt": true, ".md": true, ".csv": true, ".tsv": true, ".json": true,
	".xml": true, ".html": true, ".htm": true, ".yaml": true, ".yml": true}

func kindOf(name string) kind {
	ext := strings.ToLower(filepath.Ext(name))
	switch {
	case textExts[ext]:
		return kindText
	case ext == ".xlsx":
		return kindXlsx
	case ext == ".docx":
		return kindDocx
	}
	return kindNone
}

const (
	maxZipEntry = 64 << 20 // zip 안의 XML 하나를 푸는 한도
	maxCols     = 256      // 시트 한 줄의 칸 수 한도
	maxCell     = 32767    // 칸 하나의 글자 수 한도(엑셀의 한도와 같다)
	maxExtract  = 32 << 20 // 엑셀 파일 하나에서 옮기는 글의 한도
)

// errTooMuch 는 옮긴 글이 한도를 넘어 멈췄을 때다.
var errTooMuch = errors.New("too much text")

// extract 는 파일을 글로 바꾼다. note 는 읽는 사람에게 알릴 말이다.
// f 는 이미 사내 자료 폴더 안에서 연 파일이다. 여는 사이에 커진 파일도 10MB 까지만 읽는다.
func extract(f *os.File, name string) (text, note string, err error) {
	k := kindOf(name)
	if k == kindNone {
		ext := strings.ToLower(filepath.Ext(name))
		if ext == "" {
			ext = "확장자 없음"
		}
		return "", "", fmt.Errorf("%q 은(는) 읽지 못하는 형식(%s)입니다. 읽을 수 있는 형식은 txt, md, csv, tsv, json, xml, html, yaml, xlsx, docx 입니다", name, ext)
	}
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		return "", "", fmt.Errorf("%q 을(를) 읽지 못했습니다", name)
	}
	if st.Size() > maxFileBytes {
		return "", "", fmt.Errorf("%q 은(는) 10MB 를 넘어 읽지 않습니다", name)
	}
	switch k {
	case kindText:
		b, err := io.ReadAll(io.LimitReader(f, maxFileBytes+1))
		if err != nil {
			return "", "", fmt.Errorf("%q 을(를) 읽지 못했습니다", name)
		}
		if len(b) > maxFileBytes {
			return "", "", fmt.Errorf("%q 은(는) 10MB 를 넘어 읽지 않습니다", name)
		}
		text, note = decodeText(b)
		return text, note, nil
	case kindXlsx:
		cut := false
		text, cut, err = readXlsx(f, st.Size())
		if err != nil {
			return "", "", fmt.Errorf("%q 을(를) 엑셀 파일로 읽지 못했습니다. 파일이 깨졌거나 암호가 걸려 있을 수 있습니다", name)
		}
		note = "엑셀 파일을 시트별로 옮겼습니다. 한 줄이 한 행이고 칸은 탭으로 나뉩니다. 날짜 칸은 숫자(일련번호)로 보일 수 있습니다."
		if cut {
			note += " 내용이 너무 많아 뒷부분은 옮기지 못했습니다."
		}
		return text, note, nil
	case kindDocx:
		text, err = readDocx(f, st.Size())
		if err != nil {
			return "", "", fmt.Errorf("%q 을(를) 워드 파일로 읽지 못했습니다. 파일이 깨졌거나 암호가 걸려 있을 수 있습니다", name)
		}
		return text, "워드 파일의 본문 글자만 옮겼습니다. 표의 칸은 탭으로 나뉘고 그림, 머리말, 각주는 빠져 있습니다.", nil
	}
	return "", "", fmt.Errorf("%q 을(를) 읽지 못했습니다", name)
}

// decodeText 는 BOM 을 보고 UTF-8 이나 UTF-16 으로 읽는다.
func decodeText(b []byte) (string, string) {
	switch {
	case bytes.HasPrefix(b, []byte{0xEF, 0xBB, 0xBF}):
		b = b[3:]
	case bytes.HasPrefix(b, []byte{0xFF, 0xFE}), bytes.HasPrefix(b, []byte{0xFE, 0xFF}):
		big := b[0] == 0xFE
		b = b[2:]
		u := make([]uint16, 0, len(b)/2)
		for i := 0; i+1 < len(b); i += 2 {
			if big {
				u = append(u, uint16(b[i])<<8|uint16(b[i+1]))
			} else {
				u = append(u, uint16(b[i+1])<<8|uint16(b[i]))
			}
		}
		return normalizeNewlines(string(utf16.Decode(u))), ""
	}
	if utf8.Valid(b) {
		return normalizeNewlines(string(b)), ""
	}
	return normalizeNewlines(strings.ToValidUTF8(string(b), "�")),
		"이 파일은 UTF-8 로 저장되어 있지 않아 한글 등 일부 글자가 깨져 보일 수 있습니다. 깨진 부분의 내용은 짐작하지 말고 사용자에게 UTF-8 로 다시 저장해 달라고 안내해 주세요."
}

func normalizeNewlines(s string) string {
	s = strings.ReplaceAll(s, "\r\n", "\n")
	return strings.ReplaceAll(s, "\r", "\n")
}

func zipEntry(zr *zip.Reader, name string) ([]byte, error) {
	for _, f := range zr.File {
		if f.Name != name {
			continue
		}
		rc, err := f.Open()
		if err != nil {
			return nil, err
		}
		defer rc.Close()
		b, err := io.ReadAll(io.LimitReader(rc, maxZipEntry+1))
		if err != nil {
			return nil, err
		}
		if len(b) > maxZipEntry {
			return nil, errors.New("too large")
		}
		return b, nil
	}
	return nil, os.ErrNotExist
}

// ---------- xlsx ----------

// readXlsx 의 cut 은 한도를 넘어 뒷부분을 옮기지 못했다는 뜻이다.
func readXlsx(f *os.File, size int64) (text string, cut bool, err error) {
	zr, err := zip.NewReader(f, size)
	if err != nil {
		return "", false, err
	}

	var shared []string
	if b, err := zipEntry(zr, "xl/sharedStrings.xml"); err == nil {
		if shared, err = sharedStrings(b); err != nil {
			return "", false, err
		}
	}
	sheets := sheetList(zr)
	if len(sheets) == 0 {
		return "", false, errors.New("no sheets")
	}
	var out strings.Builder
	for _, s := range sheets {
		b, err := zipEntry(zr, s.file)
		if err != nil {
			continue
		}
		fmt.Fprintf(&out, "## 시트: %s\n", s.name)
		err = sheetRows(b, shared, &out)
		if errors.Is(err, errTooMuch) {
			cut = true
			break
		}
		if err != nil {
			return "", false, err
		}
		out.WriteString("\n")
	}
	return strings.TrimRight(out.String(), "\n") + "\n", cut, nil
}

// sharedStrings 는 <si> 마다의 글자를 차례로 모은다. 후리가나(<rPh>)는 뺀다.
func sharedStrings(b []byte) ([]string, error) {
	dec := xml.NewDecoder(bytes.NewReader(b))
	var out []string
	var cur strings.Builder
	inT, skip := false, 0
	for {
		tok, err := dec.Token()
		if err == io.EOF {
			return out, nil
		}
		if err != nil {
			return nil, err
		}
		switch t := tok.(type) {
		case xml.StartElement:
			switch t.Name.Local {
			case "si":
				cur.Reset()
			case "rPh":
				skip++
			case "t":
				inT = skip == 0
			}
		case xml.EndElement:
			switch t.Name.Local {
			case "si":
				out = append(out, cur.String())
			case "rPh":
				skip--
			case "t":
				inT = false
			}
		case xml.CharData:
			if inT {
				cur.Write(t)
			}
		}
	}
}

type sheetRef struct{ name, file string }

// sheetList 는 통합 문서의 시트 이름과 파일을 순서대로 구한다. 못 구하면 파일 이름 순으로 돌려준다.
func sheetList(zr *zip.Reader) []sheetRef {
	var wb struct {
		Sheets []struct {
			Name string `xml:"name,attr"`
			RID  string `xml:"http://schemas.openxmlformats.org/officeDocument/2006/relationships id,attr"`
		} `xml:"sheets>sheet"`
	}
	var rels struct {
		Rel []struct {
			ID     string `xml:"Id,attr"`
			Target string `xml:"Target,attr"`
		} `xml:"Relationship"`
	}
	wbXML, err1 := zipEntry(zr, "xl/workbook.xml")
	relXML, err2 := zipEntry(zr, "xl/_rels/workbook.xml.rels")
	if err1 == nil && err2 == nil && xml.Unmarshal(wbXML, &wb) == nil && xml.Unmarshal(relXML, &rels) == nil {
		target := map[string]string{}
		for _, r := range rels.Rel {
			t := r.Target
			if strings.HasPrefix(t, "/") {
				t = strings.TrimPrefix(t, "/")
			} else {
				t = path.Join("xl", t)
			}
			target[r.ID] = t
		}
		var out []sheetRef
		for _, s := range wb.Sheets {
			if f, ok := target[s.RID]; ok && strings.Contains(f, "worksheets/") {
				out = append(out, sheetRef{s.Name, f})
			}
		}
		if len(out) > 0 {
			return out
		}
	}
	var out []sheetRef
	for _, f := range zr.File {
		if strings.HasPrefix(f.Name, "xl/worksheets/") && strings.HasSuffix(f.Name, ".xml") && !strings.Contains(f.Name, "_rels") {
			out = append(out, sheetRef{strings.TrimSuffix(path.Base(f.Name), ".xml"), f.Name})
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if len(out[i].file) != len(out[j].file) {
			return len(out[i].file) < len(out[j].file)
		}
		return out[i].file < out[j].file
	})
	return out
}

// colIndex 는 "BC12" 에서 열 번호(0부터)를 구한다. 없으면 -1.
func colIndex(ref string) int {
	n := 0
	for _, r := range ref {
		switch {
		case r >= 'A' && r <= 'Z':
			n = n*26 + int(r-'A') + 1
		case r >= 'a' && r <= 'z':
			n = n*26 + int(r-'a') + 1
		default:
			return n - 1
		}
		if n > maxCols*4 {
			return n - 1
		}
	}
	return n - 1
}

// cellText 는 칸 안의 줄바꿈과 탭을 빈칸으로 바꿔 한 줄에 한 행이 되게 한다.
func cellText(s string) string {
	s = strings.TrimSpace(strings.NewReplacer("\r\n", " ", "\n", " ", "\r", " ", "\t", " ").Replace(s))
	if len(s) > maxCell && utf8.RuneCountInString(s) > maxCell {
		s = string([]rune(s)[:maxCell]) + "…"
	}
	return s
}

func sheetRows(b []byte, shared []string, out *strings.Builder) error {
	dec := xml.NewDecoder(bytes.NewReader(b))
	var row []string
	var val strings.Builder
	var ctype string
	col, next := -1, 0
	inV, inIS, inT := false, false, false
	for {
		tok, err := dec.Token()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		switch t := tok.(type) {
		case xml.StartElement:
			switch t.Name.Local {
			case "row":
				row, next = row[:0], 0
			case "c":
				ctype, col = "", -1
				for _, a := range t.Attr {
					switch a.Name.Local {
					case "t":
						ctype = a.Value
					case "r":
						col = colIndex(a.Value)
					}
				}
				if col < 0 {
					col = next
				}
				val.Reset()
			case "v":
				inV = true
			case "is":
				inIS = true
			case "t":
				inT = inIS
			}
		case xml.EndElement:
			switch t.Name.Local {
			case "v":
				inV = false
			case "is":
				inIS = false
			case "t":
				inT = false
			case "c":
				v := val.String()
				switch ctype {
				case "s":
					if i, err := strconv.Atoi(strings.TrimSpace(v)); err == nil && i >= 0 && i < len(shared) {
						v = shared[i]
					} else {
						v = ""
					}
				case "b":
					if strings.TrimSpace(v) == "1" {
						v = "TRUE"
					} else if strings.TrimSpace(v) == "0" {
						v = "FALSE"
					}
				}
				next = col + 1
				if v = cellText(v); v != "" && col < maxCols {
					for len(row) < col {
						row = append(row, "")
					}
					row = append(row, v)
				}
			case "row":
				if len(row) > 0 {
					out.WriteString(strings.Join(row, "\t"))
					out.WriteString("\n")
					if out.Len() > maxExtract {
						return errTooMuch
					}
				}
			}
		case xml.CharData:
			if inV || inT {
				val.Write(t)
			}
		}
	}
}

// ---------- docx ----------

func readDocx(f *os.File, size int64) (string, error) {
	zr, err := zip.NewReader(f, size)
	if err != nil {
		return "", err
	}
	b, err := zipEntry(zr, "word/document.xml")
	if err != nil {
		return "", err
	}
	dec := xml.NewDecoder(bytes.NewReader(b))
	var out strings.Builder
	inT, cellDepth := false, 0
	for {
		tok, err := dec.Token()
		if err == io.EOF {
			break
		}
		if err != nil {
			return "", err
		}
		switch t := tok.(type) {
		case xml.StartElement:
			switch t.Name.Local {
			case "t":
				inT = true
			case "tab":
				out.WriteString(" ")
			case "br", "cr":
				if cellDepth > 0 {
					out.WriteString(" ")
				} else {
					out.WriteString("\n")
				}
			case "tc":
				cellDepth++
			}
		case xml.EndElement:
			switch t.Name.Local {
			case "t":
				inT = false
			case "p":
				if cellDepth > 0 {
					out.WriteString(" ")
				} else {
					out.WriteString("\n")
				}
			case "tc":
				cellDepth--
				out.WriteString("\t")
			case "tr":
				out.WriteString("\n")
			}
		case xml.CharData:
			if inT {
				out.Write(t)
			}
		}
	}
	// 줄 끝의 빈칸과 탭을 다듬는다.
	lines := strings.Split(out.String(), "\n")
	for i, ln := range lines {
		cells := strings.Split(ln, "\t")
		for j := range cells {
			cells[j] = strings.TrimSpace(cells[j])
		}
		lines[i] = strings.TrimRight(strings.Join(cells, "\t"), "\t ")
	}
	return strings.TrimRight(strings.Join(lines, "\n"), "\n") + "\n", nil
}
