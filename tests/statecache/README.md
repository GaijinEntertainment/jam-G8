# Parse-state cache tests

From the repository root, pass the Jam binary to Python 3.

```sh
python3 tests/statecache/test.py ./jam
```

On Windows use `python tests/statecache/test.py jam.exe`.
The tests use a temporary directory for the jamfile and all caches.
They check directory selection, hits, age and size limits, concurrent
saves, lock contention and preservation of unrelated files. Windows,
Linux and macOS also check subsecond timestamps. Unix tests cover
the fallback to `~/.cache/jam` when `XDG_CACHE_HOME` is unset.
