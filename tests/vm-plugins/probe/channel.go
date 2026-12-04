// C3 channel adapter half of the probe (package vmprobe.channel). The Host
// opens a subscription for channel.inbound / channel.status, then calls
// channel.start with an opaque ref. Every request to the fake chat service
// goes through the C2 network port; the bot token is only ever the slot
// {{secret.<ref>.token}}, which the Host fills in and redacts from what comes
// back. channel-debug.json records what the probe actually saw, so the
// driver can check the token never reached it.
//
//	adapter "poll": GET  <server_url>/bot<token>/getUpdates?offset=N  every second
//	adapter "ws"  : websocket_open <ws_url>?token=<token>, one JSON message per chat message
//	both          : POST <server_url>/bot<token>/sendMessage for replies
package main

import (
	"encoding/json"
	"fmt"
	"strings"
	"sync"
	"time"
)

type channelRun struct {
	ref, adapter, serverURL, wsURL string
	sub                            any
	stop                           chan struct{}
}

var chans = struct {
	sync.Mutex
	runs  map[string]*channelRun
	debug map[string]any
}{runs: map[string]*channelRun{}, debug: map[string]any{"bodies": []any{}, "errors": []any{}, "inbound": 0}}

func debugNote(key string, v any) {
	chans.Lock()
	defer chans.Unlock()
	switch key {
	case "bodies", "errors":
		l := append(chans.debug[key].([]any), trim(v))
		if len(l) > 8 {
			l = l[len(l)-8:]
		}
		chans.debug[key] = l
	case "inbound":
		chans.debug["inbound"] = chans.debug["inbound"].(int) + 1
	default:
		chans.debug[key] = v
	}
	writeJSON("channel-debug.json", chans.debug)
}

func secretSlot(ref string) string { return "{{secret." + ref + ".token}}" }

func channelStart(args map[string]any) map[string]any {
	ref := str(args, "ref")
	cfg, _ := args["config"].(map[string]any)
	wire.Lock()
	sub := wire.lastSub
	wire.Unlock()
	run := &channelRun{ref: ref, adapter: str(args, "adapterId"), serverURL: strings.TrimRight(str(cfg, "server_url"), "/"), sub: sub, stop: make(chan struct{})}
	run.wsURL = strings.Replace(strings.Replace(run.serverURL, "https://", "wss://", 1), "http://", "ws://", 1) + "/ws"
	chans.Lock()
	if old := chans.runs[ref]; old != nil {
		close(old.stop)
	}
	chans.runs[ref] = run
	chans.Unlock()
	debugNote("started", map[string]any{"ref": ref, "adapter": run.adapter, "serverURL": run.serverURL, "subscription": fmt.Sprint(sub)})
	if run.adapter == "ws" {
		go run.websocket()
	} else {
		go run.poll()
	}
	return map[string]any{"started": true}
}

func channelStop(ref string) {
	chans.Lock()
	defer chans.Unlock()
	if r := chans.runs[ref]; r != nil {
		close(r.stop)
		delete(chans.runs, ref)
	}
}

func channelStopAllFor(subID string) {
	chans.Lock()
	defer chans.Unlock()
	for ref, r := range chans.runs {
		if fmt.Sprint(r.sub) == subID {
			close(r.stop)
			delete(chans.runs, ref)
		}
	}
}

func (r *channelRun) origin() map[string]any {
	return map[string]any{"kind": "subscription", "requestId": r.sub}
}

func (r *channelRun) status(connected bool, errText string) {
	s := map[string]any{"connected": connected, "displayName": "Probe Chat (" + r.adapter + ")"}
	if errText != "" {
		s["error"] = errText
	}
	emit("channel.status", map[string]any{"ref": r.ref, "status": s})
	debugNote("lastStatus", s)
}

