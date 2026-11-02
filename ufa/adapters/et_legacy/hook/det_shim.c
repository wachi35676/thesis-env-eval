/*
 * det_shim.c -- LD_PRELOAD for the server only, loaded when the adapter's "det_shim"
 * option is on. Changes no game file. The Omni-bot library has no seed and imports
 * time() and clock() from libc, and rand() is the libc stream qagame shares. time()
 * becomes a constant offset by UFA_SEED, so a seed the library takes from it still
 * follows the study's seed. clock() becomes a call counter. Two runs of one seed then
 * see the same values at the same calls.
 *
 * fsync() returns at once. Omni-bot calls it repeatedly while it loads (file not traced),
 * and on this loaded machine those flushes stalled long enough to time a reset out.
 *
 * gcc -shared -fPIC -O2 -o det_shim.so det_shim.c
 */
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static long long calls_clock;

time_t time(time_t *out)
{
	static time_t t;

	if (!t)
	{
		const char *seed = getenv("UFA_SEED");

		t = (time_t)1700000000 + (seed ? atol(seed) : 0);
	}
	if (out)
	{
		*out = t;
	}
	return t;
}

clock_t clock(void)
{
	return (clock_t)(++calls_clock * 100);
}

int fsync(int fd)
{
	(void)fd;
	return 0;
}

int fdatasync(int fd)
{
	(void)fd;
	return 0;
}
