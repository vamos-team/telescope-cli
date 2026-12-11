package local

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"testing"
)

func bigBook(t *testing.T, dir string) {
	t.Helper()
	row := func(s string) string {
		return `<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>` + s + `</t></is></c></row></sheetData></worksheet>`
	}
	writeZip(t, filepath.Join(dir, "큰표.xlsx"), map[string]string{
		"xl/workbook.xml":            `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="첫째" sheetId="1" r:id="rId1"/><sheet name="둘째" sheetId="2" r:id="rId2"/></sheets></workbook>`,
		"xl/_rels/workbook.xml.rels": `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="x" Target="worksheets/sheet2.xml"/></Relationships>`,
		"xl/worksheets/sheet1.xml":   row("앞 시트의 값"),
		"xl/worksheets/sheet2.xml":   row("뒤 시트의 값" + strings.Repeat(" ", 4000)),
	})
}

// 파일 하나에서 푸는 양이 한도를 넘으면 거기까지만 읽고, 뒷부분을 옮기지 못했다고 알린다.
func TestXlsxUnpackBudget(t *testing.T) {
	old := maxZipTotal
	maxZipTotal = 3000
	defer func() { maxZipTotal = old }()
	dir := t.TempDir()
	bigBook(t, dir)
	var res readResult
	if err := call(t, find(t, Tools(dir), "read_internal_file"), `{"path":"큰표.xlsx"}`, &res); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(res.Content, "앞 시트의 값") || strings.Contains(res.Content, "뒤 시트의 값") {
		t.Fatalf("한도 안의 시트만 읽어야 합니다: %q", res.Content)
	}
	if res.Note == "" {
		t.Fatal("뒷부분을 옮기지 못했다는 안내가 없습니다")
	}
}

// 읽는 도중에 멈추면(Ctrl-C) 바로 놓는다.
func TestSearchStopsWhenCancelled(t *testing.T) {
	dir := t.TempDir()
	bigBook(t, dir)
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	_, err := find(t, Tools(dir), "search_internal_files").Run(ctx, json.RawMessage(`{"query":"값"}`))
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("멈췄는데 끝까지 읽었습니다: %v", err)
	}
}
