"""Dependency-aware parallel driver for test_hobkin.py.

Each concurrent job gets a disposable source copy and a distinct port range. Sections
connected by `needs` stay in one job, in their original order. The final invalid-request
check runs inside every child, over that child's own fake-API log.
"""

import concurrent.futures
import contextlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

# Audited five-digit literals in test_hobkin.py. New test ports must be added here.
# Workers move them below the kernel's ephemeral range (32768-60999 on Linux): a port in it can be any outgoing
# connection's local port, and was (CI: "Address already in use" on 51790, job after job). Slot k: 207xx + 100k.
SLOT_BASE, SLOT_STEP = 20000 - 48000, 100
PORTS = (48701, 48702, 48703, 48704, 48705, 48706, 48761, 48762, 48764, 48765, 48790, 48791)
PORT_RE = re.compile(r"(?<!\d)(" + "|".join(map(str, PORTS)) + r")(?!\d)")
EXCLUSIVE = {"services": "systemd", "buckets": "tmux"}   # host-wide resources serialized by name
RESOURCE_LOCKS = {name: threading.Lock() for name in set(EXCLUSIVE.values())}
ACTIVE = set()
ACTIVE_LOCK = threading.Lock()
STOPPING = threading.Event()


class RunnerStopped(Exception):
    pass


def terminate_active():
    STOPPING.set()
    with ACTIVE_LOCK:
        processes = list(ACTIVE)
    # Workers are in new sessions, so Ctrl-C doesn't reach them. Let each one run its own cleanup()
    # (which also finds detached brownies), then force-kill anything that didn't stop in time.
    for process in processes:
        if process.poll() is None:
            try:
                process.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and any(p.poll() is None for p in processes):
        time.sleep(0.02)
    for process in processes:                    # the leader may have exited while a group member survives
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def plan(test_file, words):
    command = [sys.executable, test_file, "--plan", "--worker"]
    for word in words:
        command += ["--only", word]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return json.loads(result.stdout)


def components(sections):
    """Connected dependency components, each in original order; final checks stay in their child."""
    sections = [s for s in sections if not s["final"]]
    index = {s["name"]: i for i, s in enumerate(sections)}
    parent = list(range(len(sections)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[b] = a

    for i, section in enumerate(sections):
        for needed in section["needs"]:
            if needed in index:
                union(i, index[needed])
    groups = {}
    for i, section in enumerate(sections):
        groups.setdefault(find(i), []).append(section)
    jobs = [sorted(group, key=lambda s: index[s["name"]]) for group in groups.values()]
    return sorted(jobs, key=lambda job: index[job[0]["name"]])


def remap_source(source, offset):
    return PORT_RE.sub(lambda match: str(int(match.group(1)) + offset), source)


def check_remapping():
    """Kept here, unremapped, so this probe means the same thing in every worker."""
    mapped = remap_source('url="http://127.0.0.1:48701"; ratelimit@48764:15:none', 1000)
    return mapped == 'url="http://127.0.0.1:49701"; ratelimit@49764:15:none', mapped


def run_job(tests_dir, job, slot, offset):
    name = ",".join(s["name"] for s in job)
    started = time.monotonic()
    root = tempfile.mkdtemp(prefix=f"hobkin-parallel-{slot}-")
    try:
        worker_tests = os.path.join(root, "tests")
        shutil.copytree(tests_dir, worker_tests, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(os.path.join(tests_dir, "..", "hobkin.py"), os.path.join(root, "hobkin.py"))
        test_file = os.path.join(worker_tests, "test_hobkin.py")
        with open(test_file, encoding="utf-8") as f:
            source = f.read()
        transformed = remap_source(source, offset)
        compile(transformed, test_file, "exec")
        with open(test_file, "w", encoding="utf-8") as f:
            f.write(transformed)
        command = [sys.executable, test_file, "--worker", "--jobs", "1", "--sections", name]
        env = {**os.environ, "HOBKIN_TEST_JOBS": "1"}
        with ACTIVE_LOCK:                        # registration is atomic with terminate_active()'s snapshot
            if STOPPING.is_set():
                raise RunnerStopped()
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                       env=env, start_new_session=True)
            ACTIVE.add(process)
        try:
            output, _ = process.communicate()
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
        finally:
            with ACTIVE_LOCK:
                ACTIVE.discard(process)
        output = output.replace(root, os.path.abspath(os.path.join(tests_dir, "..")))
        return {"name": name, "slot": slot, "offset": offset, "returncode": process.returncode,
                "output": output, "seconds": time.monotonic() - started}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def print_result(result):
    status = "PASS" if result["returncode"] == 0 else "FAIL"
    print(f"\n=== {status} {result['name']} (slot {result['slot']}, port +{result['offset']}, "
          f"{result['seconds']:.2f}s) ===", flush=True)
    print(result["output"], end="" if result["output"].endswith("\n") else "\n", flush=True)


def run_jobs(tests_dir, words, jobs):
    test_file = os.path.join(tests_dir, "test_hobkin.py")
    jobs_list = components(plan(test_file, words))
    if not jobs_list:                          # a final-only selection still gets an isolated port range
        result = run_job(tests_dir, [{"name": "invalid-requests"}], 0, SLOT_BASE)
        print_result(result)
        return result["returncode"]
    failed = False
    slots = queue.Queue()
    for slot in range(jobs):
        slots.put(slot)

    def guarded(job):
        slot = slots.get()
        try:
            if STOPPING.is_set():
                raise RunnerStopped()
            with contextlib.ExitStack() as stack:
                resources = sorted({EXCLUSIVE[s["name"]] for s in job if s["name"] in EXCLUSIVE})
                for resource in resources:
                    stack.enter_context(RESOURCE_LOCKS[resource])
                    if STOPPING.is_set():
                        raise RunnerStopped()
                if STOPPING.is_set():
                    raise RunnerStopped()
                return run_job(tests_dir, job, slot, SLOT_BASE + slot * SLOT_STEP)
        finally:
            slots.put(slot)

    # Start long dependency chains first; the queue balances the rest dynamically.
    jobs_list.sort(key=len, reverse=True)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    futures = []
    try:
        futures = [pool.submit(guarded, job) for job in jobs_list]
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            print_result(result)
            failed |= result["returncode"] != 0
    except BaseException:
        # Don't wait for queued jobs before stopping the active ones on Ctrl-C or a driver error.
        for future in futures:
            future.cancel()
        terminate_active()
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    else:
        pool.shutdown(wait=True)
    return 1 if failed else 0


def run(tests_dir, words, jobs):
    STOPPING.clear()
    try:
        return run_jobs(tests_dir, words, jobs)
    except BaseException:
        terminate_active()
        raise
