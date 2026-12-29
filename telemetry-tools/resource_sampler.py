import argparse
import ctypes
import ctypes.wintypes as wt
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path.home() / ".claude" / "telemetry"
PIDS = ROOT / "pids"
RETAIN_DAYS = 90
PID_RETAIN_DAYS = 30
DATED = re.compile(r"-(\d{4}-\d{2}-\d{2})\.jsonl$")
OUT = ROOT / "resources"
LOG = ROOT / "otel" / "receiver.log"
CATEGORIES = Path(__file__).with_name("process_categories.json")
SAMPLE_S = 2
SAMPLES_PER_LINE = 30
INTERVAL_S = SAMPLE_S * SAMPLES_PER_LINE
GONE_UNREFERENCED_S = 3600
FILETIME_EPOCH = 116444736000000000
REGISTRY_SLACK = 10_000_000
CREATE_NO_WINDOW = 0x08000000
RESUME = re.compile(r"--resume[= ]\"?([0-9a-fA-F-]{36})")
INDEX_FIELDS = re.compile(r'"(sessionId|cliSessionId|cwd)":("(?:[^"\\]|\\.)*")')
COUNTERS = {
    "disk_idle": r"\PhysicalDisk(_Total)\% Idle Time",
    "disk_queue": r"\PhysicalDisk(_Total)\Avg. Disk Queue Length",
    "pages": r"\Memory\Pages/sec",
    "pagefile": r"\Paging File(_Total)\% Usage",
}

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
pdh = ctypes.WinDLL("pdh")
HANDLE = wt.HANDLE
U64 = ctypes.c_ulonglong
U64P = ctypes.POINTER(U64)


SELF_PID = os.getpid()


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT), ("Buffer", ctypes.c_void_p)]


class SYSTEM_PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("NextEntryOffset", wt.ULONG),
        ("NumberOfThreads", wt.ULONG),
        ("WorkingSetPrivateSize", ctypes.c_longlong),
        ("HardFaultCount", wt.ULONG),
        ("NumberOfThreadsHighWatermark", wt.ULONG),
        ("CycleTime", U64),
        ("CreateTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("ImageName", UNICODE_STRING),
        ("BasePriority", ctypes.c_long),
        ("UniqueProcessId", ctypes.c_void_p),
        ("InheritedFromUniqueProcessId", ctypes.c_void_p),
        ("HandleCount", wt.ULONG),
        ("SessionId", wt.ULONG),
        ("UniqueProcessKey", ctypes.c_void_p),
        ("PeakVirtualSize", ctypes.c_size_t),
        ("VirtualSize", ctypes.c_size_t),
        ("PageFaultCount", wt.ULONG),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivatePageCount", ctypes.c_size_t),
        ("ReadOperationCount", ctypes.c_longlong),
        ("WriteOperationCount", ctypes.c_longlong),
        ("OtherOperationCount", ctypes.c_longlong),
        ("ReadTransferCount", ctypes.c_longlong),
        ("WriteTransferCount", ctypes.c_longlong),
        ("OtherTransferCount", ctypes.c_longlong),
    ]


assert SYSTEM_PROCESS_INFORMATION.UniqueProcessId.offset == 0x50
assert SYSTEM_PROCESS_INFORMATION.PagefileUsage.offset == 0xB8
assert ctypes.sizeof(SYSTEM_PROCESS_INFORMATION) == 0x100


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD),
        ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", U64),
        ("ullAvailPhys", U64),
        ("ullTotalPageFile", U64),
        ("ullAvailPageFile", U64),
        ("ullTotalVirtual", U64),
        ("ullAvailVirtual", U64),
        ("ullAvailExtendedVirtual", U64),
    ]


class PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]


def _bind(lib, name, restype, *argtypes):
    f = getattr(lib, name)
    f.restype = restype
    f.argtypes = argtypes
    return f


