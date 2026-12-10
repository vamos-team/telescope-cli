package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestListReportsNewestFirst(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string, at time.Time) {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		if err := os.Chtimes(p, at, at); err != nil {
			t.Fatal(err)
		}
	}
	t0 := time.Date(2026, 12, 8, 9, 5, 0, 0, time.Local)
	write("2026-12-08 SKT 수익성.html", `<div class="flag">사내 자료 포함 · 밖으로</div>`, t0)
	write("2026-12-09 3사 비교.html", "<p>공개 자료</p>", t0.Add(24*time.Hour))
	write("메모.txt", "x", t0.Add(48*time.Hour))
	write(".숨김.html", "x", t0.Add(48*time.Hour))
	got, err := listReports(dir, 30)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 2 || got[0].Name != "3사 비교" || got[1].Name != "SKT 수익성" {
		t.Fatalf("got %+v", got)
	}
	if got[1].Info != "12월 8일 09:05 · 사내 자료 포함" || got[0].Info != "12월 9일 09:05" {
		t.Errorf("info %q / %q", got[0].Info, got[1].Info)
	}
	if one, _ := listReports(dir, 1); len(one) != 1 {
		t.Errorf("limit: %d", len(one))
	}
	if none, err := listReports(filepath.Join(dir, "없음"), 30); err != nil || len(none) != 0 {
		t.Errorf("없는 폴더: %v %v", none, err)
	}
}
