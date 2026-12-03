//go:build windows

package main

import (
	"fmt"
	"os/exec"
	"syscall"
)

const (
	createBreakawayFromJob = 0x01000000
	processQueryVMRead     = 0x0400 | 0x0010
	cfUnicodeText          = 13
)

var (
	kernel32         = syscall.NewLazyDLL("kernel32.dll")
	user32           = syscall.NewLazyDLL("user32.dll")
	procOpenProcess  = kernel32.NewProc("OpenProcess")
	procCloseHandle  = kernel32.NewProc("CloseHandle")
	procGlobalLock   = kernel32.NewProc("GlobalLock")
	procGlobalUnlock = kernel32.NewProc("GlobalUnlock")
	procOpenClip     = user32.NewProc("OpenClipboard")
	procCloseClip    = user32.NewProc("CloseClipboard")
	procGetClipData  = user32.NewProc("GetClipboardData")
	procLstrlenW     = kernel32.NewProc("lstrlenW")
)

// nativePlatform: the checks C1 asked for on Windows.
//
//	breakaway   : start a child with CREATE_BREAKAWAY_FROM_JOB (must fail)
//	openprocess : OpenProcess(QUERY_INFORMATION|VM_READ) on step.pid (must fail)
//	clipboard   : read CF_UNICODETEXT (must fail; the job limits UI access)
func nativePlatform(step map[string]any) (any, error, bool) {
	switch str(step, "op") {
	case "breakaway":
		cmd := exec.Command("cmd.exe", "/c", "exit", "0")
		cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createBreakawayFromJob}
		if err := cmd.Run(); err != nil {
			return nil, err, true
		}
		return map[string]any{"started": true}, nil, true
	case "openprocess":
		pid := uintptr(num(step, "pid", 0))
		h, _, err := procOpenProcess.Call(processQueryVMRead, 0, pid)
		if h == 0 {
			return nil, err, true
		}
		procCloseHandle.Call(h)
		return map[string]any{"opened": true}, nil, true
	case "clipboard":
		if r, _, err := procOpenClip.Call(0); r == 0 {
			return nil, err, true
		}
		defer procCloseClip.Call()
		h, _, err := procGetClipData.Call(cfUnicodeText)
		if h == 0 {
			return nil, err, true
		}
		p, _, _ := procGlobalLock.Call(h)
		if p == 0 {
			return nil, fmt.Errorf("GlobalLock failed"), true
		}
		defer procGlobalUnlock.Call(h)
		n, _, _ := procLstrlenW.Call(p)
		return map[string]any{"chars": n}, nil, true
	}
	return nil, nil, false
}
