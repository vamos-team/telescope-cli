package api

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestRequestsCarryUserAgent(t *testing.T) {
	var got, source string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.Header.Get("User-Agent")
		source = r.Header.Get("X-Client-Source")
		w.Write([]byte(`{"data":{}}`))
	}))
	defer srv.Close()

	old := UserAgent
	UserAgent = "stella/9.9.9"
	defer func() { UserAgent = old }()

	if err := New(srv.URL, nil).Do(context.Background(), "GET", "/api/v1/x", nil, nil, nil); err != nil {
		t.Fatal(err)
	}
	if got != "stella/9.9.9" {
		t.Fatalf("User-Agent = %q", got)
	}
	// telescope 가 아는 출처 값은 예전 이름이다.
	if source != "stela" {
		t.Fatalf("X-Client-Source = %q", source)
	}
}