func (r *channelRun) inbound(m map[string]any) {
	msg := map[string]any{
		"chatId": fmt.Sprint(m["chat_id"]), "senderId": fmt.Sprint(m["sender_id"]), "senderName": fmt.Sprint(m["sender_name"]),
		"text": fmt.Sprint(m["text"]), "messageId": fmt.Sprint(m["message_id"]), "isDirect": m["is_direct"] == true,
	}
	emit("channel.inbound", map[string]any{"ref": r.ref, "message": msg})
	debugNote("inbound", nil)
}

func (r *channelRun) poll() {
	offset := 0
	connected := false
	for {
		select {
		case <-r.stop:
			return
		case <-time.After(time.Second):
		}
		url := fmt.Sprintf("%s/bot%s/getUpdates?offset=%d", r.serverURL, secretSlot(r.ref), offset)
		v, be := bridge(r.origin(), "network", "fetch", map[string]any{"url": url, "timeoutMs": 10000}, 15*time.Second)
		if be != nil {
			debugNote("errors", map[string]any{"code": be.Code, "message": be.Message})
			if connected || offset == 0 {
				r.status(false, be.Code)
			}
			connected = false
			continue
		}
		res, _ := v.(map[string]any)
		body := str(res, "body")
		debugNote("bodies", body)
		var parsed struct {
			Result []struct {
				UpdateID int            `json:"update_id"`
				Message  map[string]any `json:"message"`
			} `json:"result"`
		}
		if json.Unmarshal([]byte(body), &parsed) != nil {
			continue
		}
		if !connected {
			connected = true
			r.status(true, "")
		}
		for _, u := range parsed.Result {
			if u.UpdateID >= offset {
				offset = u.UpdateID + 1
			}
			r.inbound(u.Message)
		}
	}
}

func (r *channelRun) websocket() {
	origin := r.origin()
	events := eventsFor(origin)
	for {
		closed := make(chan *bridgeError, 1)
		parts := newWSParts()
		go func() {
			_, be := bridge(origin, "network", "websocket_open", map[string]any{"url": r.wsURL + "?token=" + secretSlot(r.ref)}, 24*time.Hour)
			closed <- be
		}()
	loop:
		for {
			select {
			case <-r.stop:
				return
			case be := <-closed:
				code := "closed"
				if be != nil {
					code = be.Code
					debugNote("errors", map[string]any{"code": be.Code, "message": be.Message})
				}
				r.status(false, code)
				break loop
			case e := <-events:
				switch e.Event {
				case "network.websocket.open":
					r.status(true, "")
				case "network.websocket.message":
					data, done := parts.add(e.Payload)
					if !done {
						continue
					}
					debugNote("bodies", data)
					var m map[string]any
					if json.Unmarshal([]byte(data), &m) == nil && m["type"] == "message" {
						r.inbound(m)
					}
				}
			}
		}
		select {
		case <-r.stop:
			return
		case <-time.After(3 * time.Second):
		}
	}
}

func channelSend(id any, args map[string]any) (map[string]any, *bridgeError) {
	ref := str(args, "ref")
	chans.Lock()
	r := chans.runs[ref]
	chans.Unlock()
	if r == nil {
		return nil, &bridgeError{Code: "INVALID_ARGUMENT", Message: "unknown ref"}
	}
	body, _ := json.Marshal(map[string]any{"chat_id": args["chatId"], "thread_id": args["threadId"], "text": args["text"]})
	v, be := bridge(callOrigin(id), "network", "fetch", map[string]any{
		"url": r.serverURL + "/bot" + secretSlot(ref) + "/sendMessage", "method": "POST",
		"headers": map[string]any{"content-type": "application/json"}, "body": string(body), "timeoutMs": 10000,
	}, 15*time.Second)
	if be != nil {
		debugNote("errors", map[string]any{"code": be.Code, "message": be.Message, "stage": "send"})
		return nil, be
	}
	res, _ := v.(map[string]any)
	debugNote("bodies", str(res, "body"))
	var parsed struct {
		Result struct {
			MessageID any `json:"message_id"`
		} `json:"result"`
	}
	_ = json.Unmarshal([]byte(str(res, "body")), &parsed)
	return map[string]any{"messageId": fmt.Sprint(parsed.Result.MessageID)}, nil
}
