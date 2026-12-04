// The probe methods. One binary serves every probe package; what a package
// may do comes from its manifest, what a run tries comes from the driver's
// probe-config.json in the backend's own data directory (its HOME).
//
//	probe.plan  -> {home, config} (config null until the driver wrote it); writes probe-hello.json once
//	probe.step  -> runs one native or bridge step, returns {label, ok, code, message, value}
//	probe.save  -> writes the view's collected results to probe-results.json
//
// The driver judges the results; the probe only records what happened.
package main

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"
)

func home() string {
	if h := os.Getenv("HOME"); h != "" {
		return h
	}
	if h := os.Getenv("USERPROFILE"); h != "" {
		return h
	}
	wd, _ := os.Getwd()
	return wd
}

var helloOnce sync.Once

func dispatch(id any, name string, args map[string]any, rt map[string]any) {
	defer func() {
		if r := recover(); r != nil {
			pluginError(id, "PROBE_PANIC", fmt.Sprint(r))
		}
	}()
	switch name {
	case "probe.plan":
		helloOnce.Do(func() { writeJSON("probe-hello.json", envReport(rt)) })
		var cfg any
		if b, err := os.ReadFile(filepath.Join(home(), "probe-config.json")); err == nil {
			_ = json.Unmarshal(b, &cfg)
		}
		respond(id, map[string]any{"home": home(), "config": cfg})
	case "probe.step":
		step, _ := args["step"].(map[string]any)
		respond(id, runStep(id, step, rt))
	case "probe.save":
		writeJSON("probe-results.json", args)
		respond(id, map[string]any{"saved": true})
	case "channel.start":
		respond(id, channelStart(args))
	case "channel.stop":
		channelStop(fmt.Sprint(args["ref"]))
		respond(id, map[string]any{"stopped": true})
	case "channel.send":
		v, err := channelSend(id, args)
		if err != nil {
			pluginError(id, err.Code, err.Message)
			return
		}
		respond(id, v)
	default:
		pluginError(id, "METHOD_NOT_FOUND", "unknown method")
	}
}

func writeJSON(name string, v any) {
	b, _ := json.MarshalIndent(v, "", " ")
	tmp := filepath.Join(home(), name+".tmp")
	if err := os.WriteFile(tmp, b, 0o600); err == nil {
		_ = os.Rename(tmp, filepath.Join(home(), name))
	}
}

func envReport(rt map[string]any) map[string]any {
	exe, _ := os.Executable()
	wd, _ := os.Getwd()
	env := map[string]string{}
	for _, k := range []string{"HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "PATH"} {
		env[k] = os.Getenv(k)
	}
	return map[string]any{"home": home(), "cwd": wd, "exe": exe, "pid": os.Getpid(), "goos": runtime.GOOS, "goarch": runtime.GOARCH,
		"env": env, "pluginId": rt["pluginId"], "packageVersion": rt["packageVersion"], "at": time.Now().UTC().Format(time.RFC3339)}
}

func str(m map[string]any, k string) string { s, _ := m[k].(string); return s }

// wsData is a network.websocket.message part's bytes as text: the Host sends
// every part base64-encoded (0.2.53), text frames cut on UTF-8 boundaries.
func wsData(m map[string]any) string {
	data := str(m, "data")
	if str(m, "encoding") != "base64" {
		return data
	}
	raw, err := base64.StdEncoding.DecodeString(data)
	if err != nil {
		return ""
	}
	return string(raw)
}

// wsParts joins the parts of one WebSocket message: the Host cuts a message
// into 32 KiB parts with more: true on every part but the last (0.2.53).
type wsParts struct{ buf map[string][]byte }

func newWSParts() *wsParts { return &wsParts{buf: map[string][]byte{}} }

// add takes one network.websocket.message payload and returns the whole
// message and true when it was the last part.
func (w *wsParts) add(m map[string]any) (string, bool) {
	id := fmt.Sprint(m["socketId"])
	w.buf[id] = append(w.buf[id], wsData(m)...)
	if more, _ := m["more"].(bool); more {
		return "", false
	}
	whole := string(w.buf[id])
	delete(w.buf, id)
	return whole, true
}

