// Navide Backend Wire v1 for the VM acceptance probes: stdio JSON-RPC, one
// compact frame per line. Only what the probes use: navide/health,
// navide/call, subscriptions/listen, bridge requests (navide/host/call) and
// Host events (navide/host/event). stdout carries frames only; logs go to
// stderr.
package main

import (
	"bufio"
	cryptorand "crypto/rand"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"sync"
	"time"
)

const (
	protocolRevision  = "2026-07-28"
	serverInfoKey     = "io.modelcontextprotocol/serverInfo"
	subscriptionIDKey = "io.modelcontextprotocol/subscriptionId"
	eventFilterKey    = "dev.navide/pluginEvents"
	maxFrameBytes     = 1 << 20
)

var serverInfo = map[string]any{"name": "navide-vm-probe", "version": "1.0.0"}

type bridgeError struct{ Code, Message string }

func (e bridgeError) Error() string { return e.Code }

type bridgeReply struct {
	value any
	err   *bridgeError
}

type hostEvent struct {
	Event   string
	Payload map[string]any
}

var wire = struct {
	sync.Mutex
	pending       map[string]chan bridgeReply
	events        map[string]chan hostEvent // origin key -> Host events for it
	subscriptions map[string][]string       // subscription id -> accepted events
	lastSub       any
}{
	pending:       map[string]chan bridgeReply{},
	events:        map[string]chan hostEvent{},
	subscriptions: map[string][]string{},
}

var writeMu sync.Mutex

func writeFrame(frame any) {
	b, err := json.Marshal(frame)
	if err != nil {
		logf("marshal: %v", err)
		return
	}
	writeMu.Lock()
	defer writeMu.Unlock()
	os.Stdout.Write(append(b, '\n'))
}

func logf(format string, a ...any) { fmt.Fprintf(os.Stderr, "[probe] "+format+"\n", a...) }

func randomID() string {
	b := make([]byte, 12)
	if _, err := cryptorand.Read(b); err != nil {
		return fmt.Sprint(time.Now().UnixNano())
	}
	return fmt.Sprintf("%x", b)
}

func originKey(origin map[string]any) string {
	return fmt.Sprint(origin["kind"], ":", origin["requestId"])
}

func callOrigin(id any) map[string]any { return map[string]any{"kind": "call", "requestId": id} }

// eventsFor returns the channel that receives Host events for an origin; the
// caller drops it with dropEvents when done.
func eventsFor(origin map[string]any) chan hostEvent {
	wire.Lock()
	defer wire.Unlock()
	k := originKey(origin)
	if wire.events[k] == nil {
		wire.events[k] = make(chan hostEvent, 256)
	}
	return wire.events[k]
}

func dropEvents(origin map[string]any) {
	wire.Lock()
	delete(wire.events, originKey(origin))
	wire.Unlock()
}

