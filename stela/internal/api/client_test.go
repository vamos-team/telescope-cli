package api

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestRequestsCarryUserAgent(t *testing.T) {
	var got string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = r.Header.Get("User-Agent")
		w.Write([]byte(`{"data":{}}`))
	}))
	defer srv.Close()

	old := UserAgent
	UserAgent = "stela/9.9.9"
	defer func() { UserAgent = old }()

	if err := New(srv.URL, nil).Do(context.Background(), "GET", "/api/v1/x", nil, nil, nil); err != nil {
		t.Fatal(err)
	}
	if got != "stela/9.9.9" {
		t.Fatalf("User-Agent = %q", got)
	}
}
