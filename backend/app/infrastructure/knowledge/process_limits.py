"""Limits that a process sets for itself, before it opens the file of a stranger.

Linux has them in the standard library, and a filter of the kernel (seccomp) for what a process may
ask for. Windows needs a "job object", and has no block for the network: it is only for development
(ADR 0016). Nothing here can be taken back by the process later.
"""

import ctypes
import errno
import platform
import struct
import sys


def limit_this_process(*, memory_bytes: int, cpu_seconds: int) -> None:
    """Raises ``OSError`` when it does not work. Then the file must not be opened."""
    if sys.platform == "win32":
        _limit_on_windows(memory_bytes, cpu_seconds)
    elif sys.platform != "linux":
        raise OSError("no block for the network on this system")
    else:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        # No core file with the content of a document.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        _refuse_calls()


def hide_this_process() -> None:
    """Before a worker starts a process that opens a file: on Linux, that one could otherwise read
    the settings of the worker, and use its network through its memory. It does not help when both
    run as root. Raises ``OSError`` when it does not work."""
    if sys.platform == "linux":
        _prctl(_PR_SET_DUMPABLE, 0)


# linux/prctl.h, linux/seccomp.h, linux/bpf_common.h, linux/audit.h
_PR_SET_DUMPABLE = 4
_PR_SET_SECCOMP = 22
_PR_SET_NO_NEW_PRIVS = 38
_FILTER_MODE = 2
_LOAD, _IF_EQUAL, _IF_AT_LEAST, _RETURN = 0x20, 0x15, 0x35, 0x06
_ALLOW, _KILL, _REFUSE = 0x7FFF0000, 0x80000000, 0x00050000 | errno.EPERM
# The numbers of a second way to make calls on x86_64 start here.
_X32 = 0x40000000

# New connections; other programs; and other processes, because they may have a network.
# In this order: socket, socketpair, io_uring_setup, execve, execveat, ptrace, process_vm_readv,
# process_vm_writev, pidfd_getfd.
_MACHINES = {
    "x86_64": (0xC000003E, (41, 53, 425, 59, 322, 101, 310, 311, 438)),
    "aarch64": (0xC00000B7, (198, 199, 425, 221, 281, 117, 270, 271, 438)),
}


def _prctl(option: int, first: int, second: int = 0) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = (ctypes.c_int, *[ctypes.c_ulong] * 4)
    if libc.prctl(option, first, second, 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, "prctl did not work")


def _refuse_calls() -> None:
    """https://docs.kernel.org/userspace-api/seccomp_filter.html"""
    if platform.machine() not in _MACHINES or sys.maxsize < 2**32:
        raise OSError("no block for the network on this machine")
    architecture, calls = _MACHINES[platform.machine()]

    def step(code: int, value: int, *, if_not: int = 0) -> bytes:
        # The next step, or so many further when the comparison is false.
        return struct.pack("=HBBI", code, 0, if_not, value)

    steps = [
        step(_LOAD, 4),  # the architecture
        step(_IF_EQUAL, architecture, if_not=2),
        step(_LOAD, 0),  # the number of the call
        step(_IF_AT_LEAST, _X32, if_not=1),
        step(_RETURN, _KILL),
    ]
    for call in calls:
        steps += [step(_IF_EQUAL, call, if_not=1), step(_RETURN, _REFUSE)]
    steps.append(step(_RETURN, _ALLOW))

    class Program(ctypes.Structure):
        _fields_ = (("length", ctypes.c_ushort), ("steps", ctypes.c_void_p))

    content = ctypes.create_string_buffer(b"".join(steps))
    program = Program(len(steps), ctypes.addressof(content))
    _prctl(_PR_SET_NO_NEW_PRIVS, 1)
    _prctl(_PR_SET_SECCOMP, _FILTER_MODE, ctypes.addressof(program))
    # Never believed without a look.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.socket(2, 1, 0) != -1 or ctypes.get_errno() != errno.EPERM:
        raise OSError("the block for the network does not work")


if sys.platform == "win32":
    from ctypes import wintypes

    # winnt.h
    _PROCESS_TIME = 0x2
    _ACTIVE_PROCESS = 0x8
    _PROCESS_MEMORY = 0x100
    _DIE_ON_UNHANDLED_EXCEPTION = 0x400
    _EXTENDED_LIMITS = 9

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    def _limit_on_windows(memory_bytes: int, cpu_seconds: int) -> None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        )
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)

        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = (
            _PROCESS_TIME | _ACTIVE_PROCESS | _PROCESS_MEMORY | _DIE_ON_UNHANDLED_EXCEPTION
        )
        # In steps of 100 nanoseconds.
        limits.BasicLimitInformation.PerProcessUserTimeLimit = cpu_seconds * 10_000_000
        # It cannot start another program.
        limits.BasicLimitInformation.ActiveProcessLimit = 1
        limits.ProcessMemoryLimit = memory_bytes
        # The handle stays open until the process ends, and with it the job.
        job = kernel.CreateJobObjectW(None, None)
        if (
            not job
            or not kernel.SetInformationJobObject(
                job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            )
            or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
        ):
            raise ctypes.WinError(ctypes.get_last_error())
