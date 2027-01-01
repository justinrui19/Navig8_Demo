#!/bin/sh
# Only the stock camera service is stopped. Restore its exact known invocation.
set -eu
ulimit -c 0
bundle=/mnt/sdcard/navig8/current
runtime=/tmp/navig8
mode=${1:-}
if [ -n "$mode" ] && [ "$mode" != --field ] && [ "$mode" != --test-motors ]; then echo 'Unsupported runner mode'; exit 2; fi
cd "$bundle"
if [ -f SHA256SUMS ]; then sha256sum -c SHA256SUMS >/dev/null; fi
mkdir -p "$runtime/lib"
if [ -s "$runtime/runner.pid" ] && kill -0 "$(cat "$runtime/runner.pid")" 2>/dev/null; then
 echo 'Navig8 runner is already active'; exit 0
fi
echo $$ > "$runtime/runner.pid"
restore=0
child=''
release_inherited_stock_socket() {
 # This firmware's USB DHCP child can inherit the stock RTSP listening FD.
 # Restart only the exact qualified helper if it still holds that socket;
 # otherwise the restored camera cannot bind its existing port.
 inode=$(awk '$2 ~ /:022A$/ && $4 == "0A" {print $10; exit}' /proc/net/tcp)
 [ -n "$inode" ] || return 0
 for helper in $(pidof udhcpc 2>/dev/null || true); do
  [ "$(tr '\000' ' ' </proc/"$helper"/cmdline 2>/dev/null)" = 'udhcpc -i usb0 -T 1 -A 0 -b -q ' ] || continue
  for fd in /proc/"$helper"/fd/*; do
   if [ "$(readlink "$fd" 2>/dev/null)" = "socket:[$inode]" ]; then
    echo "Releasing inherited stock RTSP socket from qualified USB DHCP helper $helper" >>"$runtime/stock-recovery.log"
    kill "$helper" 2>/dev/null || true
    /sbin/udhcpc -i usb0 -T 1 -A 0 -b -q >"$runtime/usb-dhcp.log" 2>&1 </dev/null &
    break
   fi
  done
 done
}
cleanup() {
 trap - EXIT INT TERM
 if [ -n "$child" ]; then
  kill "$child" 2>/dev/null || true; wait "$child" 2>/dev/null || true
  # A motor driver keeps vibrating at its last setting if the application crashes.
  LD_LIBRARY_PATH="$runtime/lib:/oem/usr/lib:/usr/lib:/lib" "$runtime/navig8" --root "$bundle" --stop-motors >>"$runtime/app.log" 2>&1 || true
 fi
 if [ "$restore" = 1 ] && ! pidof rkipc >/dev/null; then
  release_inherited_stock_socket
  LD_LIBRARY_PATH=/oem/usr/lib:/usr/lib:/lib /oem/usr/bin/rkipc -a /oem/usr/share/iqfiles >"$runtime/stock-camera.log" 2>&1 </dev/null &
 fi
 rm -f "$runtime/runner.pid" "$runtime/app.pid"
}
trap cleanup EXIT INT TERM
cp "$bundle/navig8" "$runtime/navig8"
cp "$bundle/lib/librknnmrt.so" "$runtime/lib/librknnmrt.so"
if [ -f "$bundle/lib/librga.so" ]; then cp "$bundle/lib/librga.so" "$runtime/lib/librga.so"; fi
chmod 755 "$runtime/navig8"
if [ "$mode" = --test-motors ]; then
 LD_LIBRARY_PATH="$runtime/lib:/oem/usr/lib:/usr/lib:/lib" "$runtime/navig8" --root "$bundle" --test-motors
 exit
fi
if pidof rkipc >/dev/null; then restore=1; kill $(pidof rkipc); sleep 2; fi
if [ "$mode" = --field ]; then
 LD_LIBRARY_PATH="$runtime/lib:/oem/usr/lib:/usr/lib:/lib" "$runtime/navig8" --root "$bundle" --field >"$runtime/app.log" 2>&1 &
else
 LD_LIBRARY_PATH="$runtime/lib:/oem/usr/lib:/usr/lib:/lib" "$runtime/navig8" --root "$bundle" >"$runtime/app.log" 2>&1 &
fi
child=$!;echo "$child" > "$runtime/app.pid"
wait "$child"
