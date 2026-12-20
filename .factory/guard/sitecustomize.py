"""Factory guard: a Python audit hook loaded into every interpreter the seats start.

Claude Code's permission rules stop the seats' own tools (Read, Edit, Bash) at
the workspace edge. Code that the seats write and then run (tests, the service)
is a second door out, so this hook closes it inside Python itself:

* files: read only inside the workspace and the Python installation; write only
  inside the workspace;
* network: loopback only (the service can be tested, nothing leaves the laptop);
* processes: only this same Python, with the guard still loaded;
* no ctypes, no garbage-collector walks, no registry writes;
* the guard, the operator's orders, settings and git internals are read-only,
  and the operator can make the whole workspace read-only (.factory/READONLY).

It is defence in depth, not a security boundary against a hostile model: a
determined attacker inside the interpreter could still find ways around it.
Every refusal is appended to .factory/guard-denials.log.
"""
import os
import sys
import threading

_ROOT = os.path.normcase(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
_GUARD_DIR = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(__file__))))


def _roots():
    import site
    roots = {_ROOT, sys.prefix, sys.base_prefix, sys.exec_prefix}
    try:
        roots.add(site.getusersitepackages())
    except Exception:
        pass
    return tuple(sorted({os.path.normcase(os.path.realpath(r)) for r in roots if r}))


_READ_ROOTS = _roots()
_WRITE_ROOTS = (_ROOT,)
# Inside the workspace these stay read-only for code the seats run: the guard
# itself, the operator's orders, the job inbox, Claude Code settings and git internals.
_PROTECTED = tuple(os.path.join(_ROOT, d) for d in (".factory", ".claude", ".git", "inbox",
                                                            os.path.join("checks", "results"), os.path.join("result", ".git")))
_READONLY_FLAG = os.path.join(_ROOT, ".factory", "READONLY")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "0.0.0.0", "", None})
_PY_EXE = os.path.normcase(os.path.realpath(sys.executable))
_DEVICES = frozenset({"nul", "con"})
_BLOCKED_EVENTS = frozenset({
    "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile", "os.fork", "os.forkpty",
    "ctypes.dlopen", "ctypes.dlsym", "ctypes.call_function", "ctypes.dlsym/handle",
    "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "winreg.SetValue", "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue",
    "winreg.ConnectRegistry", "winreg.LoadKey", "winreg.SaveKey",
})
_PROTECTED_ENV = frozenset({"PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONSAFEPATH", "PYTHONHOME"})
_busy = threading.local()


class FactoryGuardError(PermissionError):
    pass


def _norm(p):
    if isinstance(p, int):
        return None
    if isinstance(p, bytes):
        p = os.fsdecode(p)
    p = os.fspath(p)
    if p.replace("/", "\\").lower().lstrip("\\.?") in _DEVICES:
        return "device"
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _inside(path, roots):
    if path is None or path == "device":
        return True
    for r in roots:
        if path == r or path.startswith(r.rstrip("\\/") + os.sep):
            return True
    return False


def _writable(path):
    if path is None or path == "device":
        return True
    if not _inside(path, _WRITE_ROOTS) or _inside(path, _PROTECTED):
        return False
    if os.path.exists(_READONLY_FLAG):
        return False
    return True


def _deny(event, detail):
    msg = f"factory guard: {event} refused ({detail})"
    try:
        _busy.on = True
        with open(os.path.join(_ROOT, ".factory", "guard-denials.log"), "a", encoding="utf-8") as fh:
            import time as _t
            fh.write(_t.strftime("%Y-%m-%dT%H:%M:%SZ ", _t.gmtime()) + msg + "\n")
    except Exception:
        pass
    finally:
        _busy.on = False
    raise FactoryGuardError(msg)


def _is_write(mode, flags):
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    if isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC):
        return True
    return False