func num(m map[string]any, k string, d float64) float64 {
	if f, ok := m[k].(float64); ok {
		return f
	}
	return d
}

func outcome(label string, err error, value any) map[string]any {
	r := map[string]any{"label": label, "ok": err == nil, "value": value}
	if err != nil {
		r["code"] = "OS_ERROR"
		r["message"] = err.Error()
		if be, ok := err.(*bridgeError); ok {
			r["code"] = be.Code
			r["message"] = be.Message
		}
	}
	return r
}

// runStep: kind "native" runs an OS operation inside the sandbox; kind
// "bridge" sends one Host bridge request; kind "ws" runs a WebSocket round
// trip through the network port.
func runStep(id any, step map[string]any, rt map[string]any) map[string]any {
	label := str(step, "label")
	switch str(step, "kind") {
	case "bridge":
		args, _ := step["arguments"].(map[string]any)
		v, be := bridge(callOrigin(id), str(step, "port"), str(step, "operation"), args, time.Duration(num(step, "timeoutMs", 28000))*time.Millisecond)
		if be != nil {
			return outcome(label, be, nil)
		}
		return outcome(label, nil, trim(v))
	case "ws":
		return wsRoundTrip(id, label, step)
	case "native":
		v, err := native(step, rt)
		return outcome(label, err, v)
	}
	return map[string]any{"label": label, "ok": false, "code": "PROBE_BAD_STEP"}
}

// trim keeps a recorded value small: strings over 4 KiB are cut.
func trim(v any) any {
	switch t := v.(type) {
	case string:
		if len(t) > 4096 {
			return t[:4096] + "…"
		}
	case map[string]any:
		for k, x := range t {
			t[k] = trim(x)
		}
	case []any:
		for i, x := range t {
			t[i] = trim(x)
		}
	}
	return v
}

func native(step map[string]any, rt map[string]any) (any, error) {
	path := str(step, "path")
	if path == "" {
		path = filepath.Join(home(), "probe-own.txt")
	}
	switch str(step, "op") {
	case "env":
		return envReport(rt), nil
	case "read":
		b, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		return map[string]any{"bytes": len(b)}, nil
	case "write":
		return map[string]any{"path": path}, os.WriteFile(path, []byte("probe "+time.Now().UTC().Format(time.RFC3339)), 0o600)
	case "delete":
		return nil, os.Remove(path)
	case "list":
		es, err := os.ReadDir(path)
		if err != nil {
			return nil, err
		}
		return map[string]any{"entries": len(es)}, nil
	case "stat":
		st, err := os.Stat(path)
		if err != nil {
			return nil, err
		}
		return map[string]any{"size": st.Size(), "dir": st.IsDir()}, nil
	case "spawn":
		var argv []string
		for _, a := range step["argv"].([]any) {
			argv = append(argv, fmt.Sprint(a))
		}
		cmd := exec.Command(argv[0], argv[1:]...)
		done := make(chan struct{})
		var out []byte
		var err error
		go func() { out, err = cmd.CombinedOutput(); close(done) }()
		select {
		case <-done:
		case <-time.After(15 * time.Second):
			if cmd.Process != nil {
				_ = cmd.Process.Kill()
			}
			return nil, fmt.Errorf("spawn timeout")
		}
		code := -1
		if cmd.ProcessState != nil {
			code = cmd.ProcessState.ExitCode()
		}
		o := string(out)
		if len(o) > 2048 {
			o = o[:2048]
		}
		// A child that started but whose own action failed is reported as the
		// spawn succeeding with that exit code; the driver judges both.
		if err != nil && code < 0 {
			return nil, err
		}
		return map[string]any{"exitCode": code, "output": o}, nil
	case "dial":
		c, err := net.DialTimeout("tcp", str(step, "addr"), 4*time.Second)
		if err != nil {
			return nil, err
		}
		c.Close()
		return map[string]any{"connected": true}, nil
	case "resolve":
		addrs, err := net.LookupHost(str(step, "name"))
		return map[string]any{"addrs": addrs}, err
	case "exit":
		logf("exiting on request")
		os.Exit(int(num(step, "code", 3)))
	case "garbage":
		writeMu.Lock()
		os.Stdout.Write([]byte("this is not a frame\n"))
		writeMu.Unlock()
		time.Sleep(2 * time.Second)
		return map[string]any{"wrote": true}, nil
	case "spin":
		secs := num(step, "seconds", 30)
		threads := int(num(step, "threads", float64(runtime.NumCPU())))
		end := time.Now().Add(time.Duration(secs) * time.Second)
		var wg sync.WaitGroup
		for i := 0; i < threads; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				x := 0
				for time.Now().Before(end) {
					for j := 0; j < 1_000_000; j++ {
						x += j
					}
				}
				_ = x
			}()
		}
		wg.Wait()
		return map[string]any{"spun": secs, "threads": threads}, nil
	case "mem":
		mb := int(num(step, "mb", 1024))
		hold := num(step, "seconds", 60)
		buf := make([][]byte, 0, mb)
		for i := 0; i < mb; i++ {
			b := make([]byte, 1<<20)
			for j := range b {
				b[j] = byte(j)
			}
			buf = append(buf, b)
		}
		time.Sleep(time.Duration(hold) * time.Second)
		return map[string]any{"heldMB": len(buf)}, nil
	default:
		if v, err, ok := nativePlatform(step); ok {
			return v, err
		}
	}
	return nil, fmt.Errorf("unknown op %q", str(step, "op"))
}

