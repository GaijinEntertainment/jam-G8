from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


jam = Path(sys.argv[1]).resolve()


def invoke(*args, jamfile="test.jam", cwd=None, debug=True, **options):
    env = {"SystemRoot": os.environ["SystemRoot"], "NUMBER_OF_PROCESSORS": "4"} if os.name == "nt" else {}
    env.update(LOCALAPPDATA=str(root), XDG_CACHE_HOME=str(xdg))
    if debug:
        env["JAM_SC_DEBUG"] = "1"
    env.update(options)
    if "HOME" in options:
        del env["XDG_CACHE_HOME"]
    result = subprocess.run([jam, "-f", jamfile, *args], cwd=cwd or root, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
    return result


def run(*args, **options):
    result = invoke(*args, **options)
    return result.stdout + result.stderr


def expect(message, *args, **options):
    output = run(*args, **options)
    assert message in output, output


def hold_lock(directory):
    lock = (directory / ".jamstate.lock").open("r+b")
    lock.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB, 1)
    return lock


def slots(directory):
    return {p for p in directory.glob("*.jamstate")
            if re.fullmatch(r"[0-9a-f]{8}\.jamstate", p.name) and not p.is_symlink() and p.is_file()}


def slot_bytes(directory):
    return sum(p.stat().st_size for p in slots(directory))