// bridge sends one navide/host/call and waits for its answer. A port the
// running Host does not know is a protocol violation and ends the backend,
// so the driver only asks for ports the build under test has.
func bridge(origin map[string]any, port, operation string, args any, timeout time.Duration) (any, *bridgeError) {
	id := "bridge:" + randomID()
	ch := make(chan bridgeReply, 1)
	wire.Lock()
	wire.pending[id] = ch
	wire.Unlock()
	defer func() { wire.Lock(); delete(wire.pending, id); wire.Unlock() }()
	if args == nil {
		args = map[string]any{}
	}
	writeFrame(map[string]any{"jsonrpc": "2.0", "id": id, "method": "navide/host/call", "params": map[string]any{
		"origin": map[string]any{"kind": origin["kind"], "requestId": origin["requestId"]}, "port": port, "operation": operation, "arguments": args,
	}})
	select {
	case r := <-ch:
		return r.value, r.err
	case <-time.After(timeout):
		writeFrame(map[string]any{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": map[string]any{"requestId": id, "reason": "probe timeout"}})
		return nil, &bridgeError{Code: "PROBE_TIMEOUT"}
	}
}

func respond(id any, value any) {
	result := map[string]any{"resultType": "complete", "_meta": map[string]any{serverInfoKey: serverInfo}}
	if value != nil {
		result["value"] = value
	}
	writeFrame(map[string]any{"jsonrpc": "2.0", "id": id, "result": result})
}

func pluginError(id any, code, message string) {
	writeFrame(map[string]any{"jsonrpc": "2.0", "id": id, "error": map[string]any{"code": 1000, "message": message, "data": map[string]any{"code": code}}})
}

func protocolError(id any) {
	f := map[string]any{"jsonrpc": "2.0", "error": map[string]any{"code": -32600, "message": "Invalid request"}}
	if id != nil {
		f["id"] = id
	}
	writeFrame(f)
}

// emit delivers a package event to every subscription that accepted it.
func emit(event string, payload any) int {
	wire.Lock()
	var ids []any
	for id, evs := range wire.subscriptions {
		for _, e := range evs {
			if e == event {
				ids = append(ids, id)
			}
		}
	}
	wire.Unlock()
	for _, id := range ids {
		writeFrame(map[string]any{"jsonrpc": "2.0", "method": "notifications/navide/event", "params": map[string]any{
			"_meta": map[string]any{subscriptionIDKey: id}, "event": event, "payload": payload,
		}})
	}
	return len(ids)
}

func handleFrame(f map[string]any) {
	id := f["id"]
	if s, ok := id.(string); ok && strings.HasPrefix(s, "bridge:") && f["method"] == nil {
		wire.Lock()
		ch := wire.pending[s]
		wire.Unlock()
		if ch == nil {
			return
		}
		if res, ok := f["result"].(map[string]any); ok {
			ch <- bridgeReply{value: res["value"]}
			return
		}
		e := &bridgeError{Code: "BACKEND_UNAVAILABLE"}
		if em, ok := f["error"].(map[string]any); ok {
			e.Message, _ = em["message"].(string)
			if d, ok := em["data"].(map[string]any); ok {
				if c, ok := d["code"].(string); ok {
					e.Code = c
				}
			}
		}
		ch <- bridgeReply{err: e}
		return
	}
	method, _ := f["method"].(string)
	params, _ := f["params"].(map[string]any)
	switch method {
	case "navide/host/event":
		origin, _ := params["origin"].(map[string]any)
		ev, _ := params["event"].(string)
		payload, _ := params["payload"].(map[string]any)
		if origin == nil {
			return
		}
		wire.Lock()
		ch := wire.events[originKey(origin)]
		wire.Unlock()
		if ch != nil {
			select {
			case ch <- hostEvent{Event: ev, Payload: payload}:
			default:
			}
		}
	case "notifications/cancelled":
		if rid, ok := params["requestId"]; ok {
			wire.Lock()
			delete(wire.subscriptions, fmt.Sprint(rid))
			if ch := wire.pending[fmt.Sprint(rid)]; ch != nil {
				ch <- bridgeReply{err: &bridgeError{Code: "USER_CANCELLED"}}
			}
			wire.Unlock()
			channelStopAllFor(fmt.Sprint(rid))
		}
	case "navide/health":
		meta, _ := params["_meta"].(map[string]any)
		respond(id, map[string]any{"method": "navide/health", "protocolVersion": meta["io.modelcontextprotocol/protocolVersion"],
			"requestIdIsNonNull": id != nil, "clientCapabilities": meta["io.modelcontextprotocol/clientCapabilities"]})
	case "subscriptions/listen":
		n, _ := params["notifications"].(map[string]any)
		raw, _ := n[eventFilterKey].([]any)
		var accepted []string
		for _, e := range raw {
			if s, ok := e.(string); ok {
				accepted = append(accepted, s)
			}
		}
		wire.Lock()
		wire.subscriptions[fmt.Sprint(id)] = accepted
		wire.lastSub = id
		wire.Unlock()
		writeFrame(map[string]any{"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged", "params": map[string]any{
			"_meta": map[string]any{subscriptionIDKey: id}, "notifications": map[string]any{eventFilterKey: accepted},
		}})
	case "navide/call":
		name, _ := params["name"].(string)
		args, _ := params["arguments"].(map[string]any)
		runtime, _ := params["runtime"].(map[string]any)
		go dispatch(id, name, args, runtime)
	default:
		if id != nil {
			protocolError(id)
		}
	}
}

func main() {
	sc := bufio.NewScanner(os.Stdin)
	sc.Buffer(make([]byte, 0, 64*1024), maxFrameBytes+1)
	for sc.Scan() {
		var f map[string]any
		if err := json.Unmarshal(sc.Bytes(), &f); err != nil {
			os.Exit(2)
		}
		handleFrame(f)
	}
}
