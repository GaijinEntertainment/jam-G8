/*
 * statecache.h - persistent parse-state cache
 *
 * Jam re-reads and re-interprets every jamfile on every invocation --
 * on dagor-sized trees that is seconds of pure re-derivation of a
 * rule/target graph that almost never changes.  Jam serializes the
 * complete post-parse state (targets, dependency edges, actions,
 * settings, rules, variables) and on later runs restores it instead
 * of parsing, provided nothing that influenced parsing has changed:
 *
 *   - the jam binary version and format version,
 *   - the full command line,
 *   - environment values for variables read or written during parsing
 *     and for internal reads of JAM_CWD and HDRRULE,
 *   - every jamfile read (mtime+size) and every include attempt that
 *     was skipped because the NOCARE'd file was missing (still absent),
 *   - the name listing of every directory read by GLOB.
 *
 * Anything unexpected (unknown format, stat mismatch, rule referenced
 * by HDRRULE whose body is not a C builtin, ...) falls back to a full
 * parse; a fresh state is saved after a successful parse.
 *
 * Volatile variables (JAMDATE, JAMUNAME) are not restored from the
 * cache; they keep the values computed at startup.
 *
 * A cache hit replays the parse's ECHO output verbatim; parse-phase
 * -d debug tracing and warnings (including a missing include's
 * perror) are produced only by a real parse.
 *
 * Known limitations, all pathological: values DERIVED from volatile
 * variables at parse time (STAMP = $(JAMDATE)) are frozen at the
 * cached parse; a NOTFILE'd target that is also `include`d keeps a
 * zero timestamp on warm runs; duplicated names inside the process
 * environment block may alias between getenv and the startup import.
 *
 * Before parsing, statecache_try_load selects the path and save threshold.
 * Only explicit filenames bypass the 0.3 second minimum parse time.
 * Set all cache options with -s or in the environment before parsing.
 * Set JAM_SC_DEBUG=1 in the environment for cache diagnostics.
 * JamStateCachePath selects the mode:
 *
 *   unset          automatic slot: a per-(build id, cwd, command line)
 *                  file under %LOCALAPPDATA%\jam, $XDG_CACHE_HOME/jam
 *                  or ~/.cache/jam. JamStateCacheDir overrides this
 *                  directory. JamStateCacheMaxMiB sets the budget in MiB.
 *                  If unset or empty, use JamStateCacheMaxMB in MiB.
 *                  Missing or invalid budgets default to 2048 MiB.
 *                  Zero disables automatic slots.
 *                  Cleanup expires generated slot and temporary names
 *                  after 14 days, then evicts oldest slots over budget.
 *   a path         that file only, with no pruning or size limit.
 *                  Jam reports invalid settings and explicit save failures.
 *   *              .#<JAMFILE>~parsed next to the jamfile, off with multiple -f arguments.
 *   empty / none   fully disabled, zero change.  `none` exists
 *                  because Windows shells cannot express an empty
 *                  environment variable (`set X=` deletes it).
 */

#ifndef JAM_STATECACHE_H
#define JAM_STATECACHE_H

/* NOTE: include after lists.h (jam headers have no guards) */

/* remember the full original command line and the jam build id
 * (call once from main) */
void statecache_note_argv( int argc, char **argv, const char *jamver );

/* record an include-file attempt (boundname; existed=0 if skipped) */
void statecache_note_include( const char *boundname, int existed );

/* bracket compile_include's search() so unresolved SEARCH candidates
 * are recorded as must-stay-missing manifest entries */
void statecache_include_search_begin( void );
void statecache_include_search_end( void );
void statecache_note_search_miss( const char *path );

/* record a var_get() miss: the parse read a variable that was not set,
 * so the cache must be invalidated if that name appears in the
 * environment later (called by var_get) */
void statecache_note_varmiss( const char *symbol );

/* record parse-time ECHO output, replayed verbatim on a cache hit */
void statecache_note_echo( const char *text );

/* snapshot the set of rules that exist right after load_builtins();
 * anything defined later is a jamfile rule */
void statecache_builtin_barrier( void );

/* Hit=1. NULL (multiple -f) disables only '*'. */
int statecache_try_load( const char *single_jamfile );

/* Requires statecache_try_load and a successful parse. */
void statecache_save( void );

#endif
