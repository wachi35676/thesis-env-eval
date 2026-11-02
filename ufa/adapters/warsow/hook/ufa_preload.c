/* Loaded with LD_PRELOAD into the server and the viewer.
 *
 * 1. Refuses every connect and sendto whose destination is not loopback, and every name
 *    lookup, so no run can reach the internet whatever a cvar says. The shipped client
 *    does its update check in CL_Init, before any +exec has run.
 * 2. Replaces rand() and srand() for the whole process with one stream per thread. The game
 *    module and libangelwrap (the AngelScript gametype, which picks spawn points) both draw
 *    from libc rand(), and with one shared stream a seed-1 boot landed on a second outcome
 *    in 4 of 50 launches. A thread's draws can no longer shift the main thread.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <netdb.h>
#include <netinet/in.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>

static __thread unsigned int rng = 2463534242u;

int rand(void) {
    unsigned int x = rng;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    rng = x;
    return (int)(x >> 1);
}

void srand(unsigned int s) {
    rng = s * 2654435761u + 1u;
    if (!rng)
        rng = 1;
}

long random(void) { return rand(); }
void srandom(unsigned int s) { srand(s); }

/* Names never leave the machine either: glibc's resolver reaches its socket internally. */
static int numeric(const char *h) {
    unsigned char b[16];
    return !h || !strcmp(h, "localhost") || inet_pton(AF_INET, h, b) == 1 || inet_pton(AF_INET6, h, b) == 1;
}

int getaddrinfo(const char *h, const char *s, const struct addrinfo *hints, struct addrinfo **res) {
    static int (*real)(const char *, const char *, const struct addrinfo *, struct addrinfo **);
    if (!real)
        real = dlsym(RTLD_NEXT, "getaddrinfo");
    if (!numeric(h))
        return EAI_NONAME;
    return real(h, s, hints, res);
}

struct hostent *gethostbyname(const char *h) {
    static struct hostent *(*real)(const char *);
    if (!real)
        real = dlsym(RTLD_NEXT, "gethostbyname");
    if (!numeric(h)) {
        h_errno = HOST_NOT_FOUND;
        return NULL;
    }
    return real(h);
}

static int blocked(const struct sockaddr *a) {
    if (!a)
        return 0;
    if (a->sa_family == AF_INET)
        return (ntohl(((const struct sockaddr_in *)a)->sin_addr.s_addr) >> 24) != 127;
    if (a->sa_family == AF_INET6)
        return !IN6_IS_ADDR_LOOPBACK(&((const struct sockaddr_in6 *)a)->sin6_addr);
    return 0;
}

int connect(int fd, const struct sockaddr *a, socklen_t n) {
    static int (*real)(int, const struct sockaddr *, socklen_t);
    if (!real)
        real = dlsym(RTLD_NEXT, "connect");
    if (blocked(a)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real(fd, a, n);
}

ssize_t sendto(int fd, const void *b, size_t l, int f, const struct sockaddr *a, socklen_t n) {
    static ssize_t (*real)(int, const void *, size_t, int, const struct sockaddr *, socklen_t);
    if (!real)
        real = dlsym(RTLD_NEXT, "sendto");
    if (blocked(a)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real(fd, b, l, f, a, n);
}
