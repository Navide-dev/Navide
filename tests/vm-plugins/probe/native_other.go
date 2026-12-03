//go:build !windows

package main

import "fmt"

// nativePlatform: the Windows-only checks (job breakaway, OpenProcess,
// clipboard) report "unsupported" elsewhere; the driver records SKIP.
func nativePlatform(step map[string]any) (any, error, bool) {
	switch str(step, "op") {
	case "breakaway", "openprocess", "clipboard":
		return nil, fmt.Errorf("unsupported on this platform"), true
	}
	return nil, nil, false
}