// wsRoundTrip: websocket_open is a long-lived bridge request that completes
// when the socket closes; open/message arrive as Host events on this call's
// origin.
func wsRoundTrip(id any, label string, step map[string]any) map[string]any {
	origin := callOrigin(id)
	events := eventsFor(origin)
	defer dropEvents(origin)
	type openResult struct {
		v  any
		be *bridgeError
	}
	closed := make(chan openResult, 1)
	go func() {
		v, be := bridge(origin, "network", "websocket_open", map[string]any{"url": str(step, "url")}, 28*time.Second)
		closed <- openResult{v, be}
	}()
	tr := map[string]any{"label": label}
	wait := func(want string) (map[string]any, bool) {
		deadline := time.After(10 * time.Second)
		for {
			select {
			case e := <-events:
				if e.Event == want {
					return e.Payload, true
				}
			case r := <-closed:
				closed <- r
				return nil, false
			case <-deadline:
				return nil, false
			}
		}
	}
	open, ok := wait("network.websocket.open")
	if !ok {
		select {
		case r := <-closed:
			if r.be != nil {
				tr["ok"], tr["code"], tr["message"] = false, r.be.Code, r.be.Message
				return tr
			}
			tr["value"] = r.v
		default:
		}
		tr["ok"], tr["code"] = false, "PROBE_NO_OPEN"
		return tr
	}
	socketID := open["socketId"]
	tr["opened"] = true
	text := str(step, "send")
	if _, be := bridge(origin, "network", "websocket_send", map[string]any{"socketId": socketID, "data": text}, 10*time.Second); be != nil {
		tr["ok"], tr["code"], tr["stage"] = false, be.Code, "send"
		return tr
	}
	tr["sent"] = true
	parts := newWSParts()
	for {
		msg, ok := wait("network.websocket.message")
		if !ok {
			break
		}
		if whole, done := parts.add(msg); done {
			tr["received"] = whole
			break
		}
		tr["parts"] = num(tr, "parts", 0) + 1
	}
	if _, be := bridge(origin, "network", "websocket_close", map[string]any{"socketId": socketID, "code": 1000}, 10*time.Second); be != nil {
		tr["closeCode"] = be.Code
	}
	select {
	case r := <-closed:
		tr["closed"] = r.v
	case <-time.After(10 * time.Second):
		tr["closed"] = nil
	}
	got, _ := tr["received"].(string)
	tr["ok"] = strings.Contains(got, text)
	return tr
}