def seed(directory, name, age, size=1):
    path = directory / name
    with path.open("wb") as file:
        file.truncate(size)
    stamp = time.time() - age * 86400
    os.utime(path, (stamp, stamp))
    return path


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    xdg = root / "xdg"
    xdg.mkdir()
    script = root / "test.jam"
    for count in (150, 200, 260, 350, 460, 600):
        script.write_text("NotFile all ;\nL = " + "a " * count + ";\n"
                          "for a in $(L) { for b in $(L) { for c in $(L) { x = $(c) ; } } }\n")
        probe = run(JamStateCachePath=f"probe-{count}.bin")
        match = re.search(r"parsed for ([0-9.]+) sec", probe)
        assert match, probe
        if float(match[1]) >= 0.6:
            break
    else:
        raise AssertionError("Could not reach twice the automatic save threshold")
    default = (root if os.name == "nt" else xdg) / "jam"
    cache = root / "CI cache"
    cache.mkdir()
    locked = seed(cache, "abcdef11.jamstate", 4, 400000)
    old = seed(cache, "abcdef19.jamstate", 3, 600000)
    recent = seed(cache, "abcdef13.jamstate", 1, 600000)
    expired = [seed(cache, f"{i:08x}.jamstate{suffix}", 15)
               for i in range(128) for suffix in ("", ".4294967295.tmp")]
    keep = [seed(cache, name, 30) for name in
            ("notes.txt", "custom.jamstate", "zzzzzzzz.jamstate",
             "abcdef12.jamstate.00042.tmp", "abcdef12.jamstate.4294967296.tmp", "abcdef12.jamstate.0.tmp",
             "ABCDEF12.jamstate", "abcdef1.jamstate", "abcdef123.jamstate",
             "abcdef16.jamstate.x.tmp", "abcdef17.jamstate.bak", "abcdef14.jamstate.12345678901.tmp")]
    keep.append(seed(cache, "abcdef18.jamstate.43.tmp", 0, 2000000))
    directory = cache / "abcdef20.jamstate"
    directory.mkdir()
    old_time = time.time() - 30 * 86400
    os.utime(directory, (old_time, old_time))
    link = cache / "abcdef21.jamstate"
    try:
        link.symlink_to(keep[0])
    except (OSError, NotImplementedError) as error:
        print("Skipping symlink check:", error)
        link = None
    settings = dict(JamStateCacheDir=str(cache), JamStateCacheMaxMB="1")
    with locked.open("rb"):
        output = run(**settings)
        if os.name == "nt":
            assert locked.exists(), output
            assert "jam: statecache: cannot remove" in output and locked.name in output, output
    assert not default.exists(), output
    assert (cache / ".jamstate.lock").is_file(), output
    assert not old.exists() and recent.exists(), output
    assert not any(path.exists() for path in expired), output
    assert all(path.exists() for path in keep), output
    assert directory.is_dir() and (link is None or link.is_symlink()), output
    slot, = set(cache.glob("*.jamstate")) - {locked, recent, *keep, directory, link}
    if os.name != "nt":
        assert slots(cache) == {slot, recent}, output
    old_stamp = time.time() - 25 * 3600
    os.utime(slot, (old_stamp, old_stamp))
    stale = seed(cache, "abcdef22.jamstate", 20)
    before_lock = slots(cache)
    with hold_lock(cache):
        directory_stamp = cache.stat().st_mtime_ns
        before = slot.stat().st_mtime_ns
        expect("loaded parsed cache", **settings)
        assert slot.stat().st_mtime_ns == before
        output = run("-sCold=1", **settings)
        assert "saved to" not in output and "loaded parsed cache" not in output, output
        assert "jam: statecache: cannot lock" in output and stale.exists(), output
        assert "lock failed after 50 retries" in output, output
        quiet = run("-sCold=1", debug=False, **settings)
        assert "jam: statecache:" not in quiet and "saved to" not in quiet and "loaded parsed cache" not in quiet, quiet
        assert slots(cache) == before_lock
        assert cache.stat().st_mtime_ns == directory_stamp
        assert set(cache.glob("*.jamstate.*.tmp")) == {p for p in keep if p.suffix == ".tmp"}
    expect("loaded parsed cache", **settings)
    assert slot.stat().st_mtime > old_stamp
    refreshed = slot.stat().st_mtime_ns
    expect("loaded parsed cache", **settings)
    assert slot.stat().st_mtime_ns == refreshed
    os.utime(slot, (time.time() - 23 * 3600,) * 2)
    recent_stamp = slot.stat().st_mtime_ns
    expect("loaded parsed cache", **settings)
    assert slot.stat().st_mtime_ns == recent_stamp
    expect("loaded parsed cache", JamStateCacheDir=str(cache) + os.sep, JamStateCacheMaxMB="2")
    expect("loaded parsed cache", JamStateCacheDir=str(cache), JamStateCacheMaxMiB="3")
    assert stale.exists()
    expect("saved to", "-sPlatform=test", **settings)
    assert not stale.exists()
    expect("loaded parsed cache", **settings)

    other = root / ("other cache;jam" if os.name == "nt" else "other cache:jam")
    expect("saved to", f"-sJamStateCacheDir={other}", **settings)
    assert len(list(other.glob("*.jamstate"))) == 1
    abandoned = seed(other, "abcdef12.jamstate.42.tmp", 14.5)
    active = seed(other, "abcdef12.jamstate.43.tmp", 13.5)
    retained = seed(other, "abcdef13.jamstate", 13.5)
    future = seed(other, "abcdef14.jamstate", -1)
    expect("saved to", JamStateCacheDir=str(other), JamStateCacheMaxMB="1")
    assert len(slots(other)) == 4 and slot_bytes(other) < 1048576
    assert not abandoned.exists() and active.exists() and retained.exists() and future.exists()
    expect("saved to", JamStateCacheMaxMiB="1")
    assert len(list(default.glob("*.jamstate"))) == 1
    expect("loaded parsed cache", JamStateCacheMaxMiB="2")
    expect("loaded parsed cache")
    before = slots(default)
    expect("saved to", "-sJamStateCacheDir=", **settings)
    assert len(slots(default) - before) == 1
    expect("loaded parsed cache", "-sJamStateCacheDir=", **settings)
    if os.name != "nt":
        home = root / "home"
        home.mkdir()
        expect("saved to", HOME=str(home))
        assert len(list((home / ".cache" / "jam").glob("*.jamstate"))) == 1
    for opts in (dict(JamStateCacheMaxMB="0"), dict(JamStateCacheMaxMiB="0", JamStateCacheMaxMB="1")):
        output = run(**opts)
        assert "loaded parsed cache" not in output and "saved to" not in output, output
    output = run("-sJamStateCacheMaxMiB=", JamStateCacheMaxMB="0")
    assert "invalid" not in output and "saved to" not in output and "loaded parsed cache" not in output, output
    for expected in ("saved to", "loaded parsed cache"):
        output = run("-sJamStateCacheMaxMiB=", JamStateCacheMaxMB="1")
        assert expected in output and "invalid" not in output, output
    for key in ("JamStateCacheMaxMiB", "JamStateCacheMaxMB"):
        for value in ("invalid", "2x", "1 2", "-1", "2147483648", "9999999999999999999999"):
            output = run(debug=False, **{key: value})
            assert f"jam: statecache: invalid {key}, using 2048 MiB" in output, output
            assert "loaded parsed cache" in output, output
        expect("saved to", f"-s{key}=invalid")
    output = run(JamStateCacheMaxMiB="invalid", JamStateCacheMaxMB="0", debug=False)
    assert "invalid JamStateCacheMaxMiB, using 2048 MiB" in output and "loaded parsed cache" in output, output
    long_dir = str(cache).ljust(1000, os.sep)
    for bad_dir in (root / "absent" / "cache", script, long_dir):
        output = run(JamStateCacheDir=str(bad_dir), debug=False)
        assert "cannot use JamStateCacheDir" in output, output
        assert "loaded parsed cache" not in output and "saved to" not in output, output
    for path, error in ((root / "absent" / "file.bin", "cannot write"), (cache, "cannot replace")):
        output = run(JamStateCachePath=str(path), debug=False)
        assert error in output and "saved to" not in output, output
        assert not list(root.glob("*.tmp"))
    output = run(JamStateCachePath="x" * 1024, debug=False)
    assert "JamStateCachePath is too long" in output, output
    assert "loaded parsed cache" not in output and "saved to" not in output, output

    sentinel = seed(root, "01234567.jamstate", 30)
    automatic = seed(cache, "abcdef33.jamstate", 30)
    for path in ("manual.bin", "*", "none", ""):
        budget = "0" if path in ("manual.bin", "*") else "1"
        output = run(f"-sJamStateCachePath={path}", JamStateCacheMaxMiB=budget, **settings)
        assert ("saved to" in output) == (budget == "0"), output
        assert "loaded parsed cache" not in output, output
        if path in ("none", ""):
            assert "jam: statecache:" not in output and not list(root.glob("*.tmp")), output
        assert sentinel.exists() and automatic.exists(), path
    assert (root / "manual.bin").exists() and (root / ".#test.jam~parsed").exists()
    assert not (root / "none").exists()
    output = run("-sJamStateCacheMaxMB=0", **settings)
    assert "saved to" not in output and "loaded parsed cache" not in output, output
    filename = "explicit file" + os.pathsep + "cache.bin"
    for expected in ("saved to", "loaded parsed cache"):
        output = run(JamStateCachePath=filename, JamStateCacheDir=str(script))
        assert expected in output and "cannot use JamStateCacheDir" not in output, output
    output = run(JamStateCachePath="none", JamStateCacheDir=str(script))
    assert "jam: statecache:" not in output and "saved to" not in output and "loaded parsed cache" not in output, output
    expect("loaded parsed cache", JamStateCachePath=str(root / filename))
    assert (root / filename).exists() and not (root / "explicit file").exists()
    (root / "args.jam").write_text("NotFile all ;\nEcho platform $(Platform) ;\n")
    args = dict(jamfile="args.jam", JamStateCachePath="args.bin")
    expect("saved to", "-sPlatform=first", **args)
    output = run("-sPlatform=second", **args)
    assert "command line" in output and "saved to" in output and "loaded parsed cache" not in output, output
    assert "platform second" in output and "platform first" not in output, output
    expect("loaded parsed cache", "-sPlatform=second", **args)
    nested = root / "nested"
    nested.mkdir()
    absolute = nested / "absolute.jam"
    absolute.write_text(script.read_text())
    for expected in ("saved to", "loaded parsed cache"):
        output = run(jamfile=absolute, JamStateCachePath="*", JamStateCacheDir=str(script))
        assert expected in output and "cannot use JamStateCacheDir" not in output, output
        assert (nested / ".#absolute.jam~parsed").exists()
    assert not (root / ".jamstate.lock").exists() and not (nested / ".jamstate.lock").exists()
    if os.name == "nt":
        folder = Path("\\\\?\\" + str(root))
        extended = folder / ("x" * 180) / ("y" * 100)
        extended.mkdir(parents=True)
        for index, suffix in enumerate(("", "\\")):
            newer = seed(extended, "abcdef98.jamstate", -1, 1048576)
            opts = dict(JamStateCacheDir=str(extended) + suffix, JamStateCacheMaxMiB="1")
            expect("saved to", f"-sExtended={index}", **opts)
            assert (extended / ".jamstate.lock").is_file()
            assert not newer.exists() and slot_bytes(extended) <= 1048576
            expect("loaded parsed cache", f"-sExtended={index}", **opts)
        while len(str(folder)) < 1005:
            folder /= "z" * 99
            folder.mkdir()
        long_file = folder / "long-test.jam"
        long_arg = str(long_file)
    else:
        long_file = root / "long-test.jam"
        long_arg = "./" * 502 + long_file.name
    long_file.write_text(script.read_text() + "Echo long-file ;\n")
    output = run(jamfile=long_arg, JamStateCachePath="*")
    assert "long-file" in output and "loaded parsed cache" not in output and "saved to" not in output, output
    assert not (long_file.parent / ".#long-test.jam~parsed").exists()
    shared = root / "shared"
    for expected in ("saved to", "loaded parsed cache"):
        for cwd in (root, nested):
            expect(expected, cwd=cwd, jamfile=absolute, JamStateCacheDir=str(shared))
        assert len(slots(shared)) == 2
    fast = root / "fast"
    for opts in (dict(JamStateCacheDir=str(fast)), dict(JamStateCachePath="*")):
        output = run(jamfile="args.jam", **opts)
        assert "platform" in output and "saved to" not in output and "loaded parsed cache" not in output, output
        assert not slots(fast) and not (root / ".#args.jam~parsed").exists()
    (root / "second.jam").write_text("Echo second ;\n")
    for expected in ("saved to", "loaded parsed cache"):
        output = run("-f", "second.jam", **settings)
        assert expected in output and "second" in output, output
        output = run("-f", "second.jam", JamStateCachePath="multi.bin", **settings)
        assert expected in output and "second" in output and (root / "multi.bin").is_file(), output
    full = seed(cache, "abcdef99.jamstate", 6, 1048576)
    for mode in ("*", "none", ""):
        output = run("-f", "second.jam", f"-sJamStateCachePath={mode}", **settings)
        assert "second" in output and "saved to" not in output and "loaded parsed cache" not in output, output
        assert full.exists() and "jam: statecache:" not in output, output
    if os.name == "nt":
        with full.open("rb"):
            for index, suffix in enumerate(("", os.sep, "/")):
                options = dict(settings, JamStateCacheDir=str(cache) + suffix)
                expect("saved to", f"-sNew={index}", **options)
                expect("loaded parsed cache", f"-sNew={index}", **options)
                assert full.exists()
                assert slot_bytes(cache) > 1048576
                assert len(slots(cache) - {full}) == 1
    expect("saved to", "-sRecovery=1", **settings)
    assert not full.exists() and slot_bytes(cache) <= 1048576
    newer = seed(cache, "abcdef98.jamstate", -1, 1048576)
    scratch = seed(cache, "abcdef98.jamstate.99.tmp", 1, 1048576)
    expect("saved to", "-sFuture=1", **settings)
    assert scratch.exists() and not newer.exists() and slot_bytes(cache) <= 1048576
    expect("loaded parsed cache", "-sFuture=1", **settings)

    (root / "budget.jam").write_text(script.read_text() +
                                     "JamStateCacheMaxMiB = 0 ;\nJamStateCacheMaxMB = 0 ;\n")
    for name, budget in (("primary", dict(JamStateCacheMaxMiB="1")),
                         ("alias", dict(JamStateCacheMaxMB="1")),
                         ("both", dict(JamStateCacheMaxMiB="1", JamStateCacheMaxMB="2"))):
        limited = root / name
        limited.mkdir()
        old = seed(limited, "abcdef01.jamstate", 3, 524288)
        recent = seed(limited, "abcdef02.jamstate", 2, 524288)
        opts = dict(jamfile="budget.jam", JamStateCacheDir=str(limited), **budget)
        expect("saved to", **opts)
        assert not old.exists() and recent.exists()
        assert len(slots(limited)) == 2 and 524288 < slot_bytes(limited) <= 1048576
        expect("loaded parsed cache", **opts)

    parallel = root / "parallel"
    parallel.mkdir()
    for n in range(96):
        seed(parallel, f"{n:08x}.jamstate", 2, 32768)
    settings["JamStateCacheDir"] = str(parallel)
    configs = [f"-sConfig={n}" for n in range(4)]
    with ThreadPoolExecutor(4) as pool:
        outputs = list(pool.map(lambda config: run(config, **settings), configs))
    for config, output in zip(configs, outputs):
        if "cannot lock" in output:
            output = run(config, **settings)
        assert "saved to" in output, output
    total = slot_bytes(parallel)
    assert 1048576 - 32768 <= total <= 1048576, total
    for config in configs:
        expect("loaded parsed cache", config, **settings)
    with ThreadPoolExecutor(4) as pool:
        outputs = list(pool.map(lambda _: run("-sSame=1", **settings), range(4)))
    assert any("saved to" in output for output in outputs), outputs
    expect("loaded parsed cache", "-sSame=1", **settings)
    assert not list(parallel.glob("*.tmp"))

    (root / "read.jam").write_text("NotFile all ;\nEcho budget $(JamStateCacheMaxMiB) ;\n")
    for value in ("1", "2"):
        opts = dict(jamfile="read.jam", JamStateCachePath="read.bin", JamStateCacheMaxMiB=value)
        output = run(**opts)
        assert f"budget {value}" in output and "saved to" in output, output
        expect("loaded parsed cache", **opts)
    (root / "write.jam").write_text("NotFile all ;\nJamStateCacheMaxMiB = 4 ;\n")
    for value in ("1", "2"):
        opts = dict(jamfile="write.jam", JamStateCachePath="write.bin", JamStateCacheMaxMiB=value)
        expect("saved to", **opts)
        expect("loaded parsed cache", **opts)

    (root / "headers.jam").write_text("NotFile all ;\nrule CustomHeaders { Echo headers ; }\n")
    headers = dict(jamfile="headers.jam", JamStateCachePath="headers.bin")
    expect("saved to", **headers)
    with (root / "headers.bin").open("r+b") as file:
        file.seek(4)
        file.write((2).to_bytes(4, "little"))
    expect("saved to", **headers)
    expect("loaded parsed cache", **headers)
    output = run(HDRRULE="CustomHeaders", **headers)
    assert "environment variable HDRRULE" in output and "interpreted body" in output, output
    assert "loaded parsed cache" not in output and "saved to" not in output, output

    (root / "paths.jam").write_text(script.read_text() +
                                    "JamStateCachePath = assigned.bin ;\nJamStateCacheDir = assigned ;\n")
    before = slots(default)
    expect("saved to", jamfile="paths.jam")
    assert len(slots(default) - before) == 1
    expect("loaded parsed cache", jamfile="paths.jam")
    assert not (root / "assigned.bin").exists() and not (root / "assigned").exists()

    (root / "split.jam").write_text("NotFile all ;\nEcho $(Plain[2]) $(Plain[1]) $(ListPath[2]) $(ListPath[1]) ;\n")
    result = invoke(jamfile="split.jam", Plain="one two", ListPath=f"red{os.pathsep}blue", JamStateCachePath="none")
    assert "two one blue red" in result.stdout, result
    for length in (1024, 4096):
        field = "q" * length
        result = invoke(f"-sPlain={field} two", jamfile="split.jam", ListPath=f"{field}{os.pathsep}blue",
                        JamStateCachePath="none")
        assert f"two {field} blue {field}" in result.stdout, result

    name = "V" * 1023
    values = {name: "accepted", name + "V": "ignored"}
    warning = "warning: ignoring variable with 1024-byte name (limit 1023)"
    for flags, env in (([], values), ([f"-s{k}={v}" for k, v in values.items()], {})):
        result = invoke("-d+7", *flags, jamfile="args.jam", JamStateCachePath="none", **env)
        assert warning in result.stderr and warning not in result.stdout, result
        assert f"set {name} = accepted" in result.stdout and "ignored" not in result.stdout, result

    base = script.read_text()

    def write_padded_state(padding):
        width, extra = divmod(padding, 1600)
        assert 4 <= width < 900
        script.write_text(base + "".join(f"value{n} = item{n:0{width + (n < extra)}d} ;\n" for n in range(1600)))

    write_padded_state(1600 * 100)
    expect("saved to", JamStateCachePath="measure.bin", **settings)
    overhead = (root / "measure.bin").stat().st_size - 1600 * 100
    write_padded_state(1048577 - overhead)
    stale = seed(parallel, "abcdef33.jamstate", 15)
    with hold_lock(parallel):
        output = run(**settings)
        assert "state exceeds cache budget" in output and "jam: statecache: cannot lock" in output, output
        assert stale.exists()
    output = run(**settings)
    assert "state exceeds cache budget" in output and "saved to" not in output, output
    assert not stale.exists(), output
    quiet = run(debug=False, **settings)
    assert "jam: statecache:" not in quiet and "saved to" not in quiet, quiet
    expect("saved to", "-sJamStateCacheMaxMB=2", **settings)
    for mode, name in (("large.bin", "large.bin"), ("*", ".#test.jam~parsed")):
        output = run(JamStateCachePath=mode, **settings)
        path = root / name
        assert "saved to" in output and path.stat().st_size == 1048577, output
        os.utime(path, (old_stamp, old_stamp))
        before = path.stat().st_mtime_ns
        expect("loaded parsed cache", JamStateCachePath=mode, **settings)
        assert path.stat().st_mtime_ns == before

    write_padded_state(1048576 - overhead)
    expect("saved to", **settings)
    assert slot_bytes(parallel) == 1048576
    expect("loaded parsed cache", **settings)
    write_padded_state(1600 * 700)
    expect("state exceeds cache budget", **settings)

    script.write_text("NotFile all ;\n")
    os.utime(script, (time.time() + 60,) * 2)
    output = run(JamStateCachePath="future.bin", debug=False)
    assert "changed too recently; state not cached" in output and "saved to" not in output, output
    assert not (root / "future.bin").exists()

    if sys.platform in ("win32", "linux", "darwin"):
        stamp = int(time.time()) - 10
        previous = None
        for token, fraction in (("first", 0.1), ("other", 0.5)):
            script.write_text(f"NotFile all ;\nEcho {token} ;\n")
            os.utime(script, (stamp + fraction, stamp + fraction))
            actual = script.stat().st_mtime_ns
            if previous is not None and (actual == previous or actual // 10**9 != previous // 10**9):
                print("Skipping same-second edit check on this filesystem")
                break
            previous = actual
            output = run(JamStateCachePath="timestamp.bin")
            assert token in output and "loaded parsed cache" not in output, output
            expect("loaded parsed cache", JamStateCachePath="timestamp.bin")
    print("statecache tests passed")