def _python_ok(program, argv):
    if not program:
        return False
    prog = _norm(program)
    base = os.path.basename(prog)
    if prog != _PY_EXE and not (_inside(prog, (os.path.normcase(os.path.realpath(sys.prefix)),)) and base.startswith("python")):
        return False
    for tok in argv[1:]:
        tok = str(tok)
        if not tok.startswith("-") or tok in ("-c", "-m") or tok.startswith("--"):
            break
        if any(c in tok[1:] for c in "ISE"):
            return False
        if tok[1:2] in ("c", "m"):
            break
    return True


def _env_ok(env):
    source = os.environ if env is None else env
    return _GUARD_DIR in os.path.normcase(str(source.get("PYTHONPATH", "")))


def _split(cmd):
    if isinstance(cmd, (list, tuple)):
        return [os.fsdecode(a) if isinstance(a, bytes) else str(a) for a in cmd]
    import shlex
    try:
        return shlex.split(os.fsdecode(cmd) if isinstance(cmd, bytes) else str(cmd), posix=False)
    except ValueError:
        return [str(cmd)]


def _hook(event, args):
    if getattr(_busy, "on", False):
        return
    if event == "open":
        path = _norm(args[0]) if args[0] is not None else None
        mode = args[1] if len(args) > 1 else "r"
        flags = args[2] if len(args) > 2 else 0
        if _is_write(mode, flags):
            if not _writable(path):
                _deny(event, f"write outside the writable workspace: {args[0]!r}")
        elif not _inside(path, _READ_ROOTS):
            _deny(event, f"read outside the workspace: {args[0]!r}")
    elif event in ("os.listdir", "os.scandir", "os.chdir"):
        target = args[0] if args and args[0] is not None else "."
        if not _inside(_norm(target), _READ_ROOTS):
            _deny(event, f"outside the workspace: {target!r}")
    elif event in ("os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.utime", "os.truncate",
                   "shutil.rmtree", "os.chown"):
        if args and not _writable(_norm(args[0])):
            _deny(event, f"change outside the writable workspace: {args[0]!r}")
    elif event in ("os.rename", "os.link", "os.symlink", "shutil.copyfile", "shutil.copytree",
                   "shutil.move", "shutil.copymode", "shutil.copystat"):
        for p in args[:2]:
            if isinstance(p, (str, bytes, os.PathLike)) and not _writable(_norm(p)):
                _deny(event, f"path outside the workspace: {p!r}")
    elif event == "socket.connect" or event == "socket.sendto":
        addr = args[1]
        host = addr[0] if isinstance(addr, tuple) and addr else addr
        if host not in _LOCAL_HOSTS:
            _deny(event, f"network is off for the factory: {host!r}")
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex",
                   "socket.gethostbyaddr", "socket.getnameinfo"):
        host = args[0]
        if isinstance(host, tuple):
            host = host[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        if host not in _LOCAL_HOSTS:
            _deny(event, f"network is off for the factory: {host!r}")
    elif event == "subprocess.Popen":
        executable, argv, _cwd, env = args
        argv = _split(argv)
        program = executable or (argv[0] if argv else None)
        if not _python_ok(program, argv):
            _deny(event, f"only this Python may be started: {argv[:3]!r}")
        if not _env_ok(env):
            _deny(event, "a child Python must keep the factory guard")
        _busy.approved = True
    elif event == "_winapi.CreateProcess":
        # Python 3.15 hides the command line in this event, so only a start that
        # subprocess.Popen announced (and this hook approved) on this thread may run.
        if not getattr(_busy, "approved", False):
            _deny(event, "processes start only through subprocess with this Python")
        _busy.approved = False
    elif event in ("os.putenv", "os.unsetenv"):
        if args and str(args[0]).upper() in _PROTECTED_ENV:
            _deny(event, f"the guard variables are fixed: {args[0]!r}")
    elif event in _BLOCKED_EVENTS:
        _deny(event, "not available inside the factory")


# Keep temporary files and test plugins inside the factory, whatever the caller's environment says.
_TMP = os.path.join(_ROOT, ".tmp")
os.makedirs(_TMP, exist_ok=True)
for _k in ("TMP", "TEMP", "TMPDIR"):
    os.environ[_k] = _TMP
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True
sys.addaudithook(_hook)
os.environ.setdefault("FACTORY_GUARD", "on")