OpenProcess = _bind(k32, "OpenProcess", HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
CloseHandle = _bind(k32, "CloseHandle", wt.BOOL, HANDLE)
GetThreadTimes = _bind(k32, "GetThreadTimes", wt.BOOL, HANDLE, U64P, U64P, U64P, U64P)
GetCurrentThread = _bind(k32, "GetCurrentThread", HANDLE)
GetSystemTimes = _bind(k32, "GetSystemTimes", wt.BOOL, U64P, U64P, U64P)
GlobalMemoryStatusEx = _bind(k32, "GlobalMemoryStatusEx", wt.BOOL, ctypes.POINTER(MEMORYSTATUSEX))
QueryFullProcessImageNameW = _bind(
    k32, "QueryFullProcessImageNameW", wt.BOOL, HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
)
ReadProcessMemory = _bind(
    k32, "ReadProcessMemory", wt.BOOL, HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
)
NtQueryInformationProcess = _bind(
    ntdll, "NtQueryInformationProcess", ctypes.c_long, HANDLE, ctypes.c_int, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)
)
NtQuerySystemInformation = _bind(
    ntdll, "NtQuerySystemInformation", ctypes.c_long, ctypes.c_int, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)
)
PdhOpenQueryW = _bind(pdh, "PdhOpenQueryW", wt.DWORD, wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(HANDLE))
PdhAddEnglishCounterW = _bind(pdh, "PdhAddEnglishCounterW", wt.DWORD, HANDLE, wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(HANDLE))
PdhCollectQueryData = _bind(pdh, "PdhCollectQueryData", wt.DWORD, HANDLE)
PdhGetFormattedCounterValue = _bind(
    pdh, "PdhGetFormattedCounterValue", wt.DWORD, HANDLE, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(PDH_FMT_COUNTERVALUE)
)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_ENV_ACCESS = 0x0400 | 0x0010
SYSTEM_PROCESS_INFORMATION_CLASS = 5
PROCESS_COMMAND_LINE_INFORMATION = 60
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
PDH_FMT_DOUBLE = 0x200
ENV_MAX = 256 * 1024
CLAUDE_PID_VAR = re.compile(r"(?:^|\x00)CLAUDE_PID=(\d+)\x00")


def _read(h, address, size):
    buf = ctypes.create_string_buffer(size)
    done = ctypes.c_size_t()
    if not ReadProcessMemory(h, ctypes.c_void_p(address), buf, size, ctypes.byref(done)):
        return None
    return buf.raw[: done.value]


def env_claude_pid(pid):
    h = OpenProcess(PROCESS_ENV_ACCESS, False, pid)
    if not h:
        return None
    try:
        pbi = (ctypes.c_void_p * 6)()
        if NtQueryInformationProcess(h, 0, pbi, ctypes.sizeof(pbi), None) != 0 or not pbi[1]:
            return None
        raw = _read(h, pbi[1] + 0x20, 8)
        if not raw:
            return None
        params = int.from_bytes(raw, "little")
        raw = _read(h, params + 0x80, 8)
        size_raw = _read(h, params + 0x3F0, 8)
        if not raw or not size_raw:
            return None
        env_at = int.from_bytes(raw, "little")
        size = min(int.from_bytes(size_raw, "little"), ENV_MAX)
        if not env_at or size <= 0:
            return None
        env = _read(h, env_at, size)
        if not env:
            return None
        m = CLAUDE_PID_VAR.search(env.decode("utf-16-le", errors="replace"))
        return int(m.group(1)) if m else None
    finally:
        CloseHandle(h)


def command_line(pid):
    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        needed = wt.ULONG(0)
        buf = ctypes.create_string_buffer(8192)
        status = NtQueryInformationProcess(h, PROCESS_COMMAND_LINE_INFORMATION, buf, len(buf), ctypes.byref(needed))
        if status != 0 and needed.value > len(buf):
            buf = ctypes.create_string_buffer(needed.value)
            status = NtQueryInformationProcess(h, PROCESS_COMMAND_LINE_INFORMATION, buf, len(buf), ctypes.byref(needed))
        if status != 0:
            return None
        us = UNICODE_STRING.from_buffer(buf)
        return ctypes.wstring_at(us.Buffer, us.Length // 2) if us.Buffer and us.Length else ""
    finally:
        CloseHandle(h)


ORPHAN = object()
_last_logged = {}


def log(message, exc=False):
    key = message
    now = time.monotonic()
    if now - _last_logged.get(key, -1e9) < 3600:
        return
    _last_logged[key] = now
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        text = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} resource_sampler: {message}\n"
        if exc:
            text += traceback.format_exc()
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def filetime_now():
    return int(time.time() * 10_000_000) + FILETIME_EPOCH


