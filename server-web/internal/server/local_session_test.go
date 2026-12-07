package server

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestLocalConsoleWorksWithoutLoginCookie(t *testing.T) {
	app, err := New(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = app.Close() })
	ts := httptest.NewServer(app.Handler())
	t.Cleanup(ts.Close)
	client := &http.Client{CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
		return http.ErrUseLastResponse
	}}
	response, err := client.Get(ts.URL + "/")
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	if response.StatusCode != http.StatusOK {
		t.Fatalf("console without cookies = %d", response.StatusCode)
	}
	response, err = client.Get(ts.URL + "/api/session")
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	var session struct {
		LoginRequired bool `json:"login_required"`
		User          struct {
			Role string `json:"role"`
		} `json:"user"`
	}
	if err := json.NewDecoder(response.Body).Decode(&session); err != nil {
		t.Fatal(err)
	}
	if response.StatusCode != http.StatusOK || session.LoginRequired || session.User.Role != "owner" {
		t.Fatalf("local session = status %d, %+v", response.StatusCode, session)
	}
	if len(response.Cookies()) != 0 {
		t.Fatal("local access must not mint login cookies")
	}
	response, err = client.Get(ts.URL + "/login.html")
	if err != nil {
		t.Fatal(err)
	}
	response.Body.Close()
	if response.StatusCode != http.StatusSeeOther || response.Header.Get("Location") != "/" {
		t.Fatalf("old login URL = %d, %q", response.StatusCode, response.Header.Get("Location"))
	}
}

func TestLocalConsoleKeepsHostAndOriginChecks(t *testing.T) {
	app, err := New(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = app.Close() })
	for _, test := range []struct{ host, origin string }{
		{"untrusted.example", ""},
		{"127.0.0.1:3313", "https://untrusted.example"},
	} {
		r := httptest.NewRequest(http.MethodGet, "http://127.0.0.1:3313/api/session", nil)
		r.Host = test.host
		if test.origin != "" {
			r.Header.Set("Origin", test.origin)
		}
		w := httptest.NewRecorder()
		app.Handler().ServeHTTP(w, r)
		if w.Code != http.StatusForbidden {
			t.Fatalf("request %+v = %d", test, w.Code)
		}
	}
}

func TestOwnerConsoleStillRequiresLoginByDefault(t *testing.T) {
	app, err := NewWithOwner(t.TempDir(), "offline-owner", "offline-owner-password")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = app.Close() })
	for _, path := range []string{"/api/session", "/api/backend/accounts"} {
		w := httptest.NewRecorder()
		app.Handler().ServeHTTP(w, httptest.NewRequest(http.MethodGet, "http://127.0.0.1:3313"+path, nil))
		if w.Code != http.StatusUnauthorized {
			t.Fatalf("default owner route %s = %d", path, w.Code)
		}
	}
	originalStore := app.authStore
	app.authStore = nil
	_, ok := app.sessionUser(httptest.NewRequest(http.MethodGet, "/", nil))
	app.authStore = originalStore
	if ok {
		t.Fatal("a missing authenticated store must fail closed")
	}
}

func TestLocalSessionHasNoCredentialFields(t *testing.T) {
	app, err := New(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = app.Close() })
	w := httptest.NewRecorder()
	app.Handler().ServeHTTP(w, httptest.NewRequest(http.MethodGet, "http://127.0.0.1/api/session", nil))
	raw, _ := io.ReadAll(w.Result().Body)
	var session map[string]any
	if err := json.Unmarshal(raw, &session); err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{"password", "token", "cookie"} {
		if _, exists := session[key]; exists {
			t.Fatalf("session exposed %s", key)
		}
	}
}
