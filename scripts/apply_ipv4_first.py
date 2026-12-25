#!/usr/bin/env python3
"""Apply IPv4-first changes to the current tsudoku source tree.

Each replacement is anchored to an exact source fragment and must occur once.
All checks are completed before any file is written, so an upstream source
change cannot leave a half-patched worktree.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(
            f"{label}: expected exactly one source match, found {count}; "
            "check the upstream source before changing this script"
        )
    return text.replace(old, new, 1)


def read(path: str) -> str:
    full = ROOT / path
    if not full.is_file():
        raise RuntimeError(f"required source file not found: {path}")
    return full.read_text(encoding="utf-8")


def main() -> int:
    try:
        # Load and transform in memory first. Nothing is written until every
        # source fragment has been matched exactly once.
        server = read("proxy/server.go")
        server = replace_once(
            server,
            '\t"context"\n',
            '\t"context"\n\t"errors"\n',
            "proxy/server.go: add errors import",
        )
        server = replace_once(
            server,
            '\t\tc, err = s.dialer.Dial("tcp", t.String())\n',
            '\t\tc, err = dialTCPPreferIPv4(context.Background(), &s.dialer, t.String())\n',
            "proxy/server.go: direct TCP dial",
        )
        server = replace_once(
            server,
            '\treturn ips[0].Unmap(), nil\n',
            '''\tif len(ips) == 0 {
\t\treturn netip.Addr{}, errors.New("proxy: no IP address for host")
\t}
\t// Prefer IPv4 whenever DNS returns one; retain IPv6-only support.
\tfor _, ip := range ips {
\t\tip = ip.Unmap()
\t\tif ip.Is4() {
\t\t\treturn ip, nil
\t\t}
\t}
\treturn ips[0].Unmap(), nil
''',
            "proxy/server.go: UDP destination DNS selection",
        )

        fallback = read("proxy/fallback.go")
        fallback = replace_once(
            fallback,
            '\t"bytes"\n',
            '\t"bytes"\n\t"context"\n',
            "proxy/fallback.go: add context import",
        )
        fallback = replace_once(
            fallback,
            '''\treturn &httputil.ReverseProxy{
\t\tRewrite:  func(r *httputil.ProxyRequest) { r.SetURL(f.url) },
\t\tErrorLog: quiet,
\t}
''',
            '''\ttransport := http.DefaultTransport.(*http.Transport).Clone()
\tdialer := &net.Dialer{Timeout: 30 * time.Second, KeepAlive: 30 * time.Second}
\ttransport.DialContext = func(ctx context.Context, _, address string) (net.Conn, error) {
\t\treturn dialTCPPreferIPv4(ctx, dialer, address)
\t}
\treturn &httputil.ReverseProxy{
\t\tRewrite:   func(r *httputil.ProxyRequest) { r.SetURL(f.url) },
\t\tTransport: transport,
\t\tErrorLog:  quiet,
\t}
''',
            "proxy/fallback.go: HTTP reverse-proxy dial",
        )
        fallback = replace_once(
            fallback,
            '\tt, err := d.Dial("tcp", f.addr)\n',
            '\tt, err := dialTCPPreferIPv4(context.Background(), d, f.addr)\n',
            "proxy/fallback.go: raw fallback TCP dial",
        )

        socks = read("proxy/socks.go")
        socks = replace_once(
            socks,
            '\t"errors"\n',
            '\t"context"\n\t"errors"\n',
            "proxy/socks.go: add context import",
        )
        socks = replace_once(
            socks,
            '\tc, err := net.DialTimeout("tcp", o.addr, dialTimeout)\n',
            '\tc, err := dialTCPPreferIPv4(context.Background(), &net.Dialer{Timeout: dialTimeout}, o.addr)\n',
            "proxy/socks.go: SOCKS5 server TCP dial",
        )

        dial_helper = '''package proxy

import (
	"context"
	"fmt"
	"net"
)

// dialTCPPreferIPv4 tries IPv4 first, then IPv6 if IPv4 cannot connect.
// The same Dialer is reused, preserving its timeout and keep-alive settings.
func dialTCPPreferIPv4(ctx context.Context, d *net.Dialer, address string) (net.Conn, error) {
	conn, err4 := d.DialContext(ctx, "tcp4", address)
	if err4 == nil {
		return conn, nil
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	conn, err6 := d.DialContext(ctx, "tcp6", address)
	if err6 == nil {
		return conn, nil
	}
	return nil, fmt.Errorf("dial %q failed (IPv4: %v; IPv6: %w)", address, err4, err6)
}
'''

        helper_path = ROOT / "proxy/dial_ipv4.go"
        if helper_path.exists():
            raise RuntimeError("proxy/dial_ipv4.go already exists; refusing to overwrite")

        # Commit the staged changes only after every match succeeds.
        (ROOT / "proxy/server.go").write_text(server, encoding="utf-8")
        (ROOT / "proxy/fallback.go").write_text(fallback, encoding="utf-8")
        (ROOT / "proxy/socks.go").write_text(socks, encoding="utf-8")
        helper_path.write_text(dial_helper, encoding="utf-8")

        print("PATCHED proxy/server.go: direct TCP + IPv4-first UDP DNS selection")
        print("PATCHED proxy/fallback.go: raw fallback + HTTP reverse proxy")
        print("PATCHED proxy/socks.go: SOCKS5 server connection")
        print("CREATED proxy/dial_ipv4.go: shared IPv4-first TCP dialer")
        return 0
    except Exception as exc:  # fail closed; CI must not build an unpatched binary
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