def iso_to_filetime(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return int(dt.timestamp() * 10_000_000) + FILETIME_EPOCH


def filetime_to_iso(value):
    return datetime.fromtimestamp((value - FILETIME_EPOCH) / 1e7, timezone.utc).isoformat(timespec="seconds")


def thread_cpu_s():
    c, e, k, u = U64(), U64(), U64(), U64()
    GetThreadTimes(GetCurrentThread(), ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
    return (k.value + u.value) / 1e7


def is_desktop_image(path):
    p = path.lower()
    return "\\windowsapps\\claude_" in p or "\\anthropicclaude\\" in p


def sessions_dir_of(image):
    parts = Path(image).parents
    for parent in parts:
        if parent.name.lower() == "claude-code":
            return parent.parent / "claude-code-sessions"
    return None


def new_bucket():
    return {"cpu": 0.0, "rss": 0, "priv": 0, "procs": 0, "rd": 0, "wr": 0, "top": Counter(), "cats": Counter()}


class Proc:
    __slots__ = ("pid", "ppid", "exe", "ctime", "cpu", "ws", "priv", "rd", "wr")


class Counters:
    def __init__(self):
        self.query = None
        self.handles = {}
        q = HANDLE()
        if PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
            log("performance counters unavailable")
            return
        self.query = q
        for name, path in COUNTERS.items():
            c = HANDLE()
            if PdhAddEnglishCounterW(q, path, 0, ctypes.byref(c)) == 0:
                self.handles[name] = c
            else:
                log(f"performance counter {path} unavailable")
        self.value = PDH_FMT_COUNTERVALUE()

    def read(self):
        if self.query is None or PdhCollectQueryData(self.query) != 0:
            return {}
        values = {}
        for name, c in self.handles.items():
            if PdhGetFormattedCounterValue(c, PDH_FMT_DOUBLE, None, ctypes.byref(self.value)) == 0:
                values[name] = self.value.doubleValue
        return values


class Sampler:
    def __init__(self):
        self.cores = os.cpu_count() or 1
        self.spi = ctypes.create_string_buffer(2 * 1024 * 1024)
        self.buf = ctypes.create_unicode_buffer(1024)
        self.images = {}
        self.prev = {}
        self.prev_ft = None
        self.prev_sys = None
        self.sticky = {}
        self.env_cache = {}
        self.cat_cache = {}
        self.rules = []
        self.default_cat = "other"
        self.rules_mtime = 0
        self.procs = {}
        self.parents = {}
        self.clis = {}
        self.live_clis = {}
        self.gone = {}
        self.cmdlines = {}
        self.pending = set()
        self.lookup_thread = None
        self.index = {}
        self.index_mtimes = {}
        self.index_scanned = 0.0
        self.sessions_dir = None
        self.lock = threading.Lock()
        self.overhead = []
        self.counters = Counters()
        self.load_rules()
        self.reset()

    def reset(self):
        self.n = 0
        self.cpu_pcts = []
        self.machine_cpu = 0.0
        self.accounted = 0.0
        self.self_cpu = 0.0
        self.mem_used_max = 0
        self.commit_max = 0
        self.commit_limit = 0
        self.mem_total = 0
        self.counter_values = {name: [] for name in COUNTERS}
        self.sess = {}
        self.left = {}
        self.left_images = {}
        self.app = {"cpu": 0.0, "rss": 0}
        self.un = {"cpu": 0.0, "rss": 0, "top": Counter()}
        self.cat_cpu = Counter()
        self.cat_priv = Counter()
        self.cat_procs = Counter()
        self.spawns = Counter()

    def load_rules(self):
        try:
            mtime = CATEGORIES.stat().st_mtime
        except OSError:
            mtime = None
        if mtime == self.rules_mtime:
            return
        self.rules_mtime = mtime
        rules = []
        default = "other"
        if mtime is not None:
            try:
                data = json.loads(CATEGORIES.read_text(encoding="utf-8"))
                default = data.get("default") or default
                for r in data.get("rules") or []:
                    pattern = re.compile(r["cmdline"], re.I) if r.get("cmdline") else None
                    rules.append((r["category"], [i.lower() for i in r.get("images") or []], pattern))
            except (OSError, ValueError, KeyError, TypeError, re.error):
                log("process categories unreadable; keeping the previous rules", exc=True)
                return
        self.rules, self.default_cat = rules, default
        self.cat_cache.clear()

    def category(self, p, key):
        cat = self.cat_cache.get(key)
        if cat is not None:
            return cat
        exe = p.exe.lower()
        cmd = None
        cat = self.default_cat
        for name, images, pattern in self.rules:
            if images and not any(fnmatch.fnmatchcase(exe, i) for i in images):
                continue
            if pattern is not None:
                if cmd is None:
                    try:
                        cmd = command_line(p.pid) or ""
                    except Exception:
                        cmd = ""
                if not pattern.search(cmd):
                    continue
            cat = name
            break
        self.cat_cache[key] = cat
        return cat

    def query_system(self):
        needed = wt.ULONG()
        for _ in range(4):
            status = NtQuerySystemInformation(SYSTEM_PROCESS_INFORMATION_CLASS, self.spi, len(self.spi), ctypes.byref(needed))
            if status == 0:
                return
            if status & 0xFFFFFFFF != STATUS_INFO_LENGTH_MISMATCH:
                raise OSError(status & 0xFFFFFFFF, "NtQuerySystemInformation")
            self.spi = ctypes.create_string_buffer(max(needed.value, len(self.spi)) + 512 * 1024)
        raise OSError(STATUS_INFO_LENGTH_MISMATCH, "NtQuerySystemInformation kept growing")

    def read_processes(self):
        self.query_system()
        procs = {}
        parents = {}
        spi = self.spi
        off = 0
        while True:
            e = SYSTEM_PROCESS_INFORMATION.from_buffer(spi, off)
            pid = e.UniqueProcessId or 0
            ppid = e.InheritedFromUniqueProcessId or 0
            parents[pid] = ppid
            if pid:
                name = e.ImageName
                p = Proc()
                p.pid, p.ppid, p.ctime = pid, ppid, e.CreateTime
                p.exe = ctypes.wstring_at(name.Buffer, name.Length // 2) if name.Buffer and name.Length else ""
                p.cpu = e.UserTime + e.KernelTime
                p.ws, p.priv = e.WorkingSetSize, e.PagefileUsage
                p.rd, p.wr = e.ReadTransferCount, e.WriteTransferCount
                procs[pid] = p
                key = (pid, p.ctime)
                if p.exe.lower() == "claude.exe" and key not in self.images:
                    self.images[key] = self.image_path(pid)
            if not e.NextEntryOffset:
                break
            off += e.NextEntryOffset
        live = {(pid, p.ctime) for pid, p in procs.items()}
        self.images = {k: v for k, v in self.images.items() if k in live}
        return procs, parents

    def image_path(self, pid):
        h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            size = wt.DWORD(len(self.buf))
            return self.buf.value if QueryFullProcessImageNameW(h, 0, self.buf, ctypes.byref(size)) else None
        finally:
            CloseHandle(h)

    def load_registry(self, procs):
        valid = {}
        stale = []
        try:
            files = list(PIDS.glob("*.json"))
        except OSError:
            return valid, stale
        for f in files:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                pid = int(data["pid"])
            except (OSError, ValueError, KeyError, TypeError):
                try:
                    if time.time() - f.stat().st_mtime > 60:
                        stale.append(f)
                except OSError:
                    pass
                continue
            p = procs.get(pid)
            seen = iso_to_filetime(data.get("seen_at"))
            if p is None or seen is None or p.ctime > seen + REGISTRY_SLACK:
                stale.append(f)
                continue
            valid[pid] = data
        return valid, stale

    def classify_clis(self, procs, registry):
        desktop = set()
        candidates = []
        for pid, p in procs.items():
            image = self.images.get((pid, p.ctime))
            if image is None:
                continue
            if is_desktop_image(image):
                desktop.add(pid)
            else:
                candidates.append(p)
                if self.sessions_dir is None:
                    self.sessions_dir = sessions_dir_of(image)
        clis = {}
        for pid, data in registry.items():
            p = procs[pid]
            clis[pid] = {
                "key": (pid, p.ctime),
                "path": "registry",
                "cli_session": data.get("cli_session") or None,
                "host_session": data.get("host_session") or None,
                "cwd": data.get("cwd") or None,
            }
        for p in candidates:
            if p.pid in clis or p.ppid not in desktop:
                continue
            parent = procs[p.ppid]
            if parent.ctime > p.ctime:
                continue
            key = (p.pid, p.ctime)
            info = {"key": key, "path": "unmapped", "cli_session": None, "host_session": None, "cwd": None}
            with self.lock:
                cmd = self.cmdlines.get(key)
                if cmd is None:
                    self.pending.add(key)
            if cmd is not None:
                m = RESUME.search(cmd)
                if m:
                    uuid = m.group(1).lower()
                    info["path"] = "resume"
                    info["cli_session"] = uuid
                    host, cwd = self.index.get(uuid, (None, None))
                    info["host_session"], info["cwd"] = host, cwd
            clis[p.pid] = info
        return desktop, clis

    def track_clis(self, clis, now_ft):
        live = {info["key"]: info for info in clis.values()}
        for key, info in self.live_clis.items():
            if key not in live and key not in self.gone:
                self.gone[key] = (info, now_ft)
        self.live_clis = live
        referenced = {owner[1] for owner in self.sticky.values() if isinstance(owner, tuple)}
        cutoff = now_ft - GONE_UNREFERENCED_S * 10_000_000
        self.gone = {k: v for k, v in self.gone.items() if k in referenced or v[1] > cutoff}

    def owner_of(self, pid, procs, parents, desktop, clis, memo):
        chain = []
        result = "un"
        cur = pid
        seen = set()
        while True:
            if cur in memo:
                result = memo[cur]
                if result is ORPHAN:
                    return self.resolve_orphan_chain(chain, procs, clis, memo)
                break
            if cur in seen:
                break
            seen.add(cur)
            if cur == SELF_PID:
                result = "self"
                break
            p = procs.get(cur)
            if p is not None:
                key = (cur, p.ctime)
                if cur in clis and clis[cur]["key"] == key:
                    result = ("s", key)
                    chain.append(cur)
                    break
                if cur in desktop:
                    result = "app"
                    chain.append(cur)
                    break
                stuck = self.sticky.get(key)
                if stuck is not None:
                    result = stuck
                    chain.append(cur)
                    break
            chain.append(cur)
            parent = parents.get(cur)
            if parent is None or parent == cur or parent == 0:
                break
            pp = procs.get(parent)
            if (p is not None and pp is not None and pp.ctime > p.ctime) or (pp is None and parent not in parents):
                return self.resolve_orphan_chain(chain, procs, clis, memo)
            cur = parent
        for c in chain:
            memo[c] = result
        return result

    def resolve_orphan_chain(self, chain, procs, clis, memo):
        result = ORPHAN
        for c in reversed(chain):
            p = procs.get(c)
            if result is ORPHAN and p is not None:
                found = self.owner_from_env(p, clis)
                if found != "un":
                    result = found
            memo[c] = result
        return "un" if result is ORPHAN else result

    def owner_from_env(self, p, clis):
        key = (p.pid, p.ctime)
        if key in self.env_cache:
            cli_pid = self.env_cache[key]
        else:
            try:
                cli_pid = env_claude_pid(p.pid)
            except Exception:
                cli_pid = None
            self.env_cache[key] = cli_pid
        if cli_pid is None:
            return "un"
        info = clis.get(cli_pid)
        if info is not None and info["key"][1] <= p.ctime:
            return ("s", info["key"])
        ended = [k for k in self.gone if k[0] == cli_pid and k[1] <= p.ctime]
        return ("s", max(ended)) if ended else "un"

    def start_lookup(self):
        with self.lock:
            if self.lookup_thread and self.lookup_thread.is_alive():
                return
            unindexed = any(
                info["path"] == "resume" and info["cli_session"] not in self.index for info in self.clis.values()
            )
            if not self.pending and not (unindexed and time.monotonic() - self.index_scanned > 120):
                return
            keys = sorted(self.pending)
            self.pending.clear()
        t = threading.Thread(target=self.lookup, args=(keys,), name="resource-sampler-lookup", daemon=True)
        self.lookup_thread = t
        t.start()

    def lookup(self, keys):
        try:
            found = self.query_cmdlines([pid for pid, _ in keys]) if keys else {}
        except Exception:
            log("command line lookup failed", exc=True)
            found = {}
        uuids = set()
        with self.lock:
            for key in keys:
                cmd = found.get(key[0], "")
                self.cmdlines[key] = cmd
                m = RESUME.search(cmd)
                if m:
                    uuids.add(m.group(1).lower())
        if uuids - set(self.index) or any(
            info["path"] == "resume" and info["cli_session"] not in self.index for info in self.clis.values()
        ):
            try:
                self.scan_index()
            except Exception:
                log("session index scan failed", exc=True)

    def query_cmdlines(self, pids):
        if not pids:
            return {}
        flt = " OR ".join(f"ProcessId={pid}" for pid in pids)
        script = (
            f"Get-CimInstance Win32_Process -Filter '{flt}' | "
            "ForEach-Object { [string]$_.ProcessId + [char]9 + [string]$_.CommandLine }"
        )
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=CREATE_NO_WINDOW,
        ).stdout
        result = {}
        for line in out.splitlines():
            pid, _, cmd = line.partition("\t")
            if pid.strip().isdigit():
                result[int(pid)] = cmd
        return result

    def scan_index(self):
        self.index_scanned = time.monotonic()
        base = self.sessions_dir
        if base is None or not base.is_dir():
            return
        for f in base.glob("*/*/local_*.json"):
            try:
                mtime = f.stat().st_mtime
            except OSError:
                continue
            if self.index_mtimes.get(f) == mtime:
                continue
            self.index_mtimes[f] = mtime
            try:
                with open(f, "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(16384)
            except OSError:
                continue
            fields = {}
            for name, literal in INDEX_FIELDS.findall(head):
                if name not in fields:
                    try:
                        fields[name] = json.loads(literal)
                    except ValueError:
                        pass
            cli = fields.get("cliSessionId")
            if cli:
                self.index[cli.lower()] = (fields.get("sessionId"), fields.get("cwd"))

    def system_times(self):
        i, k, u = U64(), U64(), U64()
        GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
        return i.value, k.value, u.value

    def memory(self):
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys, m.ullTotalPhys - m.ullAvailPhys, m.ullTotalPageFile - m.ullAvailPageFile, m.ullTotalPageFile

    def sample(self):
        cpu0, wall0 = thread_cpu_s(), time.perf_counter()
        now_ft = filetime_now()
        sys_t = self.system_times()
        procs, parents = self.read_processes()
        counters = self.counters.read()
        registry, stale = self.load_registry(procs)
        desktop, clis = self.classify_clis(procs, registry)
        self.track_clis(clis, now_ft)
        baseline = self.prev_ft is None
        if not baseline and self.prev_sys:
            di = sys_t[0] - self.prev_sys[0]
            dt = (sys_t[1] - self.prev_sys[1]) + (sys_t[2] - self.prev_sys[2])
            if dt > 0:
                self.cpu_pcts.append(max(0.0, min(100.0, 100.0 * (dt - di) / dt)))
                self.machine_cpu += max(0, dt - di) / 1e7
            for name, value in counters.items():
                self.counter_values[name].append(value)
        total, used, commit, limit = self.memory()
        self.mem_total = total
        self.mem_used_max = max(self.mem_used_max, used)
        self.commit_max = max(self.commit_max, commit)
        self.commit_limit = max(self.commit_limit, limit)
        memo = {}
        prev = self.prev
        live = self.live_clis
        cur = {}
        sticky = {}
        rss = Counter()
        priv = Counter()
        count = Counter()
        cat_priv = Counter()
        cat_count = Counter()
        left_images = {}
        for pid, p in procs.items():
            key = (pid, p.ctime)
            owner = self.owner_of(pid, procs, parents, desktop, clis, memo)
            if isinstance(owner, tuple):
                sticky[key] = owner
            cur[key] = (p.cpu, p.rd, p.wr)
            if baseline:
                continue
            before = prev.get(key)
            if before is None:
                fresh = p.ctime >= self.prev_ft
                before = (0, 0, 0) if fresh else (p.cpu, p.rd, p.wr)
                if fresh:
                    self.spawns[p.exe] += 1
            dcpu = max(0, p.cpu - before[0]) / 1e7
            drd = max(0, p.rd - before[1])
            dwr = max(0, p.wr - before[2])
            if owner == "self":
                self.self_cpu += dcpu
                continue
            self.accounted += dcpu
            cat = self.category(p, key)
            self.cat_cpu[cat] += dcpu
            cat_priv[cat] += p.priv
            cat_count[cat] += 1
            rss[owner] += p.ws
            priv[owner] += p.priv
            count[owner] += 1
            if owner == "app":
                self.app["cpu"] += dcpu
            elif owner == "un":
                self.un["cpu"] += dcpu
                if dcpu:
                    self.un["top"][p.exe] += dcpu
            else:
                cli_key = owner[1]
                ended = cli_key not in live
                pool = self.left if ended else self.sess
                s = pool.get(cli_key)
                if s is None:
                    s = pool[cli_key] = new_bucket()
                s["cpu"] += dcpu
                s["rd"] += drd
                s["wr"] += dwr
                if dcpu:
                    s["top"][p.exe] += dcpu
                    s["cats"][cat] += dcpu
                if ended:
                    left_images.setdefault(cli_key, Counter())[p.exe] += 1
        if not baseline:
            for owner, value in rss.items():
                if owner == "app":
                    self.app["rss"] = max(self.app["rss"], value)
                elif owner == "un":
                    self.un["rss"] = max(self.un["rss"], value)
                else:
                    s = (self.sess if owner[1] in live else self.left)[owner[1]]
                    s["rss"] = max(s["rss"], value)
                    s["priv"] = max(s["priv"], priv[owner])
                    s["procs"] = max(s["procs"], count[owner])
            for cat, value in cat_priv.items():
                self.cat_priv[cat] = max(self.cat_priv[cat], value)
                self.cat_procs[cat] = max(self.cat_procs[cat], cat_count[cat])
            self.left_images.update(left_images)
            self.n += 1
        self.sticky = sticky
        self.env_cache = {k: v for k, v in self.env_cache.items() if k in cur}
        self.cat_cache = {k: v for k, v in self.cat_cache.items() if k in cur}
        self.prev = cur
        self.prev_ft = now_ft
        self.prev_sys = sys_t
        self.procs = procs
        self.clis = clis
        self.stale = stale
        self.start_lookup()
        self.overhead.append((thread_cpu_s() - cpu0, time.perf_counter() - wall0, len(procs)))
        del self.overhead[:-240]

    def bucket_line(self, s, mb):
        return {
            "cpu_s": round(s["cpu"], 3),
            "rss_mb_max": round(s["rss"] / mb, 1),
            "private_mb_max": round(s["priv"] / mb, 1),
            "procs_max": s["procs"],
            "io_read_mb": round(s["rd"] / mb, 2),
            "io_write_mb": round(s["wr"] / mb, 2),
            "top": [[exe, round(v, 3)] for exe, v in s["top"].most_common(5)],
            "categories": {c: round(v, 3) for c, v in s["cats"].most_common() if v >= 0.001},
        }

    def build_line(self):
        mb = 1024 * 1024
        gb = 1024 ** 3
        try:
            disk = shutil.disk_usage("C:\\")
            disk_total, disk_free = disk.total / gb, disk.free / gb
        except OSError:
            disk_total = disk_free = 0.0
        sessions = []
        for info in self.clis.values():
            s = self.sess.get(info["key"]) or new_bucket()
            sessions.append({
                "host_session": info["host_session"],
                "cli_session": info["cli_session"],
                "cli_pid": info["key"][0],
                "cwd": info["cwd"],
                **self.bucket_line(s, mb),
            })
        sessions.sort(key=lambda r: (-r["cpu_s"], r["cli_pid"]))
        leftovers = []
        for key, s in self.left.items():
            info, ended_ft = self.gone.get(key, ({}, None))
            leftovers.append({
                "host_session": info.get("host_session"),
                "cli_session": info.get("cli_session"),
                "cli_pid": key[0],
                "cwd": info.get("cwd"),
                "ended": filetime_to_iso(ended_ft) if ended_ft else None,
                **self.bucket_line(s, mb),
                "images": sorted(self.left_images.get(key, Counter()).items(), key=lambda kv: (-kv[1], kv[0])),
            })
        leftovers.sort(key=lambda r: (-r["private_mb_max"], r["cli_pid"]))
        pcts = self.cpu_pcts or [0.0]

        def stat(name, fn, digits=1):
            values = self.counter_values.get(name) or []
            return round(fn(values), digits) if values else None

        def avg(values):
            return sum(values) / len(values)

        return {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "interval_s": INTERVAL_S,
            "sample_s": SAMPLE_S,
            "samples": self.n,
            "machine": {
                "cores": self.cores,
                "cpu_pct_avg": round(sum(pcts) / len(pcts), 1),
                "cpu_pct_max": round(max(pcts), 1),
                "cpu_s": round(self.machine_cpu, 2),
                "accounted_cpu_s": round(self.accounted, 2),
                "sampler_cpu_s": round(self.self_cpu, 3),
                "mem_total_gb": round(self.mem_total / gb, 2),
                "mem_used_gb_max": round(self.mem_used_max / gb, 2),
                "commit_gb_max": round(self.commit_max / gb, 2),
                "commit_limit_gb": round(self.commit_limit / gb, 2),
                "pages_per_s_avg": stat("pages", avg, 0),
                "pages_per_s_max": stat("pages", max, 0),
                "pagefile_pct_max": stat("pagefile", max),
                "disk_idle_pct_avg": stat("disk_idle", avg),
                "disk_idle_pct_min": stat("disk_idle", min),
                "disk_queue_avg": stat("disk_queue", avg, 2),
                "disk_queue_max": stat("disk_queue", max, 2),
                "disk_total_gb": round(disk_total, 1),
                "disk_free_gb": round(disk_free, 1),
                "procs": len(self.procs),
                "spawns": sum(self.spawns.values()),
            },
            "categories": {
                c: {
                    "cpu_s": round(self.cat_cpu[c], 3),
                    "private_mb_max": round(self.cat_priv[c] / mb, 1),
                    "procs_max": self.cat_procs[c],
                }
                for c in sorted(set(self.cat_cpu) | set(self.cat_priv), key=lambda c: -self.cat_cpu[c])
            },
            "spawns": [[exe, n] for exe, n in self.spawns.most_common(10)],
            "sessions": sessions,
            "leftovers": leftovers,
            "app": {"cpu_s": round(self.app["cpu"], 3), "rss_mb_max": round(self.app["rss"] / mb, 1)},
            "unattributed": {
                "cpu_s": round(self.un["cpu"], 3),
                "rss_mb_max": round(self.un["rss"] / mb, 1),
                "top": [[exe, round(v, 3)] for exe, v in self.un["top"].most_common(8)],
            },
        }

    def flush(self):
        line = json.dumps(self.build_line(), separators=(",", ":"))
        self.reset()
        self.load_rules()
        OUT.mkdir(parents=True, exist_ok=True)
        with open(OUT / f"samples-{datetime.now(timezone.utc):%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
            f.write(line + "\n")
        for f in getattr(self, "stale", []):
            try:
                f.unlink()
            except OSError:
                pass
        return line


def prune(today):
    cutoff = (today - timedelta(days=RETAIN_DAYS)).isoformat()
    removed = 0
    for folder in (OUT, ROOT / "otel"):
        for f in folder.glob("*.jsonl"):
            m = DATED.search(f.name)
            if m and m.group(1) < cutoff:
                f.unlink(missing_ok=True)
                removed += 1
    stale = time.time() - PID_RETAIN_DAYS * 86400
    for f in PIDS.glob("*.json"):
        if f.stat().st_mtime < stale:
            f.unlink(missing_ok=True)
            removed += 1
    if removed:
        log(f"pruned {removed} files older than retention")


def run(stop_event, on_line=None, lines=None):
    sampler = Sampler()
    written = 0
    pruned_on = None
    try:
        sampler.sample()
    except Exception:
        log("baseline sample failed", exc=True)
    next_at = time.monotonic() + SAMPLE_S
    while not stop_event.wait(max(0.0, next_at - time.monotonic())):
        now = time.monotonic()
        next_at = next_at + SAMPLE_S if now - next_at < SAMPLE_S else now + SAMPLE_S
        try:
            sampler.sample()
        except Exception:
            log("sample failed", exc=True)
            continue
        if sampler.n < SAMPLES_PER_LINE:
            continue
        today = datetime.now(timezone.utc).date()
        if today != pruned_on:
            pruned_on = today
            try:
                prune(today)
            except Exception:
                log("prune failed", exc=True)
        try:
            line = sampler.flush()
        except Exception:
            log("write failed", exc=True)
            sampler.reset()
            continue
        written += 1
        if written == 1:
            o = sampler.overhead[1:] or sampler.overhead
            log(
                "running; per-sample cpu ms avg %.1f max %.1f, wall ms avg %.1f, procs %d"
                % (
                    1000 * sum(x[0] for x in o) / len(o),
                    1000 * max(x[0] for x in o),
                    1000 * sum(x[1] for x in o) / len(o),
                    o[-1][2],
                )
            )
        if on_line:
            on_line(line, sampler)
        if lines is not None and written >= lines:
            break
    return sampler


def start(stop_event):
    def guarded():
        try:
            run(stop_event)
        except Exception:
            log("sampler stopped", exc=True)

    t = threading.Thread(target=guarded, name="resource-sampler", daemon=True)
    t.start()
    return t


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--once", action="store_true")
    group.add_argument("--minutes", type=int)
    args = parser.parse_args()

    def show(line, sampler):
        print(line, flush=True)
        o = sampler.overhead[-SAMPLES_PER_LINE:]
        paths = Counter(info["path"] for info in sampler.clis.values())
        print(
            "overhead per %d s sample: cpu ms avg %.1f max %.1f, wall ms avg %.1f, procs %d; clis %s"
            % (
                SAMPLE_S,
                1000 * sum(x[0] for x in o) / len(o),
                1000 * max(x[0] for x in o),
                1000 * sum(x[1] for x in o) / len(o),
                o[-1][2],
                dict(paths),
            ),
            file=sys.stderr,
            flush=True,
        )

    run(threading.Event(), on_line=show, lines=1 if args.once else args.minutes)


if __name__ == "__main__":
    main()
